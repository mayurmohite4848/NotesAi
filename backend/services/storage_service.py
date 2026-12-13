import os
import mimetypes
import urllib.request
import urllib.error
from urllib.parse import quote


def get_storage_config():
    """Returns Supabase Storage configuration if configured, else None."""
    supabase_url = (os.environ.get("SUPABASE_URL") or "").strip().rstrip("/")
    service_key = (
        os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
        or os.environ.get("SUPABASE_KEY")
        or ""
    ).strip()
    bucket = (os.environ.get("SUPABASE_STORAGE_BUCKET") or "note-images").strip()
    if not supabase_url or not service_key:
        return None
    return {
        "url": supabase_url,
        "key": service_key,
        "bucket": bucket
    }


def is_cloud_storage_configured():
    return get_storage_config() is not None


def persist_image_file(local_path, filename, user_id=None):
    """
    Uploads an image to Supabase Storage when configured so images survive
    ephemeral container restarts (e.g., Render). Falls back to '/api/uploads/<filename>'.
    """
    local_url = f"/api/uploads/{filename}"
    cfg = get_storage_config()
    if not cfg or not local_path or not os.path.exists(local_path):
        return local_url

    object_key = f"{user_id}/{filename}" if user_id else f"guest/{filename}"
    encoded_key = quote(object_key, safe="/")
    upload_url = f"{cfg['url']}/storage/v1/object/{cfg['bucket']}/{encoded_key}"

    content_type, _ = mimetypes.guess_type(local_path)
    content_type = content_type or "application/octet-stream"

    try:
        with open(local_path, "rb") as fp:
            data = fp.read()

        req = urllib.request.Request(
            upload_url,
            data=data,
            method="POST",
            headers={
                "Authorization": f"Bearer {cfg['key']}",
                "apikey": cfg["key"],
                "Content-Type": content_type,
                "x-upsert": "true"
            }
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            if 200 <= resp.status < 300:
                return f"{cfg['url']}/storage/v1/object/public/{cfg['bucket']}/{encoded_key}"
    except Exception as exc:
        print(f"[Storage] Supabase upload warning (falling back to local URL): {exc}")

    return local_url


def delete_stored_image(image_path, upload_folder=None, image_filename=None):
    """
    Deletes an uploaded image from local disk and/or Supabase Storage (best-effort).
    """
    if upload_folder and image_filename:
        disk_path = os.path.join(upload_folder, image_filename)
        if os.path.exists(disk_path):
            try:
                os.remove(disk_path)
            except Exception as exc:
                print(f"[Storage] Local file cleanup warning: {exc}")

    cfg = get_storage_config()
    if not cfg or not image_path:
        return

    public_prefix = f"{cfg['url']}/storage/v1/object/public/{cfg['bucket']}/"
    if not str(image_path).startswith(public_prefix):
        return

    object_key = str(image_path)[len(public_prefix):]
    delete_url = f"{cfg['url']}/storage/v1/object/{cfg['bucket']}/{object_key}"
    try:
        req = urllib.request.Request(
            delete_url,
            method="DELETE",
            headers={
                "Authorization": f"Bearer {cfg['key']}",
                "apikey": cfg["key"]
            }
        )
        with urllib.request.urlopen(req, timeout=10):
            pass
    except Exception as exc:
        print(f"[Storage] Supabase delete warning: {exc}")


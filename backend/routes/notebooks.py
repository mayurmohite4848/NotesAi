import os
import io
import concurrent.futures
from werkzeug.utils import secure_filename
from flask import Blueprint, request, jsonify, current_app, send_file, Response
from backend.db import (
    create_notebook,
    get_all_notebooks,
    get_notebook_by_id,
    update_notebook,
    delete_notebook,
    add_notebook_page,
    update_notebook_page,
    delete_notebook_page,
    reorder_notebook_pages,
    _can_mutate_row
)
from backend.services.auth_service import optional_auth
from backend.services.image_processor import (
    save_raw_image,
    process_saved_image,
    allowed_file
)
from backend.services.ocr_service import extract_handwriting_text
from backend.services.pdf_service import generate_notebook_pdf, generate_notebook_markdown, split_pdf_to_images
from backend.services.storage_service import persist_image_file, delete_stored_image

notebooks_bp = Blueprint("notebooks_bp", __name__)


@notebooks_bp.route("/api/notebooks", methods=["GET"])
@optional_auth
def list_notebooks():
    """Returns a list of notebooks accessible to the current user (or guest)."""
    search = request.args.get("search", "").strip() or None
    subject = request.args.get("subject", "").strip() or None
    notebooks = get_all_notebooks(search=search, subject=subject, user_id=request.user_id)
    return jsonify({"notebooks": notebooks, "count": len(notebooks)}), 200


@notebooks_bp.route("/api/notebooks", methods=["POST"])
@optional_auth
def create_new_notebook():
    """Creates a new empty notebook container."""
    data = request.get_json() or {}
    title = (data.get("title") or "").strip()
    if not title:
        return jsonify({"error": "Notebook title is required."}), 400

    description = data.get("description", "")
    subject_tag = data.get("subject_tag", "General")
    cover_color = data.get("cover_color", "#6366f1")

    notebook = create_notebook(
        title=title,
        description=description,
        subject_tag=subject_tag,
        cover_color=cover_color,
        user_id=request.user_id
    )
    return jsonify({"message": "Notebook created successfully.", "notebook": notebook}), 201


@notebooks_bp.route("/api/notebooks/<int:notebook_id>", methods=["GET"])
@optional_auth
def get_single_notebook(notebook_id):
    """Returns details of a specific notebook including all ordered pages."""
    notebook = get_notebook_by_id(notebook_id, include_pages=True, user_id=request.user_id)
    if not notebook:
        return jsonify({"error": "Notebook not found."}), 404
    return jsonify({"notebook": notebook}), 200


@notebooks_bp.route("/api/notebooks/<int:notebook_id>", methods=["PUT"])
@optional_auth
def modify_notebook(notebook_id):
    """Updates notebook title, description, subject, or cover color."""
    data = request.get_json() or {}
    updated = update_notebook(
        notebook_id=notebook_id,
        title=data.get("title"),
        description=data.get("description"),
        subject_tag=data.get("subject_tag"),
        cover_color=data.get("cover_color"),
        is_favorite=data.get("is_favorite"),
        user_id=request.user_id
    )
    if not updated:
        return jsonify({"error": "Notebook not found."}), 404
    return jsonify({"message": "Notebook updated.", "notebook": updated}), 200


@notebooks_bp.route("/api/notebooks/<int:notebook_id>", methods=["DELETE"])
@optional_auth
def remove_notebook(notebook_id):
    """Deletes a notebook and all associated pages and stored images."""
    deleted = delete_notebook(notebook_id, user_id=request.user_id)
    if not deleted:
        return jsonify({"error": "Notebook not found."}), 404

    upload_folder = current_app.config.get("UPLOAD_FOLDER")
    for page in deleted.get("pages", []):
        delete_stored_image(
            page.get("image_path"),
            upload_folder=upload_folder,
            image_filename=page.get("image_filename")
        )

    return jsonify({"message": "Notebook deleted.", "id": notebook_id}), 200


@notebooks_bp.route("/api/notebooks/upload-batch", methods=["POST"])
@optional_auth
def upload_notebook_batch():
    """
    Accepts multiple uploaded images or a single multi-page PDF,
    transcribes each page with Gemini Interactions API,
    and creates a complete multi-page Notebook in the database.
    """
    files = request.files.getlist("files") or request.files.getlist("file")
    if not files or len(files) == 0 or files[0].filename == '':
        return jsonify({"error": "No image or PDF files provided."}), 400

    user_id = request.user_id
    title = request.form.get("title", "").strip()
    if not title:
        first_clean = os.path.splitext(files[0].filename)[0].replace('_', ' ').replace('-', ' ').title()
        title = f"{first_clean} Notebook"

    description = request.form.get("description", "").strip()
    subject_tag = request.form.get("subject_tag", "General").strip()
    cover_color = request.form.get("cover_color", "#6366f1")
    api_key = (request.headers.get("X-Gemini-Key") or request.form.get("gemini_api_key") or "").strip()

    upload_folder = current_app.config["UPLOAD_FOLDER"]
    os.makedirs(upload_folder, exist_ok=True)

    notebook = create_notebook(
        title=title,
        description=description,
        subject_tag=subject_tag,
        cover_color=cover_color,
        user_id=user_id
    )
    notebook_id = notebook["id"]

    processed_pages = []
    first_file = files[0]
    if len(files) == 1 and first_file.filename.lower().endswith('.pdf'):
        pdf_path = os.path.join(upload_folder, secure_filename(first_file.filename))
        first_file.save(pdf_path)
        page_image_paths = split_pdf_to_images(pdf_path, upload_folder)

        def transcribe_pdf_page_task(page_tuple):
            idx, img_path = page_tuple
            p_num = idx + 1
            print(f"[Notebook Batch] Parallel transcribing PDF page {p_num}/{len(page_image_paths)}...")
            transcribed_text = extract_handwriting_text(img_path, api_key=api_key)
            lines = [l.strip() for l in (transcribed_text or "").split('\n') if l.strip()]
            p_title = lines[0].lstrip('#-• ').strip() if lines else f"Page {p_num}"
            if len(p_title) > 40:
                p_title = p_title[:37] + "..."
            img_name = os.path.basename(img_path)
            img_url = persist_image_file(img_path, img_name, user_id=user_id)
            return {
                "page_number": p_num,
                "title": p_title or f"Page {p_num}",
                "content": transcribed_text or f"Page {p_num} notes.",
                "extracted_text": transcribed_text,
                "image_filename": img_name,
                "image_path": img_url
            }

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            pdf_results = list(executor.map(transcribe_pdf_page_task, enumerate(page_image_paths)))

        for p_data in sorted(pdf_results, key=lambda x: x["page_number"]):
            page = add_notebook_page(
                notebook_id=notebook_id,
                page_number=p_data["page_number"],
                title=p_data["title"],
                content=p_data["content"],
                extracted_text=p_data["extracted_text"],
                image_filename=p_data["image_filename"],
                image_path=p_data["image_path"],
                user_id=user_id
            )
            processed_pages.append(page)
    else:
        saved_items = []
        for idx, f in enumerate(files):
            if not f or not f.filename or not allowed_file(f.filename):
                continue
            save_path, unique_fn, orig_name, file_sz = save_raw_image(f, upload_folder)
            saved_items.append({
                "page_number": idx + 1,
                "save_path": save_path,
                "unique_filename": unique_fn,
                "original_name": orig_name,
                "file_size_bytes": file_sz
            })

        def process_image_page_task(item):
            p_num = item["page_number"]
            print(f"[Notebook Batch] Parallel processing image {p_num}/{len(saved_items)}: {item['original_name']}...")
            processed = process_saved_image(
                save_path=item["save_path"],
                unique_filename=item["unique_filename"],
                original_name=item["original_name"],
                file_size_bytes=item["file_size_bytes"],
                api_key=api_key
            )
            transcribed_text = processed.get("extracted_text", "")
            lines = [l.strip() for l in (transcribed_text or "").split('\n') if l.strip()]
            p_title = lines[0].lstrip('#-• ').strip() if lines else f"Page {p_num}"
            if len(p_title) > 40:
                p_title = p_title[:37] + "..."

            img_url = persist_image_file(processed["file_path"], processed["filename"], user_id=user_id)
            return {
                "page_number": p_num,
                "title": p_title or f"Page {p_num}",
                "content": transcribed_text or f"Notes digitized from {item['original_name']}.",
                "extracted_text": transcribed_text,
                "image_filename": processed["filename"],
                "image_path": img_url,
                "image_metadata": processed.get("metadata"),
                "ai_summary": processed.get("ai_insights")
            }

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            image_results = list(executor.map(process_image_page_task, saved_items))

        for p_data in sorted(image_results, key=lambda x: x["page_number"]):
            page = add_notebook_page(
                notebook_id=notebook_id,
                page_number=p_data["page_number"],
                title=p_data["title"],
                content=p_data["content"],
                extracted_text=p_data["extracted_text"],
                image_filename=p_data["image_filename"],
                image_path=p_data["image_path"],
                image_metadata=p_data.get("image_metadata"),
                ai_summary=p_data.get("ai_summary"),
                user_id=user_id
            )
            processed_pages.append(page)

    full_notebook = get_notebook_by_id(notebook_id, include_pages=True, user_id=user_id)
    return jsonify({
        "message": f"Successfully created notebook with {len(processed_pages)} page(s)!",
        "notebook": full_notebook
    }), 201


@notebooks_bp.route("/api/notebooks/<int:notebook_id>/pages", methods=["POST"])
@optional_auth
def add_page(notebook_id):
    """
    Adds one or more handwritten photos/PDF pages to an existing notebook.
    Supports single file, multiple files (files), or a scanned PDF.
    """
    user_id = request.user_id
    nb = get_notebook_by_id(notebook_id, include_pages=False)
    if not nb or not _can_mutate_row(nb, user_id):
        return jsonify({"error": "Notebook not found."}), 404

    api_key = (request.headers.get("X-Gemini-Key") or request.form.get("gemini_api_key") or "").strip()
    upload_folder = current_app.config["UPLOAD_FOLDER"]
    os.makedirs(upload_folder, exist_ok=True)

    files = request.files.getlist("files") or request.files.getlist("file")
    added_pages = []

    if files and len(files) > 0 and files[0].filename:
        if len(files) == 1 and files[0].filename.lower().endswith('.pdf'):
            pdf_path = os.path.join(upload_folder, secure_filename(files[0].filename))
            files[0].save(pdf_path)
            page_image_paths = split_pdf_to_images(pdf_path, upload_folder)

            def transcribe_add_pdf_task(page_tuple):
                idx, img_path = page_tuple
                transcribed_text = extract_handwriting_text(img_path, api_key=api_key)
                lines = [l.strip() for l in (transcribed_text or "").split('\n') if l.strip()]
                p_title = lines[0].lstrip('#-• ').strip() if lines else f"New Page {idx + 1}"
                if len(p_title) > 40:
                    p_title = p_title[:37] + "..."
                img_name = os.path.basename(img_path)
                img_url = persist_image_file(img_path, img_name, user_id=user_id)
                return {
                    "order": idx,
                    "title": p_title,
                    "content": transcribed_text or "New page notes.",
                    "extracted_text": transcribed_text,
                    "image_filename": img_name,
                    "image_path": img_url
                }

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
                pdf_results = list(executor.map(transcribe_add_pdf_task, enumerate(page_image_paths)))

            for p_data in sorted(pdf_results, key=lambda x: x["order"]):
                page = add_notebook_page(
                    notebook_id=notebook_id,
                    title=p_data["title"],
                    content=p_data["content"],
                    extracted_text=p_data["extracted_text"],
                    image_filename=p_data["image_filename"],
                    image_path=p_data["image_path"],
                    user_id=user_id
                )
                added_pages.append(page)
        else:
            saved_items = []
            for idx, f in enumerate(files):
                if not f or not f.filename or not allowed_file(f.filename):
                    continue
                save_path, unique_fn, orig_name, file_sz = save_raw_image(f, upload_folder)
                saved_items.append({
                    "order": idx,
                    "save_path": save_path,
                    "unique_filename": unique_fn,
                    "original_name": orig_name,
                    "file_size_bytes": file_sz
                })

            def transcribe_add_image_task(item):
                processed = process_saved_image(
                    save_path=item["save_path"],
                    unique_filename=item["unique_filename"],
                    original_name=item["original_name"],
                    file_size_bytes=item["file_size_bytes"],
                    api_key=api_key
                )
                transcribed_text = processed.get("extracted_text", "")
                lines = [l.strip() for l in (transcribed_text or "").split('\n') if l.strip()]
                p_title = lines[0].lstrip('#-• ').strip() if lines else "New Page"
                if len(p_title) > 40:
                    p_title = p_title[:37] + "..."
                img_url = persist_image_file(processed["file_path"], processed["filename"], user_id=user_id)
                return {
                    "order": item["order"],
                    "title": p_title,
                    "content": transcribed_text or f"Notes digitized from {item['original_name']}.",
                    "extracted_text": transcribed_text,
                    "image_filename": processed["filename"],
                    "image_path": img_url,
                    "image_metadata": processed.get("metadata"),
                    "ai_summary": processed.get("ai_insights")
                }

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
                image_results = list(executor.map(transcribe_add_image_task, saved_items))

            for p_data in sorted(image_results, key=lambda x: x["order"]):
                page = add_notebook_page(
                    notebook_id=notebook_id,
                    title=p_data["title"],
                    content=p_data["content"],
                    extracted_text=p_data["extracted_text"],
                    image_filename=p_data["image_filename"],
                    image_path=p_data["image_path"],
                    image_metadata=p_data.get("image_metadata"),
                    ai_summary=p_data.get("ai_summary"),
                    user_id=user_id
                )
                added_pages.append(page)
    else:
        data = request.get_json() or {}
        page = add_notebook_page(
            notebook_id=notebook_id,
            title=data.get("title", "Untitled Page"),
            content=data.get("content", ""),
            extracted_text=data.get("extracted_text"),
            user_id=user_id
        )
        added_pages.append(page)

    full_nb = get_notebook_by_id(notebook_id, include_pages=True, user_id=user_id)
    return jsonify({
        "message": f"Successfully added {len(added_pages)} page(s) to notebook.",
        "pages": added_pages,
        "notebook": full_nb
    }), 201


@notebooks_bp.route("/api/notebooks/<int:notebook_id>/pages/<int:page_id>", methods=["PUT"])
@optional_auth
def edit_page(notebook_id, page_id):
    """Updates a single page's text or title."""
    data = request.get_json() or {}
    updated = update_notebook_page(
        page_id=page_id,
        title=data.get("title"),
        content=data.get("content"),
        page_number=data.get("page_number"),
        user_id=request.user_id,
        notebook_id=notebook_id
    )
    if not updated:
        return jsonify({"error": "Page not found."}), 404
    return jsonify({"message": "Page updated.", "page": updated}), 200


@notebooks_bp.route("/api/notebooks/<int:notebook_id>/pages/<int:page_id>", methods=["DELETE"])
@optional_auth
def remove_page(notebook_id, page_id):
    """Deletes a page from a notebook."""
    deleted = delete_notebook_page(page_id, user_id=request.user_id, notebook_id=notebook_id)
    if not deleted:
        return jsonify({"error": "Page not found."}), 404

    delete_stored_image(
        deleted.get("image_path"),
        upload_folder=current_app.config.get("UPLOAD_FOLDER"),
        image_filename=deleted.get("image_filename")
    )
    return jsonify({"message": "Page deleted.", "id": page_id}), 200


@notebooks_bp.route("/api/notebooks/<int:notebook_id>/reorder", methods=["POST"])
@optional_auth
def reorder_pages(notebook_id):
    """Reorders pages in a notebook."""
    data = request.get_json() or {}
    page_ids = data.get("page_ids", [])
    if not page_ids:
        return jsonify({"error": "page_ids array required."}), 400

    updated_nb = reorder_notebook_pages(notebook_id, page_ids, user_id=request.user_id)
    if not updated_nb:
        return jsonify({"error": "Notebook not found."}), 404
    return jsonify({"message": "Pages reordered.", "notebook": updated_nb}), 200


@notebooks_bp.route("/api/notebooks/<int:notebook_id>/export-pdf", methods=["GET"])
@optional_auth
def export_pdf(notebook_id):
    """Builds and streams a clean printable PDF document for the notebook."""
    notebook = get_notebook_by_id(notebook_id, include_pages=True, user_id=request.user_id)
    if not notebook:
        return jsonify({"error": "Notebook not found."}), 404

    pdf_buffer = io.BytesIO()
    generate_notebook_pdf(notebook, pdf_buffer)
    pdf_buffer.seek(0)

    clean_filename = secure_filename(notebook.get("title", "notebook")).lower() or "notebook"
    return send_file(
        pdf_buffer,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"{clean_filename}.pdf"
    )


@notebooks_bp.route("/api/notebooks/<int:notebook_id>/export-md", methods=["GET"])
@optional_auth
def export_markdown(notebook_id):
    """Streams a consolidated Markdown bundle for the notebook."""
    notebook = get_notebook_by_id(notebook_id, include_pages=True, user_id=request.user_id)
    if not notebook:
        return jsonify({"error": "Notebook not found."}), 404

    md_content = generate_notebook_markdown(notebook)
    clean_filename = secure_filename(notebook.get("title", "notebook")).lower() or "notebook"

    return Response(
        md_content,
        mimetype="text/markdown",
        headers={"Content-Disposition": f"attachment; filename={clean_filename}.md"}
    )


# =========================================================================
# GROUNDED RAG NOTEBOOK CHAT & AI Q&A ASSISTANT
# =========================================================================

@notebooks_bp.route("/api/notebooks/<int:notebook_id>/chat", methods=["POST"])
@optional_auth
def chat_with_notebook(notebook_id):
    """
    Executes a Grounded RAG Q&A query over the full multi-page notebook context.
    Returns the answer with page citations and persists the message to conversation history.
    """
    from backend.services.rag_service import query_notebook_rag
    from backend.db import get_notebook_chat_messages, save_notebook_chat_message

    notebook = get_notebook_by_id(notebook_id, include_pages=True, user_id=request.user_id)
    if not notebook:
        return jsonify({"error": "Notebook not found."}), 404

    data = request.get_json() or {}
    user_query = (data.get("message") or "").strip()
    current_page = data.get("current_page")
    scope = data.get("scope", "all_pages")
    if not user_query:
        return jsonify({"error": "Message is required."}), 400

    api_key = (request.headers.get("X-Gemini-Key") or request.form.get("gemini_api_key") or data.get("gemini_api_key") or "").strip()

    history = get_notebook_chat_messages(notebook_id, user_id=request.user_id)

    user_msg = save_notebook_chat_message(
        notebook_id=notebook_id,
        role="user",
        content=user_query,
        user_id=request.user_id
    )

    rag_result = query_notebook_rag(
        notebook=notebook,
        user_query=user_query,
        chat_history=history,
        api_key=api_key,
        current_page_number=current_page,
        scope=scope
    )

    assistant_msg = save_notebook_chat_message(
        notebook_id=notebook_id,
        role="assistant",
        content=rag_result["reply"],
        citations=rag_result.get("citations", []),
        model_used=rag_result.get("model", "gemini-3.6-flash"),
        user_id=request.user_id
    )

    return jsonify({
        "reply": rag_result["reply"],
        "citations": rag_result.get("citations", []),
        "model": rag_result.get("model"),
        "source": rag_result.get("source"),
        "user_message": user_msg,
        "assistant_message": assistant_msg
    }), 200


@notebooks_bp.route("/api/notebooks/<int:notebook_id>/chat", methods=["GET"])
@optional_auth
def get_chat_history(notebook_id):
    """Retrieves full conversation history for this notebook."""
    from backend.db import get_notebook_chat_messages
    nb = get_notebook_by_id(notebook_id, include_pages=False, user_id=request.user_id)
    if not nb:
        return jsonify({"error": "Notebook not found."}), 404

    messages = get_notebook_chat_messages(notebook_id, user_id=request.user_id)
    return jsonify({"messages": messages, "count": len(messages)}), 200


@notebooks_bp.route("/api/notebooks/<int:notebook_id>/chat", methods=["DELETE"])
@optional_auth
def clear_chat(notebook_id):
    """Clears conversation history for this notebook."""
    from backend.db import clear_notebook_chat_messages
    nb = get_notebook_by_id(notebook_id, include_pages=False, user_id=request.user_id)
    if not nb:
        return jsonify({"error": "Notebook not found."}), 404

    clear_notebook_chat_messages(notebook_id, user_id=request.user_id)
    return jsonify({"message": "Chat history cleared.", "notebook_id": notebook_id}), 200


@notebooks_bp.route("/api/notebooks/<int:notebook_id>/related", methods=["GET"])
@optional_auth
def get_related_notebooks(notebook_id):
    """Computes and returns related notebooks with shared topics and cross-links."""
    from backend.services.rag_service import find_cross_notebook_links
    current_nb = get_notebook_by_id(notebook_id, include_pages=True, user_id=request.user_id)
    if not current_nb:
        return jsonify({"error": "Notebook not found."}), 404

    all_notebooks = []
    for nb in get_all_notebooks(user_id=request.user_id):
        full_nb = get_notebook_by_id(nb["id"], include_pages=True, user_id=request.user_id)
        if full_nb:
            all_notebooks.append(full_nb)

    recommendations = find_cross_notebook_links(current_nb, all_notebooks)
    return jsonify({
        "notebook_id": notebook_id,
        "related": recommendations,
        "count": len(recommendations)
    }), 200

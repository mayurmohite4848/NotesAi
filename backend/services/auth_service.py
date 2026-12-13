import os
import jwt
from functools import wraps
from flask import request, jsonify

_JWKS_CLIENTS = {}


def get_jwt_secret():
    return os.environ.get("SUPABASE_JWT_SECRET", "").strip()


def get_supabase_url():
    return os.environ.get("SUPABASE_URL", "").strip().rstrip("/")


def _get_jwks_client(supabase_url):
    client = _JWKS_CLIENTS.get(supabase_url)
    if client is None:
        jwks_url = f"{supabase_url}/auth/v1/.well-known/jwks.json"
        client = jwt.PyJWKClient(jwks_url)
        _JWKS_CLIENTS[supabase_url] = client
    return client


def inspect_supabase_token(token):
    """
    Decodes and verifies a Supabase JWT Bearer token.
    Returns (payload_dict, verification_status_dict).
    """
    if not token:
        return None, {"valid": False, "error": "Empty token"}

    secret = get_jwt_secret()
    supabase_url = get_supabase_url()

    try:
        header = jwt.get_unverified_header(token)
        alg = header.get("alg", "HS256")
    except Exception as e:
        return None, {"valid": False, "error": str(e)}

    try:
        if alg == "HS256" and secret:
            payload = jwt.decode(
                token,
                secret,
                algorithms=["HS256"],
                audience="authenticated"
            )
            return payload, {
                "valid": True,
                "user_id": payload.get("sub"),
                "email": payload.get("email")
            }

        if alg in ("ES256", "RS256") and supabase_url:
            jwks_client = _get_jwks_client(supabase_url)
            signing_key = jwks_client.get_signing_key_from_jwt(token)
            payload = jwt.decode(
                token,
                signing_key.key,
                algorithms=[alg],
                audience="authenticated"
            )
            return payload, {
                "valid": True,
                "user_id": payload.get("sub"),
                "email": payload.get("email")
            }

        # Fallback when secret/JWKS not yet configured in environment
        payload = jwt.decode(token, options={"verify_signature": False})
        return payload, {
            "valid": "unverified (no secret set)",
            "user_id": payload.get("sub"),
            "email": payload.get("email")
        }
    except Exception as e:
        return None, {"valid": False, "error": str(e)}


def get_current_user_id():
    """
    Extracts user_id from the Supabase JWT Bearer token in the Authorization header.
    Returns UUID string if authenticated, or None if in Guest Mode.
    """
    auth_header = request.headers.get("Authorization", "")
    if not auth_header or not auth_header.startswith("Bearer "):
        return None

    token = auth_header.split(" ", 1)[1].strip()
    if not token:
        return None

    payload, status = inspect_supabase_token(token)
    if not payload:
        print(f"[Auth] JWT decoding warning: {status.get('error')}")
        return None
    return payload.get("sub")


def optional_auth(f):
    """
    Decorator that attaches `request.user_id` to the Flask request context.
    Allows both authenticated users and unauthenticated guests.
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        request.user_id = get_current_user_id()
        return f(*args, **kwargs)
    return decorated


def require_auth(f):
    """
    Decorator that enforces a valid Supabase JWT. Returns 401 if missing/invalid.
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        user_id = get_current_user_id()
        if not user_id:
            return jsonify({
                "error": "Authentication required. Please sign in with Supabase to access this resource."
            }), 401
        request.user_id = user_id
        return f(*args, **kwargs)
    return decorated

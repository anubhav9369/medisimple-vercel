# api/_lib/http.py — shared request/response helpers for the API routes.
# Not a route itself (underscore-prefixed module inside api/_lib/).
# Stdlib only, mirroring the pattern proven in the ResumeAI Vercel build.
import base64
import json
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler

MAX_UPLOAD_BYTES = 4 * 1024 * 1024  # 4 MB — Vercel request bodies cap at ~4.5 MB
MAX_TEXT_CHARS = 8000


def send_json(handler: BaseHTTPRequestHandler, status: int, payload: dict) -> None:
    body = json.dumps(payload).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def send_error(handler: BaseHTTPRequestHandler, status: int, message: str) -> None:
    send_json(handler, status, {"error": message})


def read_body(handler: BaseHTTPRequestHandler) -> bytes:
    length = int(handler.headers.get("Content-Length") or 0)
    return handler.rfile.read(length) if length > 0 else b""


def read_json(handler: BaseHTTPRequestHandler) -> dict:
    body = read_body(handler)
    if not body:
        return {}
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def parse_multipart(handler: BaseHTTPRequestHandler, body: bytes):
    """Extract (file_bytes, filename, mime_type, fields) from multipart.

    Returns (file_bytes or None, filename or None, mime or None, fields).
    Uses only stdlib email.
    """
    content_type = handler.headers.get("Content-Type", "")
    msg = BytesParser(policy=default).parsebytes(
        b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + body
    )
    file_bytes = None
    filename = None
    mime_type = None
    fields: dict[str, str] = {}
    if msg.is_multipart():
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            fname = part.get_filename()
            payload = part.get_payload(decode=True) or b""
            if fname:
                file_bytes = payload
                filename = fname
                mime_type = part.get_content_type() or ""
            elif name:
                fields[name] = payload.decode("utf-8", "replace")
    return file_bytes, filename, mime_type, fields


def decode_file_input(handler: BaseHTTPRequestHandler):
    """Accept a file as multipart upload, raw body, or base64 JSON.

    Returns (file_bytes or None, filename or None, mime or None,
    error message or None).
    """
    content_type = handler.headers.get("Content-Type", "")
    body = read_body(handler)
    if not body:
        return None, None, None, "No file uploaded."
    if len(body) > MAX_UPLOAD_BYTES + 1024 * 1024:  # allow base64 overhead
        return None, None, None, "File is too large (max 4 MB)."
    if content_type.startswith("multipart/"):
        file_bytes, filename, mime_type, _fields = parse_multipart(handler, body)
        if file_bytes is None:
            return None, None, None, "No file found in the upload."
        if len(file_bytes) > MAX_UPLOAD_BYTES:
            return None, None, None, "File is too large (max 4 MB)."
        return file_bytes, filename, mime_type, None
    if content_type.startswith(("application/pdf", "image/")):
        if len(body) > MAX_UPLOAD_BYTES:
            return None, None, None, "File is too large (max 4 MB)."
        return body, None, content_type.split(";")[0].strip(), None
    # JSON with base64-encoded file
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None, None, None, "Unsupported upload format."
    if not isinstance(data, dict):
        return None, None, None, "Unsupported upload format."
    b64 = data.get("file_base64") or data.get("pdf_base64") or data.get("image_base64")
    if not b64:
        return None, None, None, "No file found in the upload."
    try:
        file_bytes = base64.b64decode(b64, validate=True)
    except Exception:
        return None, None, None, "Invalid base64 file data."
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        return None, None, None, "File is too large (max 4 MB)."
    mime_type = data.get("mime_type") or ""
    return file_bytes, data.get("filename"), mime_type, None

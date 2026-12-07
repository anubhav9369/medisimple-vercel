# api/extract.py — POST /api/extract
# Extracts medical text from a PDF or an image, or passes pasted text
# through (truncated). Two-call design, matching the Streamlit UX:
# the frontend shows the extracted text preview before the user hits
# Simplify, so extraction and simplification stay separate calls.
#
# Accepts: multipart upload (pdf / jpg / jpeg / png), raw
# application/pdf or image/* body, or JSON
#   {text} | {file_base64, mime_type, filename}
#   | {pdf_base64} | {image_base64, mime_type}
# Returns: {text, chars, source, truncated, ocr_used}
# Text-based PDFs need no API key; scanned pages / images do (Gemini
# vision OCR) — without a key that path returns a clean 500, never a
# traceback.
import base64
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from http.server import BaseHTTPRequestHandler

from _lib.core import (
    ConfigError,
    GeminiError,
    MAX_CHARS,
    extract_text_from_image,
    extract_text_from_pdf,
    truncate_text,
)
from _lib.http import decode_file_input, read_json, send_error, send_json


def _api_key() -> str | None:
    return os.environ.get("GEMINI_API_KEY") or None


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        content_type = self.headers.get("Content-Type", "")

        # Pasted text passes straight through (truncated, like the app).
        if content_type.startswith("application/json"):
            data = read_json(self)
            if isinstance(data.get("text"), str):
                text = truncate_text(data["text"])
                send_json(self, 200, {
                    "text": text,
                    "chars": len(text),
                    "source": "text",
                    "truncated": len(data["text"]) > MAX_CHARS,
                    "ocr_used": False,
                })
                return
            # Base64-encoded file in JSON (body already consumed, so
            # decode it here rather than via decode_file_input).
            b64 = (
                data.get("file_base64")
                or data.get("pdf_base64")
                or data.get("image_base64")
            )
            if not b64:
                send_error(self, 400, "No text or file provided.")
                return
            try:
                file_bytes = base64.b64decode(b64, validate=True)
            except Exception:
                send_error(self, 400, "Invalid base64 file data.")
                return
            if len(file_bytes) > 4 * 1024 * 1024:
                send_error(self, 400, "File is too large (max 4 MB).")
                return
            filename = data.get("filename") or ""
            mime_type = data.get("mime_type") or ""
            # Fall through to the shared file handling below.
            return self._handle_file(file_bytes, filename, mime_type)

        file_bytes, filename, mime_type, err = decode_file_input(self)
        if err:
            send_error(self, 400, err)
            return
        return self._handle_file(file_bytes, filename or "", mime_type or "")

    def _handle_file(self, file_bytes, filename, mime_type):
        name = (filename or "").lower()
        mime = (mime_type or "").lower()
        is_pdf = mime.startswith("application/pdf") or name.endswith(".pdf")
        is_image = (
            mime.startswith("image/")
            or name.endswith((".jpg", ".jpeg", ".png"))
        )
        if not is_pdf and not is_image:
            send_error(self, 400, "Please upload a PDF or an image (JPG/PNG).")
            return

        try:
            if is_pdf:
                result = extract_text_from_pdf(file_bytes, _api_key())
                source = "pdf"
            else:
                result = extract_text_from_image(file_bytes, _api_key() or "")
                source = "image"
        except ConfigError:
            send_error(self, 500, "The AI service is not configured.")
            return
        except GeminiError:
            send_error(self, 502, "The AI service is unavailable right now.")
            return
        except Exception:
            send_error(self, 400, "Could not read that file.")
            return

        text = result["text"]
        if not text.strip():
            send_json(self, 200, {
                "text": "",
                "chars": 0,
                "source": source,
                "truncated": False,
                "ocr_used": result["ocr_used"],
                "warning": "No text could be extracted from the file.",
            })
            return
        send_json(self, 200, {
            "text": text,
            "chars": len(text),
            "source": source,
            "truncated": text.endswith("[Text truncated for processing efficiency]"),
            "ocr_used": result["ocr_used"],
        })

    def do_GET(self):
        send_json(self, 200, {"ok": True, "endpoint": "extract"})

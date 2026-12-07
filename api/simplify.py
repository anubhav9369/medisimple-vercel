# api/simplify.py — POST /api/simplify
# Simplifies medical text with Gemini 2.5 Flash-Lite, using the exact
# 6-rule prompt from the Streamlit app.
#
# Accepts: JSON {text} — or, for a one-call image flow,
#   {image_base64, mime_type} (OCR + simplify in a single Gemini call),
#   or a multipart image upload.
# Returns: {simplified}
# Errors are clean and generic: empty input -> 400, harmful content ->
# 400 with the original refusal wording, missing key -> 500
# ("The AI service is not configured."), Gemini failure -> 502.
# No raw exception text is ever returned.
import base64
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from http.server import BaseHTTPRequestHandler

from _lib.core import (
    ConfigError,
    GeminiError,
    REFUSAL_MESSAGE,
    contains_harmful_content,
    downscale_image_bytes,
    ocr_image_bytes,
    simplify_text,
    truncate_text,
)
from _lib.http import (
    decode_file_input,
    read_json,
    send_error,
    send_json,
)


def _api_key() -> str | None:
    return os.environ.get("GEMINI_API_KEY") or None


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        content_type = self.headers.get("Content-Type", "")
        text = ""

        if content_type.startswith("application/json"):
            data = read_json(self)
            if isinstance(data.get("text"), str):
                text = data["text"]
            elif data.get("image_base64"):
                # One-call image flow: OCR with Gemini vision, then simplify.
                try:
                    image_bytes = base64.b64decode(
                        data["image_base64"], validate=True
                    )
                except Exception:
                    send_error(self, 400, "Invalid base64 image data.")
                    return
                try:
                    png_bytes, mime = downscale_image_bytes(image_bytes)
                    text = ocr_image_bytes(
                        png_bytes, data.get("mime_type") or mime, _api_key() or ""
                    )
                except ConfigError:
                    send_error(self, 500, "The AI service is not configured.")
                    return
                except GeminiError:
                    send_error(
                        self, 502, "The AI service is unavailable right now."
                    )
                    return
                except Exception:
                    send_error(self, 400, "Could not read that image.")
                    return
            else:
                send_error(self, 400, "No text or image provided.")
                return
        elif content_type.startswith(("multipart/", "image/")):
            file_bytes, _filename, mime_type, err = decode_file_input(self)
            if err:
                send_error(self, 400, err)
                return
            try:
                png_bytes, mime = downscale_image_bytes(file_bytes)
                text = ocr_image_bytes(
                    png_bytes, mime_type or mime, _api_key() or ""
                )
            except ConfigError:
                send_error(self, 500, "The AI service is not configured.")
                return
            except GeminiError:
                send_error(self, 502, "The AI service is unavailable right now.")
                return
            except Exception:
                send_error(self, 400, "Could not read that image.")
                return
        else:
            send_error(self, 400, "Unsupported request format.")
            return

        if not text or not text.strip():
            send_error(self, 400, "Please enter or upload medical text to simplify")
            return
        if contains_harmful_content(text):
            send_json(self, 400, {"error": REFUSAL_MESSAGE, "refused": True})
            return

        try:
            simplified = simplify_text(truncate_text(text), _api_key() or "")
        except ConfigError:
            send_error(self, 500, "The AI service is not configured.")
            return
        except GeminiError:
            send_error(self, 502, "The AI service is unavailable right now.")
            return
        except ValueError as e:
            send_error(self, 400, str(e))
            return
        except Exception:
            send_error(self, 500, "Something went wrong while simplifying.")
            return

        send_json(self, 200, {"simplified": simplified})

    def do_GET(self):
        send_json(self, 200, {"ok": True, "endpoint": "simplify"})

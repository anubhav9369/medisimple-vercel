# api/_lib/core.py — the MediSimplify processing logic, ported from the
# Streamlit app's app.py (anubhav9369/medisimple, main).
#
# What changed vs. the original (Route A, audit §7):
# - EasyOCR + PyTorch are GONE. OCR is now done by Gemini 3.5 Flash-Lite
#   itself (multimodal vision): scanned PDF pages and images are sent to
#   Gemini with an "extract all text verbatim" prompt. Same user-visible
#   behaviour, no local ML, fits Vercel serverless.
# - The Gemini SDK (google-generativeai) is replaced by plain stdlib
#   urllib calls to the Gemini REST API — lighter, no extra dependency,
#   and immune to the proxy-env httpx issue found in the ResumeAI build.
# - process_text now has a timeout (30 s per attempt) + one retry; the
#   original had neither.
# - No tempfile writes: PDFs are handled in memory (BytesIO). Nothing is
#   stored — uploads exist only for the duration of the request.
# - Errors are generic: no raw exception text is ever returned to the
#   client (the original surfaced str(e) in the UI).
#
# What is VERBATIM from the original:
# - the 8 harmful keywords and the substring-match filter
# - truncate_text (8,000 chars + "[Text truncated for processing efficiency]")
# - create_simplification_prompt (the 6 rules, word for word)
# - the PDF extraction rules: PyPDF2 first 10 pages, a page counts only
#   if it yields > 50 chars, early return if total > 200 chars; PyMuPDF
#   fallback first 5 pages, 150 DPI renders, downscale to max 1,500 px,
#   early exit once text > 5,000 chars.
# - the image downscale rule (max 1,500 px, LANCZOS).
import base64
import io
import json
import re
import time
import urllib.error
import urllib.request

MODEL = "gemini-3.5-flash-lite"  # 2.5 retired for new users (Gemini 404, 2026-12-08); Google names 3.5 as its replacement
GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    f"{MODEL}:generateContent"
)
REQUEST_TIMEOUT_S = 30

MAX_CHARS = 8000
MAX_PDF_PAGES = 10
MAX_FALLBACK_PAGES = 5
PAGE_MIN_CHARS = 50
EARLY_RETURN_CHARS = 200
EARLY_EXIT_CHARS = 5000
MAX_IMAGE_DIM = 1500
RENDER_DPI = 150

HARMFUL_KEYWORDS = [
    "suicide", "self-harm", "overdose", "abuse", "violence",
    "emergency", "critical", "life-threatening",
]

REFUSAL_MESSAGE = (
    "This text contains sensitive content. "
    "Please consult a healthcare professional directly."
)


class ConfigError(Exception):
    """The Gemini API key is not configured."""


class GeminiError(Exception):
    """The Gemini API call failed (generic — no provider detail leaked)."""


def contains_harmful_content(text: str) -> bool:
    return any(keyword in text.lower() for keyword in HARMFUL_KEYWORDS)


def truncate_text(text: str, max_chars: int = MAX_CHARS) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + "\n\n[Text truncated for processing efficiency]"


def create_simplification_prompt(medical_text: str) -> str:
    # Pre-process to remove excessive whitespace
    cleaned_text = re.sub(r"\s+", " ", medical_text.strip())

    return f"""
    You are a medical communication expert. Convert this complex medical text into simple, 
    easy-to-understand English for patients. Be concise but complete:
    
    Rules:
    1. Replace medical jargon with everyday terms
    2. Use short sentences and simple language
    3. Maintain all critical medical information
    4. Add brief explanations for unavoidable technical terms
    5. Use bullet points for lists
    6. Keep the explanation under 500 words
    
    Medical Text:
    {cleaned_text}
    
    Simplified Version:
    """


def _gemini_call(parts: list, api_key: str) -> str:
    """One Gemini generateContent call via REST. Returns the response text.

    Raises ConfigError if no key, GeminiError on any failure (after retry).
    """
    if not api_key:
        raise ConfigError("Gemini API key is not configured.")
    body = json.dumps({"contents": [{"parts": parts}]}).encode("utf-8")
    for attempt in range(2):  # first try + 1 retry
        req = urllib.request.Request(
            GEMINI_URL,
            data=body,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_S) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            candidates = payload.get("candidates") or []
            if not candidates:
                raise GeminiError("The AI service returned no answer.")
            parts_out = (candidates[0].get("content") or {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts_out).strip()
            if not text:
                raise GeminiError("The AI service returned an empty answer.")
            return text
        except GeminiError:
            raise
        except urllib.error.HTTPError as e:
            # Log the real status + first 200 chars of Gemini's error body
            # to the SERVER logs only (never to the client) so a bad key
            # vs bad model vs quota can be told apart. Added 2026-12-08:
            # the UI error is generic, so three live failures were
            # undiagnosable from the browser alone.
            try:
                _detail = e.read().decode("utf-8", "replace")[:200]
            except Exception:
                _detail = ""
            print(f"[gemini] HTTP {e.code}: {_detail}", flush=True)
            # 429 / 5xx are worth one retry; 4xx (bad key, bad request) are not.
            if e.code in (429, 500, 502, 503, 504) and attempt == 0:
                time.sleep(1)
                continue
            raise GeminiError("The AI service is unavailable right now.")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if attempt == 0:
                time.sleep(1)
                continue
            raise GeminiError("The AI service is unavailable right now.")
    raise GeminiError("The AI service is unavailable right now.")


def simplify_text(text: str, api_key: str) -> str:
    """Simplify medical text with Gemini. Assumes the caller already ran
    the safety filter and truncation; both are re-checked here for defence.
    """
    if not text or not text.strip():
        raise ValueError("No medical text provided.")
    if contains_harmful_content(text):
        raise ValueError(REFUSAL_MESSAGE)
    prompt = create_simplification_prompt(truncate_text(text))
    return _gemini_call([{"text": prompt}], api_key)


def ocr_image_bytes(image_bytes: bytes, mime_type: str, api_key: str) -> str:
    """Extract text from an image with Gemini vision (replaces EasyOCR).

    The image must already be downscaled to max 1,500 px. Returns the
    extracted text, truncated to 8,000 chars.
    """
    if not api_key:
        raise ConfigError("Gemini API key is not configured.")
    b64 = base64.b64encode(image_bytes).decode("ascii")
    parts = [
        {
            "text": (
                "Extract all text visible in this image verbatim, "
                "preserving line breaks. Do not summarise, explain, or "
                "add anything that is not in the image. If no text is "
                "visible, reply with an empty string."
            )
        },
        {"inline_data": {"mime_type": mime_type or "image/png", "data": b64}},
    ]
    return truncate_text(_gemini_call(parts, api_key))


def downscale_image_bytes(image_bytes: bytes) -> tuple[bytes, str]:
    """Downscale an image to max 1,500 px (LANCZOS), return PNG bytes + mime.

    Same size rule as the original extract_text_from_image().
    """
    from PIL import Image

    image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    if image.width > MAX_IMAGE_DIM or image.height > MAX_IMAGE_DIM:
        image.thumbnail((MAX_IMAGE_DIM, MAX_IMAGE_DIM), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue(), "image/png"


def extract_text_from_pdf(pdf_bytes: bytes, api_key: str | None = None) -> dict:
    """Extract text from a PDF, same rules as the original app.

    Returns {"text": str, "ocr_used": bool}. The OCR branch (scanned pages)
    needs a Gemini key; if a scanned page is hit without one, ConfigError
    is raised — text-based PDFs never need the key.
    """
    import fitz  # PyMuPDF (lazy: only needed for the fallback path)
    import PyPDF2

    text = ""
    ocr_used = False

    # First try PyPDF2 (fastest), first 10 pages.
    reader = PyPDF2.PdfReader(io.BytesIO(pdf_bytes))
    for page in reader.pages[:MAX_PDF_PAGES]:
        page_text = page.extract_text()
        if page_text and len(page_text.strip()) > PAGE_MIN_CHARS:
            text += page_text + "\n"

    # If PyPDF2 got good results, return early.
    if len(text.strip()) > EARLY_RETURN_CHARS:
        return {"text": truncate_text(text), "ocr_used": False}

    # Fallback to PyMuPDF, first 5 pages.
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        for page_num, page in enumerate(doc[:MAX_FALLBACK_PAGES], start=1):
            page_text = page.get_text("text")
            if page_text and len(page_text.strip()) > PAGE_MIN_CHARS:
                text += page_text + "\n"
            else:
                # Scanned page: render at 150 DPI and OCR with Gemini vision.
                if not api_key:
                    raise ConfigError(
                        "This PDF needs image reading, which requires the "
                        "AI service to be configured."
                    )
                pix = page.get_pixmap(dpi=RENDER_DPI)
                from PIL import Image

                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                if img.width > MAX_IMAGE_DIM or img.height > MAX_IMAGE_DIM:
                    img.thumbnail(
                        (MAX_IMAGE_DIM, MAX_IMAGE_DIM), Image.Resampling.LANCZOS
                    )
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                ocr_used = True
                page_ocr = ocr_image_bytes(buf.getvalue(), "image/png", api_key)
                if page_ocr:
                    text += page_ocr + "\n"

            # Early exit if we have enough text.
            if len(text) > EARLY_EXIT_CHARS:
                break
    finally:
        doc.close()

    return {"text": truncate_text(text), "ocr_used": ocr_used}


def extract_text_from_image(image_bytes: bytes, api_key: str) -> dict:
    """Extract text from an uploaded image via Gemini vision.

    Same downscale rule as the original; EasyOCR is gone.
    """
    png_bytes, mime_type = downscale_image_bytes(image_bytes)
    text = ocr_image_bytes(png_bytes, mime_type, api_key)
    return {"text": truncate_text(text), "ocr_used": True}

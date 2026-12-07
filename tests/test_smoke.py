"""Smoke tests for the MediSimplify Vercel port. No network, no real key.

Run:  .venv/bin/python -m pytest tests/test_smoke.py -q
   or .venv/bin/python tests/test_smoke.py
Covers: safety filter, truncation, the simplification prompt (verbatim
rules), Gemini REST client (mocked, incl. retry), PDF extraction
(PyPDF2 path + scanned-page Gemini-vision fallback), image OCR path,
and the HTTP handlers' validation paths.
Live Gemini calls are NOT tested here (no key in this environment).
"""
import base64
import io
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "api"))

from _lib import core
from _lib.core import (
    ConfigError,
    GeminiError,
    REFUSAL_MESSAGE,
    contains_harmful_content,
    create_simplification_prompt,
    extract_text_from_pdf,
    simplify_text,
    truncate_text,
)

SAMPLE_TEXT = (
    "The patient shows signs of cardiomegaly with pulmonary edema. "
    "Echocardiogram reveals left ventricular ejection fraction of 35%. "
    "Recommend cardiology follow-up."
)

REAL_URLOPEN = urllib.request.urlopen


class FakeHTTPResponse:
    """Stands in for a urllib response object."""

    def __init__(self, payload: dict):
        self._payload = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def gemini_payload(text: str) -> dict:
    return {"candidates": [{"content": {"parts": [{"text": text}]}}]}


def make_pdf_bytes(text: str) -> bytes:
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def make_blank_pdf_bytes() -> bytes:
    import fitz

    doc = fitz.open()
    doc.new_page()  # no text at all -> scanned-page path
    data = doc.tobytes()
    doc.close()
    return data


def make_png_bytes(text: str = "lab report") -> bytes:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (400, 100), "white")
    ImageDraw.Draw(img).text((10, 40), text, fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class GeminiMock:
    """Intercepts only Gemini REST calls; delegates everything else to the
    real urlopen (so the test's own localhost HTTP calls still work)."""

    def __init__(self, script):
        # script: list of ("ok", text) | ("http_error", code) entries,
        # consumed in order; repeats the last entry if exhausted.
        self.script = list(script)
        self.calls = []

    def __call__(self, req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if "generativelanguage.googleapis.com" not in url:
            return REAL_URLOPEN(req, timeout=timeout)
        self.calls.append(url)
        entry = self.script[min(len(self.calls) - 1, len(self.script) - 1)]
        kind, value = entry
        if kind == "ok":
            return FakeHTTPResponse(gemini_payload(value))
        if kind == "http_error":
            raise urllib.error.HTTPError(url, value, "mock error", {}, None)
        if kind == "empty":
            return FakeHTTPResponse({"candidates": []})
        raise AssertionError(f"unknown script entry {entry!r}")


class TestSafety(unittest.TestCase):
    def test_all_keywords_refused(self):
        for kw in ["suicide", "self-harm", "overdose", "abuse", "violence",
                   "emergency", "critical", "life-threatening"]:
            self.assertTrue(contains_harmful_content(f"note about {kw}"),
                            kw)

    def test_keyword_case_insensitive(self):
        self.assertTrue(contains_harmful_content("CRITICAL condition"))

    def test_benign_text_passes(self):
        self.assertFalse(contains_harmful_content(SAMPLE_TEXT))

    def test_critical_in_lab_report_is_a_false_positive(self):
        # Known wart from the original: "critical" appears in ordinary
        # reports. Behaviour is preserved for parity, not fixed.
        self.assertTrue(contains_harmful_content(
            "Critical values were reported to the physician."))


class TestTruncate(unittest.TestCase):
    def test_short_unchanged(self):
        self.assertEqual(truncate_text("abc"), "abc")

    def test_exactly_8000_unchanged(self):
        self.assertEqual(len(truncate_text("x" * 8000)), 8000)

    def test_long_truncated_with_notice(self):
        out = truncate_text("x" * 9000)
        self.assertTrue(out.startswith("x" * 8000))
        self.assertIn("[Text truncated for processing efficiency]", out)


class TestPrompt(unittest.TestCase):
    def test_six_rules_verbatim(self):
        prompt = create_simplification_prompt(SAMPLE_TEXT)
        for rule in [
            "Replace medical jargon with everyday terms",
            "Use short sentences and simple language",
            "Maintain all critical medical information",
            "Add brief explanations for unavoidable technical terms",
            "Use bullet points for lists",
            "Keep the explanation under 500 words",
        ]:
            self.assertIn(rule, prompt)

    def test_whitespace_collapsed_and_text_included(self):
        prompt = create_simplification_prompt("a   lot\n\n of   space")
        self.assertIn("a lot of space", prompt)
        # The raw un-collapsed input must not survive into the prompt.
        self.assertNotIn("a   lot", prompt)


class TestGeminiClient(unittest.TestCase):
    def setUp(self):
        self._orig = urllib.request.urlopen

    def tearDown(self):
        urllib.request.urlopen = self._orig

    def test_simplify_returns_text(self):
        urllib.request.urlopen = GeminiMock(
            [("ok", "Simple version: the heart is enlarged.")])
        out = simplify_text(SAMPLE_TEXT, "dummy-key")
        self.assertIn("heart is enlarged", out)

    def test_retry_on_500_then_success(self):
        mock = GeminiMock([("http_error", 500),
                           ("ok", "Recovered answer.")])
        urllib.request.urlopen = mock
        out = simplify_text(SAMPLE_TEXT, "dummy-key")
        self.assertIn("Recovered", out)
        self.assertEqual(len(mock.calls), 2)

    def test_no_retry_on_400(self):
        mock = GeminiMock([("http_error", 400)])
        urllib.request.urlopen = mock
        with self.assertRaises(GeminiError):
            simplify_text(SAMPLE_TEXT, "dummy-key")
        self.assertEqual(len(mock.calls), 1)

    def test_missing_key_raises_config_error(self):
        with self.assertRaises(ConfigError):
            simplify_text(SAMPLE_TEXT, "")

    def test_empty_candidates_raises(self):
        urllib.request.urlopen = GeminiMock([("empty", None)])
        with self.assertRaises(GeminiError):
            simplify_text(SAMPLE_TEXT, "dummy-key")

    def test_harmful_text_refused_before_api_call(self):
        mock = GeminiMock([("ok", "should not be called")])
        urllib.request.urlopen = mock
        with self.assertRaises(ValueError):
            simplify_text("patient shows critical condition", "dummy-key")
        self.assertEqual(len(mock.calls), 0)


class TestPdfExtraction(unittest.TestCase):
    def setUp(self):
        self._orig = urllib.request.urlopen

    def tearDown(self):
        urllib.request.urlopen = self._orig

    def test_text_pdf_no_key_needed(self):
        # Text must exceed the original's thresholds to take the PyPDF2
        # early-return path: > 50 chars on the page, > 200 chars total.
        pdf = make_pdf_bytes(
            "Cardiomegaly noted on chest x-ray report today. "
            "Pulmonary edema is present in both lung fields. "
            "The patient should follow up with cardiology soon. "
            "Echocardiogram shows reduced ejection fraction."
        )
        result = extract_text_from_pdf(pdf)
        self.assertIn("Cardiomegaly", result["text"])
        self.assertFalse(result["ocr_used"])

    def test_scanned_pdf_without_key_raises_config_error(self):
        pdf = make_blank_pdf_bytes()
        with self.assertRaises(ConfigError):
            extract_text_from_pdf(pdf)

    def test_scanned_pdf_with_mocked_gemini_ocr(self):
        urllib.request.urlopen = GeminiMock(
            [("ok", "Scanned report text: normal sinus rhythm.")])
        pdf = make_blank_pdf_bytes()
        result = extract_text_from_pdf(pdf, api_key="dummy-key")
        self.assertIn("normal sinus rhythm", result["text"])
        self.assertTrue(result["ocr_used"])


class TestHandlers(unittest.TestCase):
    """Spin up the real handler classes on localhost. Gemini calls are
    mocked; validation and error paths are exact."""

    @classmethod
    def setUpClass(cls):
        cls._orig_urlopen = urllib.request.urlopen
        cls.mock = GeminiMock([("ok", "Simple version: the heart is enlarged.")])
        urllib.request.urlopen = cls.mock
        os.environ["GEMINI_API_KEY"] = "dummy-key-for-local-test"
        import extract
        import simplify

        cls.servers = []
        for handler_cls, port in ((extract.handler, 18721),
                                  (simplify.handler, 18722)):
            srv = ThreadingHTTPServer(("127.0.0.1", port), handler_cls)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            cls.servers.append(srv)

    @classmethod
    def tearDownClass(cls):
        for srv in cls.servers:
            srv.shutdown()
            srv.server_close()
        urllib.request.urlopen = cls._orig_urlopen
        os.environ.pop("GEMINI_API_KEY", None)

    def _post(self, port, path, body, ctype="application/json"):
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}",
            data=body, method="POST",
            headers={"Content-Type": ctype},
        )
        try:
            with REAL_URLOPEN(req, timeout=60) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_extract_text_json(self):
        status, data = self._post(
            18721, "/", json.dumps({"text": SAMPLE_TEXT}).encode())
        self.assertEqual(status, 200)
        self.assertEqual(data["source"], "text")
        self.assertEqual(data["chars"], len(SAMPLE_TEXT))

    def test_extract_pdf_multipart(self):
        pdf = make_pdf_bytes(
            "Cardiomegaly noted on chest x-ray report today. "
            "Pulmonary edema is present in both lung fields. "
            "The patient should follow up with cardiology soon. "
            "Echocardiogram shows reduced ejection fraction."
        )
        boundary = "----testboundary"
        body = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
            f"filename=\"report.pdf\"\r\nContent-Type: application/pdf\r\n\r\n"
        ).encode() + pdf + f"\r\n--{boundary}--\r\n".encode()
        status, data = self._post(
            18721, "/", body, f"multipart/form-data; boundary={boundary}")
        self.assertEqual(status, 200)
        self.assertIn("Cardiomegaly", data["text"])
        self.assertEqual(data["source"], "pdf")

    def test_extract_image_multipart_uses_gemini_ocr(self):
        png = make_png_bytes()
        boundary = "----testboundary"
        body = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
            f"filename=\"report.png\"\r\nContent-Type: image/png\r\n\r\n"
        ).encode() + png + f"\r\n--{boundary}--\r\n".encode()
        status, data = self._post(
            18721, "/", body, f"multipart/form-data; boundary={boundary}")
        self.assertEqual(status, 200)
        self.assertEqual(data["source"], "image")
        self.assertTrue(data["ocr_used"])
        self.assertIn("heart is enlarged", data["text"])

    def test_extract_empty_rejected(self):
        status, data = self._post(18721, "/", json.dumps({}).encode())
        self.assertEqual(status, 400)
        self.assertIn("error", data)

    def test_extract_invalid_pdf_rejected(self):
        status, data = self._post(
            18721, "/",
            json.dumps({"file_base64": base64.b64encode(b"x" * 10).decode(),
                        "filename": "bad.pdf",
                        "mime_type": "application/pdf"}).encode())
        # 10 bytes of junk is not a real PDF.
        self.assertEqual(status, 400)  # not a real PDF

    def test_simplify_text(self):
        status, data = self._post(
            18722, "/", json.dumps({"text": SAMPLE_TEXT}).encode())
        self.assertEqual(status, 200)
        self.assertIn("heart is enlarged", data["simplified"])

    def test_simplify_empty_rejected(self):
        status, data = self._post(18722, "/", json.dumps({"text": "  "}).encode())
        self.assertEqual(status, 400)
        self.assertIn("error", data)

    def test_simplify_harmful_refused_with_original_wording(self):
        status, data = self._post(
            18722, "/",
            json.dumps({"text": "patient in critical condition"}).encode())
        self.assertEqual(status, 400)
        self.assertEqual(data["error"], REFUSAL_MESSAGE)
        self.assertTrue(data.get("refused"))

    def test_simplify_without_key_returns_clean_500(self):
        os.environ.pop("GEMINI_API_KEY", None)
        try:
            status, data = self._post(
                18722, "/", json.dumps({"text": SAMPLE_TEXT}).encode())
            self.assertEqual(status, 500)
            self.assertEqual(data["error"], "The AI service is not configured.")
        finally:
            os.environ["GEMINI_API_KEY"] = "dummy-key-for-local-test"

    def test_get_endpoints(self):
        for port in (18721, 18722):
            req = urllib.request.Request(f"http://127.0.0.1:{port}/")
            with REAL_URLOPEN(req, timeout=10) as r:
                self.assertEqual(r.status, 200)
                self.assertTrue(json.loads(r.read())["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

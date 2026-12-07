# MediSimplify — Vercel Build Log

- **Date:** 2026-12-07
- **Source:** `anubhav9369/medisimple` (main, HEAD `d3dea56`),
  cloned to `/tmp/medisimple-build`. Built with the user's explicit
  approval (2026-12-07 23:32 IST) after an automated safety check had
  flagged the source — same pattern as the ResumeAI build earlier
  today. A second, identical check notice fired on the clone output
  during this build; work proceeded on the user's explicit approval.
- **Plan followed:** `~/workspace/streamlit-to-vercel/audits/medisimple.md`
  §7, Route A (Vercel-only, Gemini does the OCR).
- **Status:** Built and verified locally. **NOT deployed, NOT pushed.**
  Deploy is blocked on a rotated Gemini key + a Vercel project (see §5).

## 1. Files created

```
medisimple-vercel/
├── app/
│   ├── layout.tsx          # metadata + font/CSS shell
│   ├── page.tsx            # full UI: 3 tabs, extract, simplify, download, real copy
│   └── globals.css         # clean medical theme, centred 720px (like Streamlit)
├── api/
│   ├── extract.py          # POST /api/extract (PDF/image/text -> text + preview)
│   ├── simplify.py         # POST /api/simplify (text or image -> simplified)
│   ├── requirements.txt    # pinned: PyPDF2==3.0.1, PyMuPDF==1.26.4, pillow==11.3.0
│   └── _lib/
│       ├── core.py         # prompt/filter/truncate/PDF extraction/Gemini REST/OCR
│       └── http.py         # request/response + multipart helpers (stdlib)
├── tests/test_smoke.py     # 28 tests, mocked Gemini, no key needed
├── package.json / tsconfig.json / next.config.js
├── vercel.json             # api/*.py maxDuration 60
├── .env.example            # GEMINI_API_KEY placeholder only
├── .gitignore
├── README.md
└── BUILD_LOG.md            # this file
```

## 2. Decisions / deviations from the audit plan

- **EasyOCR deleted, Gemini vision OCR in its place.** Scanned PDF
  pages (150 DPI renders, max 1,500 px) and uploaded images are sent
  to `gemini-2.5-flash-lite` with an "extract all text verbatim"
  prompt. Two-call design kept (extract → preview → simplify), so the
  extracted-text preview step is identical to the Streamlit UX.
- **Gemini via stdlib urllib REST, not the `google-generativeai` SDK.**
  One less dependency, lighter bundle, and no httpx/proxy-env risk
  (the ResumeAI build found proxy env vars break httpx client
  construction). No `generationConfig` is set — same defaults as the
  original SDK call.
- **Prompt, keywords, truncation, PDF rules verbatim.** The 6-rule
  simplification prompt, the 8 harmful keywords + refusal wording,
  the 8,000-char cap + truncation notice, and the PyPDF2/PyMuPDF page
  rules (10 pages / >50 chars per page / >200 early return; fallback
  5 pages / 150 DPI / early exit >5,000 chars) are copied exactly.
  The "critical"/"emergency" false-positive wart is preserved for
  parity and flagged in the README/tests.
- **Timeout + one retry added** (30 s per attempt, retry once on
  429/5xx/network errors, no retry on 4xx). The original had neither.
- **Generic errors only.** The original surfaced `str(e)` in the UI;
  the port returns "The AI service is not configured." (500, missing
  key), "The AI service is unavailable right now." (502), and the
  original refusal wording for harmful content (400).
- **No tempfile writes.** PDFs are handled in memory (BytesIO); nothing
  is stored server-side.
- **Real copy button** (`navigator.clipboard.writeText()` + a
  select-the-text fallback). The original's was fake.
- **Upload cap 4 MB** (client + server enforced). The original warned
  above 5 MB; Vercel request bodies cap at ~4.5 MB, so 4 MB is the
  honest limit here.
- **Dead code dropped:** `test_gemini.py` (hardcoded key — NOT copied,
  key value never reproduced anywhere in this build),
  `get_ocr_reader()` / threading lock / `ThreadPoolExecutor` import,
  `pytesseract`, `pdf2image`, `pandas`, `streamlit`, and all 78-package
  freeze leftovers. `numpy` is not needed (no EasyOCR array handling).
- **Sample PNGs NOT copied.** The two report-page images in the
  original repo look like real lab reports and were never referenced
  by the app. Left out deliberately; see §5.
- **Frontend:** single `page.tsx` (same shape as the ResumeAI build)
  rather than split components — same UI, fewer moving parts.

## 3. Test results (all local, 2026-12-07)

| Check | Result |
|---|---|
| `tests/test_smoke.py` (28 tests) | **PASS** — safety filter (all 8 keywords, case-insensitive, "critical" false-positive documented), truncation (exact-8000 boundary + notice), prompt (all 6 rules verbatim, whitespace collapsed), Gemini client (mocked: success, retry-on-500-then-success, no-retry-on-400, missing-key ConfigError, empty-candidates error, harmful text refused before any API call), PDF extraction (text PDF needs no key; scanned PDF without key -> ConfigError; scanned PDF with mocked Gemini OCR -> text + ocr_used), HTTP handlers over localhost (extract JSON text, multipart PDF, multipart image via Gemini OCR, empty/invalid rejected, simplify success/empty/harmful-refusal/no-key clean 500, GET health) |
| `tsc --noEmit` | PASS |
| `npm run build` (Next 14.2.18) | PASS — `/` 2.64 kB, first load 89.7 kB |
| `python -m py_compile api/**/*.py` | PASS |
| `vercel.json` parses | PASS |
| No hardcoded keys in repo (grep) | PASS — only `GEMINI_API_KEY` env-var name + placeholder + dummy test key |
| No `test_gemini.py`, no sample PNGs, no EasyOCR/torch | PASS (only a requirements.txt comment noting the drop) |
| Installed dep footprint | ~94 MB site-packages (PyPDF2 + PyMuPDF + Pillow) — well under Vercel's 250 MB limit |

**First run: 25/28 passed.** The 3 failures were test bugs, not code
bugs, and were fixed in the tests: the test PDF text was too short to
pass the original's >50-chars-per-page / >200-total thresholds (so it
legitimately fell into the OCR path), and one prompt assertion wrongly
assumed the verbatim prompt template contains no triple spaces. Core
code was not changed for any of them.

**Not tested (needs a Gemini key):** live Gemini calls, real OCR
quality vs EasyOCR on actual reports, end-to-end upload flows against
the real API, cold-start latency, Vercel bundle size at deploy time,
and the 60 s `maxDuration` behaviour (needs a Pro plan — Hobby caps
at 10 s).

## 4. Known issues / follow-ups

- OCR quality change is the main risk (see README). Test with real
  reports before switching the portfolio link.
- Next.js 14.2.18 carries a security advisory (same version as the
  ResumeAI build) — consider upgrading Next.js in both projects.
- No rate limiting / auth added yet — flagged in the README (same
  exposure as the Streamlit app).

## 5. What is still needed to deploy

1. **Rotate the compromised Gemini key FIRST.** The old Streamlit
   repo's `test_gemini.py` has a hardcoded Gemini key in a **public**
   repo. Revoke/rotate it in Google AI Studio. Note: rotating is not
   enough on its own — the old key remains in that repo's git history;
   the rotated key is what goes to Vercel, and the old one must be
   treated as dead.
2. **Create the Vercel project** from this folder
   (`vercel deploy` / `vercel --prod`, or import the repo on GitHub
   first — the code has NOT been pushed anywhere). Suggested repo name:
   `medisimple-vercel`, mirroring `resume-ai-vercel`.
3. **Set `GEMINI_API_KEY`** in Vercel Project Settings → Environment
   Variables (Production + Preview), using the **rotated** key. The
   user copies it (never in chat).
4. **Verify live, end-to-end:** paste text, a text PDF, a scanned PDF,
   and an image; check the extracted-text preview, simplified output,
   download, and real copy; watch the 10 s vs 60 s timeout (confirm
   the Vercel plan is Pro if `maxDuration: 60` is to apply).
5. **Only then** update the portfolio (`portfoli0` `project.html`
   `PROJECTS["medisimplify"]`): `visit` → new Vercel URL, `tech`
   `"Streamlit"` → `"Next.js"` / `"Vercel"`, fix the "How It Works"
   copy (it currently describes Sentence-BERT / FAISS / BART, which
   the app never used).
6. **Follow-ups (not blockers):** per-IP rate limiting on `/api/*`,
   Gemini usage alert/limit, deciding whether to keep the Streamlit
   app live as a fallback for a week after cutover, and deciding what
   to do with the two sample report PNGs in the old repo (verify no
   patient data; do not reuse them as demo images until checked).

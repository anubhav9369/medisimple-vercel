# MediSimplify — on Vercel

Medical report simplifier: paste text, upload a PDF, or upload an image
of a report, and get a plain-English explanation powered by
**Gemini 2.5 Flash-Lite**. Next.js frontend + Vercel Python serverless
functions. Ported from the Streamlit app (`anubhav9369/medisimple`).

## What changed vs. the Streamlit app (Route A)

- **EasyOCR + PyTorch are gone.** OCR is now done by Gemini itself
  (multimodal vision): scanned PDF pages and report images are sent to
  Gemini with an "extract all text verbatim" prompt. Same user-visible
  behaviour, no local ML — the EasyOCR stack was ~1–2 GB installed,
  over Vercel's 250 MB function limit.
- **No Gemini SDK.** The API is called via stdlib `urllib` REST calls —
  lighter, and immune to proxy-env issues. The serverless bundle is
  just PyPDF2 + PyMuPDF + Pillow (~94 MB installed locally, well under
  the 250 MB limit).
- **Timeout + one retry** on Gemini calls (the original had neither).
- **Real Copy button.** The original's "Copy to Clipboard" button was
  fake (it only printed an instruction). This one uses
  `navigator.clipboard.writeText()`, with a select-the-text fallback.
- **Generic errors.** The original surfaced raw exception text in the
  UI; this version returns clean messages only.
- **No storage.** Uploads exist only for the duration of the request;
  nothing is written to disk or kept server-side.

## What is preserved exactly

- The 6-rule simplification prompt, word for word.
- The 8-keyword safety filter and its refusal wording (note: "critical"
  and "emergency" still false-positive on ordinary reports — a known
  wart from the original, preserved for parity).
- The PDF extraction rules: PyPDF2 first 10 pages, a page counts only
  if it yields > 50 chars, early return if total > 200 chars; PyMuPDF
  fallback first 5 pages, 150 DPI renders, downscale to max 1,500 px,
  early exit once text > 5,000 chars.
- The 8,000-character cap + "[Text truncated for processing efficiency]".
- The disclaimer, tips, labels, and footer wording.
- The two-call UX: extract first (with a text preview), then Simplify.

## Behaviour changes to expect

- OCR quality may differ from EasyOCR (usually better on printed text,
  sometimes worse on noisy/handwritten scans). Test with real reports
  before switching the portfolio link.
- Uploads are capped at **4 MB** (Vercel request bodies cap at ~4.5 MB;
  the original warned above 5 MB).
- `maxDuration: 60` in `vercel.json` needs a Pro plan — Hobby caps
  functions at 10 s, and a Gemini call + PDF render can exceed that.

## Project layout

```
medisimple-vercel/
├── app/
│   ├── layout.tsx          # metadata + CSS shell
│   ├── page.tsx            # full UI: 3 tabs, extract, simplify, download/copy
│   └── globals.css         # clean medical theme (centred, like Streamlit)
├── api/
│   ├── extract.py          # POST /api/extract (PDF/image/text -> text)
│   ├── simplify.py         # POST /api/simplify (text or image -> simplified)
│   ├── requirements.txt    # pinned: PyPDF2, PyMuPDF, pillow
│   └── _lib/
│       ├── core.py         # prompt/filter/truncate/PDF+OCR/Gemini logic
│       └── http.py         # request/response + multipart helpers
├── tests/test_smoke.py     # 28 tests, mocked Gemini, no key needed
├── package.json / tsconfig.json / next.config.js
├── vercel.json             # api/*.py maxDuration 60
├── .env.example            # GEMINI_API_KEY placeholder only
├── README.md
└── BUILD_LOG.md            # this build's log
```

## Run locally

```bash
npm install
npm run dev        # frontend on http://localhost:3000
```

Python tests (needs a venv with the API deps):

```bash
python3 -m venv .venv
.venv/bin/pip install -r api/requirements.txt
.venv/bin/python tests/test_smoke.py   # 28 tests, no key needed
```

## Deploy

1. **Rotate the compromised Gemini key first.** The old Streamlit
   repo's `test_gemini.py` contains a hardcoded key in a public repo.
   Revoke/rotate it in Google AI Studio. The old key stays in that
   repo's git history even after rotation — do not reuse it.
2. Create the Vercel project from this folder (or import the repo on
   GitHub first — the code has NOT been pushed anywhere).
3. Set `GEMINI_API_KEY` in Vercel Project Settings → Environment
   Variables (Production + Preview). Use the **rotated** key. Never
   commit a key; never paste one in chat.
4. Verify live, end-to-end: paste text, a text PDF, a scanned PDF, and
   an image; check the extracted-text preview, the simplified output,
   download, and real copy. Watch the 10 s vs 60 s timeout — confirm
   the Vercel plan is Pro if `maxDuration: 60` is to apply.
5. Only then update the portfolio (`portfoli0` `project.html`
   `PROJECTS["medisimplify"]`): `visit` → new Vercel URL, `tech`
   `"Streamlit"` → `"Next.js"` / `"Vercel"`, and fix the "How It
   Works" copy — the portfolio currently describes Sentence-BERT /
   FAISS / BART, none of which the app ever used.

## Known follow-ups (not blockers)

- Per-IP rate limiting on `/api/*` (same open exposure as the
  Streamlit app today), plus a Gemini usage alert/limit.
- The two sample report PNGs from the original repo were deliberately
  **not** copied: they look like pages of real lab reports and were
  never referenced by the app. Verify they contain no patient data
  before using them as demo images anywhere.
- Next.js 14.2.18 (same as the ResumeAI build) carries a security
  advisory — consider upgrading Next.js in both Vercel projects.
- Whether to keep the Streamlit app live as a fallback for a week
  after cutover.

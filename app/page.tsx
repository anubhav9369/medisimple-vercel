"use client";

import { useRef, useState } from "react";

const MAX_CHARS = 8000;
const MAX_FILE_BYTES = 4 * 1024 * 1024; // 4 MB — Vercel request bodies cap at ~4.5 MB
const PLACEHOLDER =
  "e.g., 'The patient shows signs of cardiomegaly with pulmonary edema...'";

type Tab = "text" | "pdf" | "image";

export default function Home() {
  const [tab, setTab] = useState<Tab>("text");
  const [text, setText] = useState("");
  const [fileInfo, setFileInfo] = useState("");
  const [fileWarn, setFileWarn] = useState("");
  const [imagePreview, setImagePreview] = useState<string | null>(null);
  const [extractedNote, setExtractedNote] = useState("");
  const [extractedWarning, setExtractedWarning] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [extracting, setExtracting] = useState(false);
  const [progress, setProgress] = useState(0);
  const [statusText, setStatusText] = useState("");
  const [result, setResult] = useState("");
  const [copied, setCopied] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  async function extractFile(file: File) {
    setError("");
    setExtractedNote("");
    setExtractedWarning("");
    setResult("");
    if (file.size > MAX_FILE_BYTES) {
      setFileWarn(
        `File is too large (${(file.size / 1024 / 1024).toFixed(1)} MB). Files up to 4 MB can be processed here.`
      );
      setText("");
      return;
    }
    setFileWarn("");
    setFileInfo(`File size: ${(file.size / 1024).toFixed(1)} KB`);
    if (file.size > 5 * 1024 * 1024) {
      setFileWarn(
        "Large files may take longer to process. Consider using smaller files or specific pages."
      );
    }
    setExtracting(true);
    setStatusText("Extracting text...");
    try {
      const form = new FormData();
      form.append("file", file);
      const res = await fetch("/api/extract", { method: "POST", body: form });
      const data = await res.json();
      if (!res.ok) {
        setError(data.error || "Could not read that file.");
        setText("");
        return;
      }
      if (data.warning) setExtractedWarning(data.warning);
      setText(data.text || "");
      if (data.text) {
        setExtractedNote(
          `✓ Text extracted successfully! (${data.chars} characters)` +
            (data.ocr_used ? " — read from the image with AI." : "")
        );
      }
    } catch {
      setError("Could not read that file. Please try again.");
      setText("");
    } finally {
      setExtracting(false);
      setStatusText("");
    }
  }

  function onPdfChange(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (file) extractFile(file);
  }

  function onImageChange(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setImagePreview(URL.createObjectURL(file));
    extractFile(file);
  }

  async function onSimplify() {
    setError("");
    setResult("");
    setCopied(false);
    if (!text.trim()) {
      setError("Please enter or upload medical text to simplify");
      return;
    }
    setBusy(true);
    setProgress(10);
    setStatusText("Processing with AI...");
    try {
      setProgress(30);
      const res = await fetch("/api/simplify", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });
      setProgress(80);
      const data = await res.json();
      if (!res.ok) {
        setError(data.error || "An error occurred. Please try again.");
        return;
      }
      setProgress(100);
      setResult(data.simplified || "");
    } catch {
      setError("An error occurred. Please try again.");
    } finally {
      setBusy(false);
      setProgress(0);
      setStatusText("");
    }
  }

  function downloadResult() {
    const blob = new Blob([result], { type: "text/plain" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "simplified_medical_text.txt";
    a.click();
    URL.revokeObjectURL(url);
  }

  async function copyResult() {
    try {
      await navigator.clipboard.writeText(result);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // Fallback: select the result text for manual copying.
      const el = document.getElementById("result-text");
      if (el) {
        const range = document.createRange();
        range.selectNodeContents(el);
        const sel = window.getSelection();
        sel?.removeAllRanges();
        sel?.addRange(range);
      }
    }
  }

  const previewText =
    text.length > 1000 ? text.slice(0, 1000) + "..." : text;

  return (
    <main className="container">
      <h1>🏥 MediSimplify</h1>
      <p className="tagline">Translate complex medical text into plain English</p>

      <div className="disclaimer">
        <strong>DISCLAIMER</strong>: This tool provides simplified explanations
        for informational purposes only. It is NOT a substitute for
        professional advice, diagnosis, or treatment. Always consult a
        healthcare provider for medical concerns.
      </div>

      <details className="tips">
        <summary>💡 Tips for faster processing</summary>
        <ul>
          <li>For PDFs: First 10 pages are processed for speed</li>
          <li>For images: Keep resolution reasonable (not ultra-high DPI)</li>
          <li>Text is automatically truncated at 8000 characters</li>
          <li>OCR works best with clear, high-contrast text</li>
        </ul>
      </details>

      <div className="tabs" role="tablist">
        <button
          className={tab === "text" ? "tab active" : "tab"}
          onClick={() => setTab("text")}
        >
          📝 Paste Text
        </button>
        <button
          className={tab === "pdf" ? "tab active" : "tab"}
          onClick={() => setTab("pdf")}
        >
          📄 Upload PDF
        </button>
        <button
          className={tab === "image" ? "tab active" : "tab"}
          onClick={() => setTab("image")}
        >
          🖼️ Upload Image
        </button>
      </div>

      {tab === "text" && (
        <div>
          <label className="field-label" htmlFor="paste">
            Paste medical text here:
          </label>
          <textarea
            id="paste"
            value={text}
            maxLength={MAX_CHARS}
            placeholder={PLACEHOLDER}
            onChange={(e) => setText(e.target.value)}
          />
          <div className="char-count">
            {text.length.toLocaleString()} / {MAX_CHARS.toLocaleString()} characters
          </div>
        </div>
      )}

      {tab === "pdf" && (
        <div className="file-row">
          <label className="field-label" htmlFor="pdf-upload">
            Upload a PDF medical report
          </label>
          <input
            id="pdf-upload"
            ref={fileInputRef}
            type="file"
            accept=".pdf"
            onChange={onPdfChange}
          />
          {fileInfo && <div className="file-info">{fileInfo}</div>}
          {fileWarn && <div className="file-info warn">{fileWarn}</div>}
          {extracting && <div className="notice">Extracting text from PDF...</div>}
          {extractedNote && <div className="notice success">{extractedNote}</div>}
          {extractedWarning && <div className="notice warn">{extractedWarning}</div>}
          {text && (
            <details className="preview">
              <summary>Preview extracted text</summary>
              <pre>{previewText}</pre>
            </details>
          )}
        </div>
      )}

      {tab === "image" && (
        <div className="file-row">
          <label className="field-label" htmlFor="image-upload">
            Upload an image of medical report
          </label>
          <input
            id="image-upload"
            type="file"
            accept=".jpg,.jpeg,.png"
            onChange={onImageChange}
          />
          {imagePreview && (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={imagePreview}
              alt="Uploaded image"
              className="img-preview"
              width={300}
            />
          )}
          {fileInfo && <div className="file-info">{fileInfo}</div>}
          {fileWarn && <div className="file-info warn">{fileWarn}</div>}
          {extracting && <div className="notice">Extracting text from image...</div>}
          {extractedNote && <div className="notice success">{extractedNote}</div>}
          {extractedWarning && <div className="notice warn">{extractedWarning}</div>}
          {text && (
            <details className="preview">
              <summary>Preview extracted text</summary>
              <pre>{text}</pre>
            </details>
          )}
        </div>
      )}

      {error && <div className="notice error">{error}</div>}

      <button
        className="btn-primary"
        onClick={onSimplify}
        disabled={busy || extracting}
      >
        {busy ? (
          <>
            <span className="spinner" /> Simplifying...
          </>
        ) : (
          "🚀 Simplify"
        )}
      </button>
      {busy && (
        <>
          <div className="progress">
            <div style={{ width: `${progress}%` }} />
          </div>
          <div className="status-text">{statusText}</div>
        </>
      )}

      {result && (
        <section className="result">
          <h2>📋 Simplified Explanation</h2>
          <div className="result-text" id="result-text">
            {result}
          </div>
          <div className="result-actions">
            <button className="btn-secondary" onClick={downloadResult}>
              📥 Download as Text
            </button>
            <button className="btn-secondary" onClick={copyResult}>
              {copied ? "✓ Copied!" : "📋 Copy to Clipboard"}
            </button>
          </div>
        </section>
      )}

      <hr />
      <footer>
        ⚡ Optimized for speed • This tool uses AI to simplify medical
        terminology • Always verify with healthcare professionals
      </footer>
    </main>
  );
}

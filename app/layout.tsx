import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "MediSimplify — Medical Report Simplifier",
  description:
    "Translate complex medical text into plain English. Sentence-level simplification of reports, powered by Gemini.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}

import type { Metadata } from "next";
import type { ReactNode } from "react";
import Link from "next/link";

import "./globals.css";

export const metadata: Metadata = {
  title: "pica: plan in code",
  description: "A controlled comparison of code-owned planning and a model-owned loop on small local models.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <a className="skip" href="#main">Skip to content</a>
        <nav className="topnav" aria-label="Primary">
          <span className="brand">pica</span>
          <Link href="/">Score</Link>
          <Link href="/results">Results</Link>
        </nav>
        <main id="main">{children}</main>
      </body>
    </html>
  );
}

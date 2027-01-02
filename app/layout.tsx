import type { Metadata } from "next";
import localFont from "next/font/local";
import "./globals.css";

// Sora is stored in the project (SIL Open Font License, see app/fonts/Sora-OFL.txt)
// so builds do not depend on downloading from Google Fonts.
const sora = localFont({
  src: "./fonts/sora-latin-wght-normal.woff2",
  weight: "100 800",
  style: "normal",
  variable: "--font-sora",
  display: "swap",
});
export const metadata: Metadata = {
  title: "Articog Creative Intelligence",
  description: "Purpose-aware video evaluation and creative quality assurance.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  const demoMode = process.env.DEMO_MODE === "true";
  return (
    <html lang="en" className={sora.variable} data-demo-mode={demoMode ? "true" : "false"}>
      <body>{children}</body>
    </html>
  );
}

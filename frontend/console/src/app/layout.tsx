import type { Metadata } from "next";
import "./globals.css";
import { ConfidentialBanner } from "@/components/ConfidentialBanner";
import { Providers } from "@/components/Providers";

export const metadata: Metadata = {
  title: { default: "Interview Console", template: "%s · Interview Console" },
  description: "Recruiter and reviewer console for Interview Agent",
  robots: { index: false, follow: false },
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body className="min-h-screen font-sans antialiased">
        <Providers>
          <ConfidentialBanner />
          {children}
        </Providers>
      </body>
    </html>
  );
}

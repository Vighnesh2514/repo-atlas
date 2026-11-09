import type { Metadata } from "next";
import type { ReactNode } from "react";

import { AppShell } from "@/components/layout/app-shell";
import "@/styles/globals.css";

export const metadata: Metadata = {
  title: {
    default: "RepoAtlas",
    template: "%s · RepoAtlas",
  },
  description:
    "Local-first visual codebase intelligence: explore structure, dependencies and impact without uploading source code.",
};

export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <html lang="en">
      <body>
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}

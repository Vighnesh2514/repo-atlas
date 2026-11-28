import path from "node:path";

import type { NextConfig } from "next";

/**
 * Single source of truth for the backend origin.
 *
 * The browser only ever calls same-origin `/api/*`; Next rewrites those
 * requests to the FastAPI process. Set BACKEND_API_URL to move the backend.
 */
const backendApiUrl = (process.env.BACKEND_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");

/**
 * Optional build-output directory. Normal development and production keep the
 * default `.next`; the browser E2E orchestrator sets `.next-e2e` so its
 * production build never touches a developer's `.next` directory.
 */
const distDir = process.env.NEXT_DIST_DIR?.trim() || ".next";
if (path.isAbsolute(distDir) || distDir.split(/[\\/]/).includes("..")) {
  throw new Error("NEXT_DIST_DIR must be a relative directory inside apps/web.");
}

const nextConfig: NextConfig = {
  distDir,
  // Prevent `next dev` from writing an auto-generated AGENTS.md into the repo.
  agentRules: false,
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: `${backendApiUrl}/api/:path*`,
      },
    ];
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;

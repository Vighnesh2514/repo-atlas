import type { NextConfig } from "next";

/**
 * Single source of truth for the backend origin.
 *
 * The browser only ever calls same-origin `/api/*`; Next rewrites those
 * requests to the FastAPI process. Set BACKEND_API_URL to move the backend.
 */
const backendApiUrl = (process.env.BACKEND_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");

const nextConfig: NextConfig = {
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

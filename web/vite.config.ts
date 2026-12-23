/// <reference types="vitest/config" />
import path from "node:path";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig, type Plugin } from "vite";

// The public dev site. `npm run dev` proxies /api and /config.json to it, so Ask works locally.
// Signed-in flows cannot finish locally: Cognito returns only to the CloudFront address.
const DEV_SITE = "https://d1u48d0s5pms0q.cloudfront.net";

// The policy the site will get (ADR-0031). `vite preview` sends it so the browser tests see
// every violation the real site would see. Report-only would hide breakage; this enforces.
export const CSP = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self'",
  "img-src 'self' data:",
  "font-src 'self'",
  "connect-src 'self'",
  "frame-src 'self'",
  "object-src 'none'",
  "base-uri 'self'",
  "frame-ancestors 'none'",
  "form-action 'self'",
].join("; ");

// The report viewer's own policy (public/report-frame.html): a report page is one document with
// an inline <style> and an inline <script>, so they are allowed here and only here. The CSP
// `sandbox` directive keeps the viewer an opaque origin even when opened on its own.
export const VIEWER_PATH = "/report-frame.html";
export const VIEWER_CSP = "sandbox allow-scripts; default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:";

/** `vite preview` sends the viewer policy on the viewer path and the app policy everywhere
 *  else, the same split the CloudFront behaviours make, so the browser tests exercise it. */
export function cspSplit(): Plugin {
  return {
    name: "csp-split",
    configurePreviewServer(server) {
      server.middlewares.use((req, res, next) => {
        const path = (req.url ?? "/").split("?")[0];
        res.setHeader("Content-Security-Policy", path === VIEWER_PATH ? VIEWER_CSP : CSP);
        next();
      });
    },
  };
}

export default defineConfig({
  plugins: [react(), tailwindcss(), cspSplit()],
  resolve: { alias: { "@": path.resolve(import.meta.dirname, "src") } },
  server: {
    proxy: {
      "/api": { target: DEV_SITE, changeOrigin: true, secure: true },
      "/config.json": { target: DEV_SITE, changeOrigin: true, secure: true },
    },
  },
  preview: {
    proxy: {}, // the browser tests mock /api; preview never reaches a real site
    // CSP headers: cspSplit() above (the app policy, and the viewer's on its one path)
  },
  build: {
    target: "es2022",
    sourcemap: false,
    // no inline modulepreload polyfill script, no inlined assets as data: URIs for scripts
    assetsInlineLimit: 0,
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}", "packages/*/src/**/*.test.{ts,tsx}", "scripts/**/*.test.{ts,mjs}"],
    css: false,
  },
});

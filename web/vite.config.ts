/// <reference types="vitest/config" />
import path from "node:path";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";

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

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": path.resolve(import.meta.dirname, "src") } },
  server: {
    proxy: {
      "/api": { target: DEV_SITE, changeOrigin: true, secure: true },
      "/config.json": { target: DEV_SITE, changeOrigin: true, secure: true },
    },
  },
  preview: {
    proxy: {}, // the browser tests mock /api; preview never reaches a real site
    headers: { "Content-Security-Policy": CSP },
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
    include: ["src/**/*.test.{ts,tsx}", "scripts/**/*.test.{ts,mjs}"],
    css: false,
  },
});

// The built index.html must carry no inline script and no inline event handler: the site's
// policy will be `script-src 'self'` (ADR-0031). Run after `vite build` (part of `npm run build`).
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

/** Problems in one HTML document: inline <script> bodies, script src off-site, on* handlers,
 *  javascript: URLs, inline <style> elements and style="" attributes. */
export function inlineProblems(source) {
  const html = source.replace(/<!--[\s\S]*?-->/g, ""); // comments never run
  const problems = [];
  for (const m of html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)) {
    const attrs = m[1] ?? "";
    const body = (m[2] ?? "").trim();
    if (body) problems.push(`inline script: ${body.slice(0, 60)}`);
    const src = /\bsrc\s*=\s*["']([^"']+)["']/i.exec(attrs)?.[1];
    if (!src && !body) problems.push("script without src");
    if (src && /^(https?:)?\/\//i.test(src)) problems.push(`off-site script: ${src}`);
  }
  for (const m of html.matchAll(/<[a-z][^>]*\s(on[a-z]+)\s*=/gi)) problems.push(`inline event handler: ${m[1]}`);
  if (/\b(href|src)\s*=\s*["']\s*javascript:/i.test(html)) problems.push("javascript: URL");
  if (/<style\b/i.test(html)) problems.push("inline <style> element");
  for (const m of html.matchAll(/<[a-z][^>]*\sstyle\s*=/gi)) problems.push(`style attribute: ${m[0].slice(0, 40)}`);
  for (const m of html.matchAll(/<link\b[^>]*href\s*=\s*["']((?:https?:)?\/\/[^"']+)["']/gi)) problems.push(`off-site link: ${m[1]}`);
  return problems;
}

// Every HTML file in dist/ is checked. ONE exemption: report-frame.html, the report viewer.
// It is served under its own CSP (sandbox allow-scripts; inline style and script allowed) because
// a report page is a self-contained document with an inline <style> and <script>, and the viewer
// needs one inline bootstrap to receive it. Only its inline script is exempt; everything else is
// still checked. index.html (the app) stays strict.
export const EXEMPT_INLINE_SCRIPT = new Set(["report-frame.html"]);

export function checkDist(dir) {
  const out = {};
  for (const name of readdirSync(dir).filter((f) => f.endsWith(".html"))) {
    let problems = inlineProblems(readFileSync(path.join(dir, name), "utf-8"));
    if (EXEMPT_INLINE_SCRIPT.has(name)) problems = problems.filter((p) => !p.startsWith("inline script"));
    out[name] = problems;
  }
  return out;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1])) {
  const web = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
  const results = checkDist(path.join(web, "dist"));
  const bad = Object.entries(results).filter(([, p]) => p.length);
  if (!results["index.html"] || bad.length) {
    for (const [name, p] of bad) console.error(`dist/${name} is not CSP-clean:\n  ${p.join("\n  ")}`);
    if (!results["index.html"]) console.error("dist/index.html is missing");
    process.exit(1);
  }
  console.log(`CSP-clean: ${Object.keys(results).join(", ")} (report-frame.html: its inline bootstrap is the one exempt script)`);
}

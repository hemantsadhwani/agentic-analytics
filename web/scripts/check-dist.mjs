// The built index.html must carry no inline script and no inline event handler: the site's
// policy will be `script-src 'self'` (ADR-0031). Run after `vite build` (part of `npm run build`).
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

/** Problems in one HTML document: inline <script> bodies, script src off-site, on* handlers,
 *  javascript: URLs, inline <style> elements and style="" attributes. */
export function inlineProblems(html) {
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

if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1])) {
  const web = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
  const file = path.join(web, "dist", "index.html");
  const problems = inlineProblems(readFileSync(file, "utf-8"));
  if (problems.length) {
    console.error(`dist/index.html is not CSP-clean:\n  ${problems.join("\n  ")}`);
    process.exit(1);
  }
  console.log("dist/index.html: no inline script, no inline handler, no inline style, nothing off-site");
}

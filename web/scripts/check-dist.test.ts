import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
// @ts-expect-error: a plain .mjs script without types
import { checkDist, inlineProblems } from "./check-dist.mjs";

describe("CSP-clean index.html", () => {
  it("finds inline scripts, handlers, styles and off-site scripts", () => {
    const bad = `<script>alert(1)</script><button onclick="x()">x</button><div style="color:red"></div><style>a{}</style><script src="https://cdn.example/x.js"></script>`;
    const p = inlineProblems(bad) as string[];
    expect(p.join("\n")).toMatch(/inline script/);
    expect(p.join("\n")).toMatch(/inline event handler: onclick/);
    expect(p.join("\n")).toMatch(/style attribute/);
    expect(p.join("\n")).toMatch(/inline <style> element/);
    expect(p.join("\n")).toMatch(/off-site script/);
  });

  it("passes a module script with src", () => {
    expect(inlineProblems(`<script type="module" crossorigin src="/assets/index-x.js"></script>`)).toEqual([]);
  });

  const dist = path.resolve(import.meta.dirname, "../dist/index.html");
  it.skipIf(!existsSync(dist))("the built dist/index.html has no inline script, handler or style", () => {
    expect(inlineProblems(readFileSync(dist, "utf-8"))).toEqual([]);
  });

  it.skipIf(!existsSync(dist))("every dist HTML file passes; only report-frame.html's inline script is exempt", () => {
    const r = checkDist(path.dirname(dist)) as Record<string, string[]>;
    expect(Object.keys(r).sort()).toEqual(["index.html", "privacy.html", "report-frame.html"]);
    for (const p of Object.values(r)) expect(p).toEqual([]);
    const raw = inlineProblems(readFileSync(path.join(path.dirname(dist), "report-frame.html"), "utf-8")) as string[];
    expect(raw).toHaveLength(1);
    expect(raw[0]).toMatch(/^inline script/);
  });
});

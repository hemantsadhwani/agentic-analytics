// The report page, framed BY URL (ADR-0031). /report-frame.html is a tiny viewer served with its
// own CSP (inline style and script allowed there, nowhere else). The frame is sandboxed with
// allow-scripts only: an opaque origin, so it cannot read this page, its storage or its tokens.
// Protocol: the viewer posts "ready"; this page answers with the report HTML, to that frame's
// window only, and only after "ready". Each "ready" (a reload) gets the HTML again.
import { useEffect, useRef } from "react";

export const FRAME_URL = "/report-frame.html";
export const READY = "aref.report-frame.ready";
export const REPORT = "aref.report-frame.html";

/** A short key for the HTML, so a changed report gets a fresh frame (writing a report replaces
 *  the viewer's own script, so one frame shows one report). Not shown anywhere. */
function key(html: string) {
  let h = 5381;
  for (let i = 0; i < html.length; i++) h = ((h << 5) + h + html.charCodeAt(i)) | 0;
  return `${html.length}-${h >>> 0}`;
}

export function ReportFrame({ html }: { html: string }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const latest = useRef(html);
  useEffect(() => {
    latest.current = html;
  }, [html]);

  useEffect(() => {
    const onMessage = (e: MessageEvent) => {
      const w = frame.current?.contentWindow;
      if (!w || e.source !== w) return; // only our own frame
      const d = e.data as { type?: unknown } | null;
      if (!d || typeof d !== "object" || d.type !== READY) return;
      // The frame's origin is opaque ("null"), so no target origin can name it; the target is
      // this frame's window object, checked above.
      w.postMessage({ type: REPORT, html: latest.current }, "*");
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);

  return (
    <iframe
      key={key(html)}
      ref={frame}
      title="Report page"
      src={FRAME_URL}
      sandbox="allow-scripts"
      referrerPolicy="no-referrer"
      className="h-[70vh] w-full rounded-lg border bg-white"
    />
  );
}

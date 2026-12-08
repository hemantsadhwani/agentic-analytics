// Replays a recorded AG-UI event list as a streamed fetch Response, for tests and for working
// on the page before the service route existed. Encoded as the service's encoder does:
// one `data: <json>` line per event, a blank line after each, keep-alive comments allowed.

export type RecordedEvent = Record<string, unknown> & { type: string };

export function sseText(events: RecordedEvent[], opts: { keepAlive?: boolean } = {}): string {
  return events
    .map((e, i) => (opts.keepAlive && i > 0 ? ": working\n\n" : "") + `data: ${JSON.stringify(e)}\n\n`)
    .join("");
}

/** A Response whose body streams `events` in chunks. `dropAfter` cuts the stream after that
 *  many events without a terminal event (a dropped connection). `chunk` splits the bytes at
 *  arbitrary points to prove the reader does not depend on chunk boundaries. */
export function replay(
  events: RecordedEvent[],
  opts: { dropAfter?: number; chunk?: number; error?: boolean; status?: number } = {},
): Response {
  const list = opts.dropAfter === undefined ? events : events.slice(0, opts.dropAfter);
  let text = sseText(list, { keepAlive: true });
  if (opts.dropAfter !== undefined) text += 'data: {"type":"STEP_STA'; // a half-written event
  const bytes = new TextEncoder().encode(text);
  const size = opts.chunk ?? 17;
  let at = 0;
  const body = new ReadableStream<Uint8Array>({
    pull(c) {
      if (at >= bytes.length) {
        if (opts.error) c.error(new TypeError("network error"));
        else c.close();
        return;
      }
      c.enqueue(bytes.slice(at, at + size));
      at += size;
    },
  });
  return new Response(body, {
    status: opts.status ?? 200,
    headers: { "content-type": "text/event-stream" },
  });
}

/** A fetch that answers each URL with the given responder. Unknown URLs get a 404. */
export function mockFetch(routes: Record<string, (init?: RequestInit) => Response | Promise<Response>>) {
  const calls: { url: string; body: unknown }[] = [];
  const fn = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const raw = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const url = new URL(raw, "http://localhost").pathname;
    let text = init?.body ? String(init.body) : "";
    if (!text && typeof input === "object" && "text" in input && input.method !== "GET") text = await input.clone().text();
    calls.push({ url, body: text ? JSON.parse(text) : undefined });
    const r = routes[url];
    return r ? r(init) : new Response(JSON.stringify({ error: "not_found" }), { status: 404 });
  }) as typeof fetch;
  return Object.assign(fn, { calls });
}

export function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

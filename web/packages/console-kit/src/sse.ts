// A Server-Sent Events reader for a fetch() body. EventSource cannot POST, so the page reads
// the stream itself. One message = the lines up to a blank line; "data:" lines are joined
// with "\n"; ":" lines are comments (the service's keep-alives) and are skipped.

export type SseMessage = { event?: string; data: string };

export async function* readSse(body: ReadableStream<Uint8Array>): AsyncGenerator<SseMessage> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let event: string | undefined;
  let data: string[] = [];

  const flush = (): SseMessage | null => {
    const msg = data.length ? { event, data: data.join("\n") } : null;
    event = undefined;
    data = [];
    return msg;
  };

  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let nl: number;
      while ((nl = buffer.search(/\r\n|\r|\n/)) >= 0) {
        const line = buffer.slice(0, nl);
        buffer = buffer.slice(nl + (buffer.startsWith("\r\n", nl) ? 2 : 1));
        if (line === "") {
          const msg = flush();
          if (msg) yield msg;
        } else if (line.startsWith(":")) {
          continue;
        } else {
          const colon = line.indexOf(":");
          const field = colon < 0 ? line : line.slice(0, colon);
          let val = colon < 0 ? "" : line.slice(colon + 1);
          if (val.startsWith(" ")) val = val.slice(1);
          if (field === "data") data.push(val);
          else if (field === "event") event = val;
        }
      }
    }
    buffer += decoder.decode();
    // A message without its closing blank line is incomplete: a dropped connection, not an event.
  } finally {
    reader.releaseLock();
  }
}

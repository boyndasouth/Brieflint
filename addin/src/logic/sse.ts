/**
 * Server-Sent Events parser (the WHATWG event-stream format), fed text chunks as they arrive.
 * Used instead of EventSource so the pane controls reconnects, timeouts and Last-Event-ID.
 * Comment lines (": ping", the server's heartbeat) are ignored; they only prove the line is alive.
 */

export interface SseMessage {
  event: string;
  data: string;
  /** The id of this message, or null if it had none. */
  id: string | null;
}

export class SseParser {
  private buffer = "";
  private eventName = "";
  private data: string[] = [];
  private id: string | null = null;
  /** The last id seen on any message: what to send as Last-Event-ID when reconnecting. */
  lastEventId: string | null = null;

  constructor(private readonly onMessage: (message: SseMessage) => void) {}

  feed(chunk: string): void {
    this.buffer += chunk;
    // A trailing "\r" may be half of "\r\n": keep it until the next chunk.
    const holdBack = this.buffer.endsWith("\r") ? 1 : 0;
    const usable = this.buffer.slice(0, this.buffer.length - holdBack);
    const lines = usable.split(/\r\n|\r|\n/);
    const rest = lines.pop() ?? "";
    this.buffer = rest + this.buffer.slice(this.buffer.length - holdBack);
    for (const line of lines) this.line(line);
  }

  private line(line: string): void {
    if (line === "") {
      this.dispatch();
      return;
    }
    if (line.startsWith(":")) return; // comment (heartbeat)
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") this.eventName = value;
    else if (field === "data") this.data.push(value);
    else if (field === "id" && !value.includes("\0")) {
      this.id = value;
      this.lastEventId = value;
    }
  }

  private dispatch(): void {
    if (this.data.length > 0) {
      this.onMessage({
        event: this.eventName || "message",
        data: this.data.join("\n"),
        id: this.id,
      });
    }
    this.eventName = "";
    this.data = [];
    this.id = null;
  }
}

import { describe, expect, it } from "vitest";
import { SseParser, type SseMessage } from "./sse";

function parse(chunks: string[]): { messages: SseMessage[]; parser: SseParser } {
  const messages: SseMessage[] = [];
  const parser = new SseParser((m) => messages.push(m));
  for (const c of chunks) parser.feed(c);
  return { messages, parser };
}

describe("SseParser", () => {
  it("reads events with ids, CRLF line ends (sse-starlette's default) and skips heartbeats", () => {
    const { messages, parser } = parse([
      'id: 1\r\nevent: progress\r\ndata: {"done":0}\r\n\r\n',
      ": ping - 2026-12-20 10:00:00\r\n\r\n",
      'id: 2\r\nevent: done\r\ndata: {"citations":1}\r\n\r\n',
    ]);
    expect(messages).toEqual([
      { event: "progress", data: '{"done":0}', id: "1" },
      { event: "done", data: '{"citations":1}', id: "2" },
    ]);
    expect(parser.lastEventId).toBe("2");
  });

  it("handles a message split anywhere, including between \\r and \\n", () => {
    const text = 'id: 7\r\nevent: citation\r\ndata: {"id":"c1"}\r\n\r\n';
    for (let cut = 1; cut < text.length; cut++) {
      const { messages } = parse([text.slice(0, cut), text.slice(cut)]);
      expect(messages).toEqual([{ event: "citation", data: '{"id":"c1"}', id: "7" }]);
    }
  });

  it("joins multi-line data and defaults the event name", () => {
    const { messages } = parse(["data: a\ndata: b\n\n"]);
    expect(messages).toEqual([{ event: "message", data: "a\nb", id: null }]);
  });

  it("dispatches nothing for a block with no data", () => {
    const { messages } = parse(["event: progress\n\n", ": ping\n\n"]);
    expect(messages).toEqual([]);
  });
});

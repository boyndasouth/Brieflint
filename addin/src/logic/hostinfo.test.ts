import { describe, expect, it } from "vitest";
import {
  canRunChecks,
  highestContiguous,
  hostLine,
  supportsComments,
  supportsFootnotes,
  type HostInfo,
} from "./hostinfo";

const desktop: HostInfo = {
  host: "Word",
  platform: "PC",
  version: "16.0.18129.20000",
  supported: {
    WordApi: ["1.1", "1.2", "1.3", "1.4", "1.5", "1.6", "1.7", "1.8", "1.9"],
    WordApiDesktop: ["1.1", "1.2", "1.3"],
    WordApiOnline: [],
  },
};

describe("hostinfo", () => {
  it("summarises supported sets on one line", () => {
    expect(hostLine(desktop)).toBe(
      "Word · PC 16.0.18129.20000 · WordApi 1.1–1.9 · WordApiDesktop 1.1–1.3 · no WordApiOnline"
    );
    expect(
      hostLine({
        host: "Word",
        platform: "OfficeOnline",
        version: "",
        supported: { WordApi: ["1.1"], WordApiOnline: ["1.1"] },
      })
    ).toBe("Word · OfficeOnline · WordApi 1.1 · no WordApiDesktop · WordApiOnline 1.1");
  });

  it("reports only the contiguous range from the first version", () => {
    expect(highestContiguous(["1.1", "1.2", "1.3"], ["1.1", "1.3"])).toBe("1.1");
    expect(highestContiguous(["1.1", "1.2"], ["1.2"])).toBeNull();
  });

  it("gates features on requirement sets", () => {
    expect(canRunChecks(desktop)).toBe(true);
    expect(supportsComments(desktop)).toBe(true);
    expect(supportsFootnotes(desktop)).toBe(true);
    const old: HostInfo = { ...desktop, supported: { WordApi: ["1.1", "1.2", "1.3"] } };
    expect(supportsComments(old)).toBe(false);
    expect(supportsFootnotes(old)).toBe(false);
    expect(canRunChecks({ ...desktop, supported: {} })).toBe(false);
  });
});

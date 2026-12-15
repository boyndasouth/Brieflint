/** Requirement sets probed at startup and logged (feature detection, SPEC §7.2–7.3). */
export const PROBED_SETS: ReadonlyArray<{ name: string; versions: string[] }> = [
  {
    name: "WordApi",
    versions: ["1.1", "1.2", "1.3", "1.4", "1.5", "1.6", "1.7", "1.8", "1.9", "1.10"],
  },
  { name: "WordApiDesktop", versions: ["1.1", "1.2", "1.3", "1.4"] },
  { name: "WordApiOnline", versions: ["1.1", "1.2"] },
];

export interface HostInfo {
  host: string;
  platform: string;
  version: string;
  /** set name -> versions supported */
  supported: Record<string, string[]>;
}

/** Highest version such that every probed version up to it is supported, or null. */
export function highestContiguous(
  versions: readonly string[],
  supported: readonly string[]
): string | null {
  let best: string | null = null;
  for (const v of versions) {
    if (!supported.includes(v)) break;
    best = v;
  }
  return best;
}

/** "Word · PC 16.0.18129 · WordApi 1.1–1.9 · WordApiDesktop 1.1–1.3 · no WordApiOnline" */
export function hostLine(info: HostInfo): string {
  const parts = [
    info.host || "Unknown host",
    [info.platform, info.version].filter(Boolean).join(" "),
  ];
  for (const { name, versions } of PROBED_SETS) {
    const top = highestContiguous(versions, info.supported[name] ?? []);
    parts.push(
      top ? `${name} ${versions[0]}${top === versions[0] ? "" : `–${top}`}` : `no ${name}`
    );
  }
  return parts.filter(Boolean).join(" · ");
}

/** What M2 needs: everything it uses is WordApi 1.1. Comments (1.4) and footnotes (1.5) are M6. */
export function canRunChecks(info: HostInfo): boolean {
  return (info.supported.WordApi ?? []).includes("1.1");
}

export function supportsComments(info: HostInfo): boolean {
  return (info.supported.WordApi ?? []).includes("1.4");
}

export function supportsFootnotes(info: HostInfo): boolean {
  return (info.supported.WordApi ?? []).includes("1.5");
}

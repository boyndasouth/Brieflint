/* global Office, console */
import { PROBED_SETS, hostLine, type HostInfo } from "../logic/hostinfo";

/**
 * Probe requirement sets with Office.context.requirements.isSetSupported and log them once
 * (host, platform, version, sets only; no document content).
 */
export function detectHost(): HostInfo {
  const diagnostics = Office.context?.diagnostics;
  const supported: Record<string, string[]> = {};
  for (const { name, versions } of PROBED_SETS) {
    supported[name] = versions.filter((v) => {
      try {
        return Office.context.requirements.isSetSupported(name, v);
      } catch {
        return false;
      }
    });
  }
  const info: HostInfo = {
    host: String(diagnostics?.host ?? ""),
    platform: String(diagnostics?.platform ?? ""),
    version: String(diagnostics?.version ?? ""),
    supported,
  };
  console.info(`Brieflint host: ${hostLine(info)}`);
  console.info("Brieflint requirement sets:", JSON.stringify(supported));
  return info;
}

/** Footnotes (Body/Paragraph.footnotes, NoteItem) need WordApi 1.5 (SPEC §7.3, D40). */
export function canReadFootnotes(): boolean {
  try {
    return Office.context.requirements.isSetSupported("WordApi", "1.5");
  } catch {
    return false;
  }
}

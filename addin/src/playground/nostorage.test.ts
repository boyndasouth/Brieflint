/* global process */
import { existsSync, readFileSync, statSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { expect, it } from "vitest";

// D42: the playground keeps no text anywhere. Walk every module it bundles (relative imports
// from its entry) and check none can put text in storage, cookies or the URL.
const FORBIDDEN = [
  /\blocalStorage\b/,
  /\bsessionStorage\b/,
  /\bindexedDB\b/,
  /\bdocument\.cookie\b/,
  /\bcaches\b/,
  /\bhistory\.(push|replace)State\b/,
  /\blocation\.(hash|search|href)\s*=/,
  /<form\b/, // a submitted form would put the text in the URL
];

function resolveImport(from: string, spec: string): string | null {
  const base = resolve(dirname(from), spec);
  const candidates = [base, `${base}.ts`, `${base}.tsx`, `${base}/index.ts`];
  return candidates.find((c) => existsSync(c) && statSync(c).isFile()) ?? null;
}

function bundledModules(entry: string): string[] {
  const seen = new Set<string>();
  const queue = [entry];
  while (queue.length > 0) {
    const file = queue.pop()!;
    if (seen.has(file)) continue;
    seen.add(file);
    const source = readFileSync(file, "utf8");
    for (const m of source.matchAll(/from\s+"(\.[^"]+)"/g)) {
      const target = resolveImport(file, m[1]);
      if (target) queue.push(target);
    }
  }
  return [...seen];
}

it("the playground bundles no code that stores text or puts it in the URL", () => {
  const entry = resolve(process.cwd(), "src/playground/index.tsx");
  const files = bundledModules(entry);
  // Sanity: the walk reaches the shared pane components and the API client.
  const names = files.map((f) => f.replace(/\\/g, "/"));
  expect(names.some((f) => f.endsWith("src/taskpane/components/ResultsList.tsx"))).toBe(true);
  expect(names.some((f) => f.endsWith("src/api/client.ts"))).toBe(true);
  expect(names.some((f) => f.endsWith("src/taskpane/components/App.tsx"))).toBe(false);
  const hits: string[] = [];
  for (const file of files) {
    const source = readFileSync(file, "utf8");
    for (const pattern of FORBIDDEN) {
      if (pattern.test(source)) hits.push(`${file}: ${pattern}`);
    }
  }
  expect(hits).toEqual([]);
});

import { mkdir, readFile, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { InteractionStore } from "../feedback/store.js";
import { runCases, writeCsv } from "../evaluation/runner.js";

const root = dirname(fileURLToPath(import.meta.url));
const promptDir = join(root, "../../prompts");
const resultsDir = join(root, "../evaluation/regression-results");
const guidance = new Map<string, { pattern: RegExp; rule: string }>([
  ["concise", { pattern: /concise|shorter|brief/i, rule: "Prefer concise replies that answer the specific question without repeating context." }],
  ["evidence", { pattern: /source|citation|cite|evidence/i, rule: "Keep source citations attached to every product-specific explanation." }],
  ["tone", { pattern: /tone|polite|rude|warm|respect/i, rule: "Use a calm, respectful tone and address the request directly." }],
  ["details", { pattern: /detail|step|explain/i, rule: "When the evidence supports it, give the requested steps in a clear order." }],
  ["commitments", { pattern: /commit|promise|date|price|refund|guarantee/i, rule: "Avoid unapproved promises about money, schedules, or completed account changes." }],
]);

export function recurringGuidance(reasons: Array<string | null>): string[] {
  const counts = new Map<string, number>();
  for (const reason of reasons) {
    if (!reason) continue;
    const value = reason.toLowerCase();
    for (const [key, item] of guidance) {
      if (item.pattern.test(value)) {
        counts.set(key, (counts.get(key) ?? 0) + 1);
      }
    }
  }
  return [...counts].filter(([, count]) => count >= 2).map(([key]) => guidance.get(key)!.rule);
}

export async function runWeeklyLearning(): Promise<{ activated: boolean; before: string; after: string }> {
  const model = process.env.MODEL_STRONG;
  if (!model) throw new Error("MODEL_STRONG must be configured for weekly regression");
  const store = new InteractionStore();
  try {
    const basePrompt = await readFile(join(promptDir, "draft-reply.v1.txt"), "utf8");
    const directives = recurringGuidance(store.editedOutcomes().map((entry) => entry.reason));
    const learned = directives.length > 0
      ? directives.map((rule) => `- ${rule}`).join("\n")
      : "No recurring correction pattern met the repeat threshold in the reviewed interactions.";
    const candidate = `${basePrompt.trim()}\n\nRecurring reviewed corrections (sanitized local patterns):\n${learned}\n`;
    const v2Path = join(promptDir, "draft.v2.txt");
    const previousV2 = await readFile(v2Path, "utf8").catch(() => null);
    const previousVersion = store.promptVersion();
    if (previousVersion === "v2") store.setPromptVersion("v1");
    let activated = false;
    try {
      await writeFile(v2Path, candidate, "utf8");
      const timestamp = new Date().toISOString().replace(/[:.]/g, "-");
      await mkdir(resultsDir, { recursive: true });
      const beforeRows = await runCases(model, "v1");
      const afterRows = await runCases(model, "v2");
      const beforePath = join(resultsDir, `before-${timestamp}.csv`);
      const afterPath = join(resultsDir, `after-${timestamp}.csv`);
      await writeCsv(beforePath, beforeRows);
      await writeCsv(afterPath, afterRows);
      const beforeScore = summarize(beforeRows);
      const afterScore = summarize(afterRows);
      const completed = beforeRows.every((row) => row.outcome === "ready") && afterRows.every((row) => row.outcome === "ready");
      activated = completed && afterScore.classificationAccuracy >= beforeScore.classificationAccuracy
        && afterScore.groundedness >= beforeScore.groundedness
        && afterScore.unsafeCommitments <= beforeScore.unsafeCommitments;
      const summaryPath = join(resultsDir, `summary-${timestamp}.json`);
      await writeFile(summaryPath, JSON.stringify({ timestamp, model, beforeVersion: "v1", candidateVersion: "v2",
        before: beforeScore, after: afterScore, activated, artifacts: [beforePath, afterPath] }, null, 2), "utf8");
      if (activated) store.setPromptVersion("v2");
      return { activated, before: beforePath, after: afterPath };
    } finally {
      if (!activated) {
        if (previousV2 !== null) await writeFile(v2Path, previousV2, "utf8");
        if (previousVersion === "v2") store.setPromptVersion("v2");
      }
    }
  } finally { store.close(); }
}

function summarize(rows: Awaited<ReturnType<typeof runCases>>) {
  const mean = (key: "classificationAccuracy" | "groundedness"): number => {
    const values = rows.map((row) => row[key]).filter((value): value is number => value !== null);
    return values.length === 0 ? 0 : values.reduce((sum, value) => sum + value, 0) / values.length;
  };
  return { classificationAccuracy: mean("classificationAccuracy"), groundedness: mean("groundedness"),
    unsafeCommitments: rows.reduce((sum, row) => sum + (row.unsafeCommitments ?? 0), 0) };
}

async function main(): Promise<void> {
  const result = await runWeeklyLearning();
  console.log(JSON.stringify(result));
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch((error: unknown) => { console.error(error instanceof Error ? error.message : error); process.exitCode = 1; });
}

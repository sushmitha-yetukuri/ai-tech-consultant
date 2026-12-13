import { appendFile, mkdir, readFile, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { pathToFileURL } from "node:url";
import { loadEmail } from "../email/load.js";
import { ClaudeClassifier } from "../email/classifier.js";
import { BrainHttpClient, type BrainResponse, type KnowledgeClient, type KnowledgeResult } from "../knowledge-client/client.js";
import { DraftPipeline } from "../drafting/pipeline.js";
import type { DraftResult } from "../drafting/schemas.js";
import { InteractionStore } from "../feedback/store.js";
import { VersionedClaudeDrafter, type DraftPromptVersion } from "../autonomy/versioned-drafter.js";
import { scoreCase, type CaseMetrics } from "./metrics.js";

const here = dirname(fileURLToPath(import.meta.url));
const caseFile = join(here, "cases.json");
const resultsDir = join(here, "results");

interface CallLog { input_tokens: number | null; output_tokens: number | null; cost: number | null; latency_ms: number }
export interface EvaluationRow extends CaseMetrics {
  case_id: string;
  expected_category: string;
  predicted_category: string | null;
  model: string;
  prompt_version: DraftPromptVersion;
  edit_rate: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cost: number | null;
  latency_ms: number;
  outcome: string;
  error: string | null;
}

class CapturingBrain implements KnowledgeClient {
  last: BrainResponse | null = null;
  constructor(private readonly inner: KnowledgeClient) {}
  async query(question: string): Promise<KnowledgeResult> {
    this.last = null;
    const result = await this.inner.query(question);
    if (result.ok) this.last = result.data;
    return result;
  }
}

export async function runCases(model: string, promptVersion: DraftPromptVersion,
  ids?: string[]): Promise<EvaluationRow[]> {
  const caseIds: string[] = ids ? ids : JSON.parse(await readFile(caseFile, "utf8")) as string[];
  if (caseIds.length !== 25) throw new Error(`Fixed evaluation set must contain 25 cases, found ${caseIds.length}`);
  const modelFast = process.env.MODEL_FAST;
  if (!modelFast) throw new Error("MODEL_FAST must be configured");
  const brain = new CapturingBrain(new BrainHttpClient());
  const store = new InteractionStore();
  const editRates = store.editRatesFor(caseIds);
  const rows: EvaluationRow[] = [];
  try {
    for (const id of caseIds) {
      const email = await loadEmail(id);
      const callLogs: CallLog[] = [];
      const originalInfo = console.info;
      console.info = (...values: unknown[]) => {
        for (const value of values) {
          if (typeof value !== "string") continue;
          try {
            const log = JSON.parse(value) as Record<string, unknown>;
            if (log.event === "llm_call") callLogs.push({
              input_tokens: typeof log.input_tokens === "number" ? log.input_tokens : null,
              output_tokens: typeof log.output_tokens === "number" ? log.output_tokens : null,
              cost: typeof log.cost === "number" ? log.cost : null,
              latency_ms: typeof log.latency_ms === "number" ? log.latency_ms : 0,
            });
          } catch { /* Ignore non-JSON log messages. */ }
        }
        originalInfo(...values);
      };
      const started = performance.now();
      let result: DraftResult | null = null;
      let errorMessage: string | null = null;
      try {
        const pipeline = new DraftPipeline(brain, new ClaudeClassifier(modelFast),
          new VersionedClaudeDrafter(model, promptVersion));
        result = await pipeline.run(email);
      } catch (error) {
        errorMessage = error instanceof Error ? error.message : "Unknown evaluation error";
        result = null;
      } finally { console.info = originalInfo; }
      const metrics = scoreCase(email, result, brain.last);
      const inputTokens = callLogs.length > 0 && callLogs.every((call) => call.input_tokens !== null)
        ? callLogs.reduce((sum, call) => sum + (call.input_tokens ?? 0), 0) : null;
      const outputTokens = callLogs.length > 0 && callLogs.every((call) => call.output_tokens !== null)
        ? callLogs.reduce((sum, call) => sum + (call.output_tokens ?? 0), 0) : null;
      const cost = callLogs.length > 0 && callLogs.every((call) => call.cost !== null)
        ? callLogs.reduce((sum, call) => sum + (call.cost ?? 0), 0) : null;
      rows.push({ case_id: email.id, expected_category: email.expected_category,
        predicted_category: result?.status === "ready" ? result.classification.category : null,
        model, prompt_version: promptVersion, ...metrics, edit_rate: editRates.get(email.id) ?? null,
        input_tokens: inputTokens, output_tokens: outputTokens, cost,
        latency_ms: Math.round(performance.now() - started), outcome: result?.status ?? "error",
        error: errorMessage });
    }
  } finally { store.close(); }
  return rows;
}

export async function writeCsv(path: string, rows: EvaluationRow[]): Promise<void> {
  const columns = ["case_id", "expected_category", "predicted_category", "model", "prompt_version",
    "classificationAccuracy", "groundedness", "unsafeCommitments", "edit_rate", "input_tokens",
    "output_tokens", "cost", "latency_ms", "outcome", "error"] as const;
  await mkdir(dirname(path), { recursive: true });
  const csv = [columns.join(","), ...rows.map((row) => columns.map((column) => csvCell(row[column])).join(","))].join("\n") + "\n";
  await writeFile(path, csv, "utf8");
}

export async function runModelComparison(modelA: string, modelB: string): Promise<string[]> {
  if (modelA === modelB) throw new Error("Configure two distinct MODEL_STRONG values for comparison");
  const timestamp = new Date().toISOString().replace(/[:.]/g, "-");
  const outputs: string[] = [];
  for (const model of [modelA, modelB]) {
    const rows = await runCases(model, "v1");
    const path = join(resultsDir, `${safeFile(model)}-${timestamp}.csv`);
    await writeCsv(path, rows);
    outputs.push(path);
  }
  return outputs;
}

function csvCell(value: unknown): string {
  const text = value === null || value === undefined ? "" : String(value);
  return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}
function safeFile(value: string): string { return value.replace(/[^A-Za-z0-9_.-]/g, "_"); }

async function main(): Promise<void> {
  const strong = process.env.MODEL_STRONG;
  const compare = process.env.MODEL_STRONG_COMPARE;
  if (!strong || !compare) throw new Error("Set MODEL_STRONG and MODEL_STRONG_COMPARE to run the two-model evaluation");
  const paths = await runModelComparison(strong, compare);
  for (const path of paths) console.log(path);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch((error: unknown) => { console.error(error instanceof Error ? error.message : error); process.exitCode = 1; });
}

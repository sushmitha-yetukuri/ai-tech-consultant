import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { GoogleGenAI } from "@google/genai";
import type { ZodType } from "zod";
import { requestContext } from "./request-context.js";

export function configuredModel(kind: "fast" | "strong"): string {
  return process.env[kind === "fast" ? "MODEL_FAST" : "MODEL_STRONG"]
    || (kind === "fast" ? "gemini-3.5-flash-lite" : "gemini-3.6-flash");
}

export function geminiRates(model: string, date = new Date()): [number, number] {
  const defaults: Record<string, [number, number]> = {
    "gemini-3.5-flash-lite": [0.30, 2.50],
    "gemini-3.6-flash": date.toISOString().slice(0, 10) <= "2026-12-31" ? [0.75, 3.75] : [1.50, 7.50],
  };
  const fallback = defaults[model];
  const a = process.env.GEMINI_INPUT_COST_PER_MILLION;
  const b = process.env.GEMINI_OUTPUT_COST_PER_MILLION;
  if ((!a && !fallback) || (!b && !fallback)) throw new Error(`Configure Gemini rates for ${model}`);
  const rates: [number, number] = [a ? Number(a) : fallback![0], b ? Number(b) : fallback![1]];
  if (rates.some((v) => !Number.isFinite(v) || v < 0)) throw new Error("Invalid Gemini rates");
  return rates;
}

export async function callGeminiJson<T>(options: {
  task: string; model: string; prompt?: string; promptFile?: string; payload: string; schema: ZodType<T>;
  apiKey?: string; maxAttempts?: number;
}): Promise<T> {
  const key = options.apiKey ?? process.env.GEMINI_API_KEY;
  if (!key) throw new Error("GEMINI_API_KEY is required");
  const prompt = options.prompt ?? (options.promptFile
    ? await readFile(fileURLToPath(new URL("../../prompts/" + options.promptFile, import.meta.url)), "utf8") : "");
  const model = options.model;
  const rates = geminiRates(model);
  const client = new GoogleGenAI({ apiKey: key, httpOptions: { timeout: Number(process.env.LLM_TIMEOUT_MS ?? 30_000) } });
  let repair = "";
  let last: unknown;
  for (let attempt = 0; attempt < (options.maxAttempts ?? 2); attempt += 1) {
    const started = performance.now();
    let input: number | null = null, output: number | null = null;
    try {
      const response = await pacedCall(() => client.models.generateContent({ model, contents: options.payload + repair,
        config: { systemInstruction: prompt, responseMimeType: "application/json" } }));
      input = response.usageMetadata?.promptTokenCount ?? null;
      const candidates = response.usageMetadata?.candidatesTokenCount;
      output = candidates === undefined ? null : candidates + (response.usageMetadata?.thoughtsTokenCount ?? 0);
      return options.schema.parse(JSON.parse(response.text ?? ""));
    } catch (error) {
      last = error;
      repair = "\nReturn corrected JSON matching the requested schema.";
    } finally {
      const cost = input === null || output === null ? null : (input * rates[0] + output * rates[1]) / 1_000_000;
      console.info(JSON.stringify({ event: "llm_call", task: options.task, model, input_tokens: input,
        output_tokens: output, actual_cost_usd: 0, paid_equivalent_cost_usd: cost, billing: "free_tier_assumed", latency_ms: Math.round(performance.now() - started),
        request_id: requestContext.getStore() ?? null }));
    }
  }
  throw new Error("Gemini did not return valid structured output", { cause: last });
}

let nextRequest = 0;
async function pacedCall<T>(fn: () => Promise<T>): Promise<T> {
  for (let attempt = 0; attempt < 5; attempt++) {
    const now = Date.now();
    const wait = Math.max(0, nextRequest - now);
    nextRequest = Math.max(now, nextRequest) + 500;
    await new Promise(resolve => setTimeout(resolve, wait));
    try { return await fn(); } catch (error) {
      const status = (error as { status?: number; code?: number }).status ?? (error as { code?: number }).code;
      if ((status !== 429 && status !== 503) || attempt === 4) throw error;
      await new Promise(resolve => setTimeout(resolve, Math.min(30000, 1000 * 2 ** attempt) + Math.random() * 1000));
    }
  }
  throw new Error("Retry limit reached");
}

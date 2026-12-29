import { GoogleGenAI } from "@google/genai";
import type { ZodType } from "zod";
import { requestContext } from "./request-context.js";

export function llmProvider(): "anthropic" | "gemini" {
  const provider = process.env.LLM_PROVIDER ?? "anthropic";
  if (provider !== "anthropic" && provider !== "gemini") throw new Error("Invalid LLM_PROVIDER");
  return provider;
}

export function geminiModel(configured: string, task: string): string {
  const fast = task === "email_classification";
  return configured.startsWith("gemini-") ? configured : process.env[fast ? "GEMINI_MODEL_FAST" : "GEMINI_MODEL_STRONG"]
    || (fast ? "gemini-3.5-flash-lite" : "gemini-3.6-flash");
}

export function configuredModel(kind: "fast" | "strong"): string {
  const value = process.env[kind === "fast" ? "MODEL_FAST" : "MODEL_STRONG"] ?? "";
  if (llmProvider() === "gemini") return geminiModel(value, kind === "fast" ? "email_classification" : "email_draft");
  if (!value) throw new Error(`MODEL_${kind.toUpperCase()} is required`);
  return value;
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
  task: string; model: string; prompt: string; payload: string; schema: ZodType<T>;
  apiKey?: string; maxAttempts?: number;
}): Promise<T> {
  const key = options.apiKey ?? process.env.GEMINI_API_KEY;
  if (!key) throw new Error("GEMINI_API_KEY is required");
  const model = geminiModel(options.model, options.task);
  const rates = geminiRates(model);
  const client = new GoogleGenAI({ apiKey: key, httpOptions: { timeout: Number(process.env.LLM_TIMEOUT_MS ?? 30_000) } });
  let repair = "";
  let last: unknown;
  for (let attempt = 0; attempt < (options.maxAttempts ?? 2); attempt += 1) {
    const started = performance.now();
    let input: number | null = null, output: number | null = null;
    try {
      const response = await client.models.generateContent({ model, contents: options.payload + repair,
        config: { systemInstruction: options.prompt, responseMimeType: "application/json" } });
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
        output_tokens: output, cost, latency_ms: Math.round(performance.now() - started),
        request_id: requestContext.getStore() ?? null }));
    }
  }
  throw new Error("Gemini did not return valid structured output", { cause: last });
}

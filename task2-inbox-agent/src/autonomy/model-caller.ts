import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { z, type ZodType } from "zod";
import { callGeminiJson, llmProvider } from "../drafting/gemini.js";
import { requestContext } from "../drafting/request-context.js";

interface ClaudeOptions<T> {
  task: string;
  model: string;
  promptFile: string;
  payload: string;
  schema: ZodType<T>;
}
interface Usage { input_tokens?: number; output_tokens?: number }
interface Message { content?: Array<{ type?: string; text?: string }>; usage?: Usage }

export async function callPart7Claude<T>(options: ClaudeOptions<T>): Promise<T> {
  if (llmProvider() === "gemini") {
    const prompt = await readFile(join(process.cwd(), "prompts", options.promptFile), "utf8");
    return callGeminiJson({ ...options, prompt });
  }
  const key = process.env.ANTHROPIC_API_KEY;
  if (!key) throw new Error("ANTHROPIC_API_KEY is required for draft generation");
  const inputRate = requiredRate("CLAUDE_INPUT_COST_PER_MILLION");
  const outputRate = requiredRate("CLAUDE_OUTPUT_COST_PER_MILLION");
  const prompt = await readFile(join(process.cwd(), "prompts", options.promptFile), "utf8");
  let repair = "";
  let lastError: Error = new Error("No Claude response received");
  for (let attempt = 0; attempt < 2; attempt += 1) {
    const started = performance.now();
    let message: Message = {};
    let logged = false;
    try {
      const response = await fetch("https://api.anthropic.com/v1/messages", {
        method: "POST", headers: { "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json" },
        signal: AbortSignal.timeout(Number(process.env.LLM_TIMEOUT_MS ?? 30_000)),
        body: JSON.stringify({ model: options.model, max_tokens: 1200,
          system: prompt,
          messages: [{ role: "user", content: `${options.payload}${repair}` }] }),
      });
      const body: unknown = await response.json();
      message = body as Message;
      log(options.task, options.model, message.usage ?? {}, performance.now() - started, inputRate, outputRate);
      logged = true;
      if (!response.ok) throw new Error(`Claude returned HTTP ${response.status}`);
      const text = message.content?.filter((block) => block.type === "text").map((block) => block.text ?? "").join("\n") ?? "";
      const parsed: unknown = JSON.parse(text);
      const valid = options.schema.safeParse(parsed);
      if (!valid.success) throw new Error(`Output schema validation failed: ${valid.error.message}`);
      return valid.data;
    } catch (error) {
      if (!logged) log(options.task, options.model, message.usage ?? {}, performance.now() - started, inputRate, outputRate);
      lastError = error instanceof Error ? error : new Error("Unknown Claude request error");
      repair = `\n\nThe previous output was invalid (${lastError.message}). Return only valid JSON matching the requested schema.`;
    }
  }
  throw lastError;
}

function requiredRate(name: string): number {
  const rate = Number(process.env[name]);
  if (!process.env[name] || !Number.isFinite(rate) || rate < 0) throw new Error(`${name} must be set to log call cost`);
  return rate;
}

function log(task: string, model: string, usage: Usage, duration: number, inputRate: number, outputRate: number): void {
  const input = usage.input_tokens ?? null;
  const output = usage.output_tokens ?? null;
  const cost = input === null || output === null ? null : (input * inputRate + output * outputRate) / 1_000_000;
  console.info(JSON.stringify({ event: "llm_call", task, model, input_tokens: input, output_tokens: output,
    cost, latency_ms: Math.round(duration), request_id: requestContext.getStore() ?? null }));
}

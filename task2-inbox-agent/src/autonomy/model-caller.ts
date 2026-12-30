import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { z, type ZodType } from "zod";
import { callGeminiJson } from "../drafting/gemini.js";
import { requestContext } from "../drafting/request-context.js";

interface GeminiOptions<T> {
  task: string;
  model: string;
  promptFile: string;
  payload: string;
  schema: ZodType<T>;
}
interface Usage { input_tokens?: number; output_tokens?: number }
interface Message { content?: Array<{ type?: string; text?: string }>; usage?: Usage }

export async function callGemini<T>(options: GeminiOptions<T>): Promise<T> {
  const prompt = await readFile(join(process.cwd(), "prompts", options.promptFile), "utf8");
  return callGeminiJson({ ...options, prompt });
}

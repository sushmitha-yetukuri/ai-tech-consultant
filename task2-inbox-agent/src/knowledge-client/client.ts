import { z } from "zod";
import { randomUUID } from "node:crypto";

const brainResponseSchema = z.object({
  answer: z.string(),
  status: z.enum(["answered", "insufficient_evidence"]),
  sources: z.array(z.object({
    title: z.string(), url: z.string().url(), snippet: z.string(), relevance: z.number(),
    image_url: z.string().url().nullable().optional(),
  })),
  confidence: z.number().nullable(),
  needs_human: z.boolean(),
  escalation_id: z.string().nullable(),
  request_id: z.string(),
});
export type BrainResponse = z.infer<typeof brainResponseSchema>;

export type KnowledgeResult =
  | { ok: true; data: BrainResponse }
  | { ok: false; kind: "unavailable"; message: string };

export interface KnowledgeClient {
  query(question: string, requestId?: string): Promise<KnowledgeResult>;
}

export interface BrainClientOptions {
  baseUrl?: string;
  apiKey?: string;
  timeoutMs?: number;
  retries?: number;
  fetcher?: typeof fetch;
}

export class BrainHttpClient implements KnowledgeClient {
  private readonly baseUrl: string;
  private readonly timeoutMs: number;
  private readonly retries: number;
  private readonly fetcher: typeof fetch;

  constructor(private readonly options: BrainClientOptions = {}) {
    this.baseUrl = (options.baseUrl ?? process.env.BRAIN_URL ?? "http://localhost:8000").replace(/\/$/, "");
    this.timeoutMs = options.timeoutMs ?? 5_000;
    this.retries = options.retries ?? 1;
    this.fetcher = options.fetcher ?? fetch;
    if (!Number.isInteger(this.retries) || this.retries < 0) throw new Error("retries must be a non-negative integer");
    if (this.timeoutMs <= 0) throw new Error("timeoutMs must be positive");
  }

  async query(question: string, requestId: string = randomUUID()): Promise<KnowledgeResult> {
    const correlationId = /^[\x20-\x7e]{1,128}$/.test(requestId) ? requestId : randomUUID();
    let lastMessage = "Brain request failed";
    for (let attempt = 0; attempt <= this.retries; attempt += 1) {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), this.timeoutMs);
      try {
        const headers: Record<string, string> = { "content-type": "application/json", "x-request-id": correlationId };
        const apiKey = this.options.apiKey ?? process.env.BRAIN_API_KEY;
        if (apiKey) headers["x-api-key"] = apiKey;
        const response = await this.fetcher(`${this.baseUrl}/query`, {
          method: "POST", headers, body: JSON.stringify({ question }), signal: controller.signal,
        });
        if (!response.ok) throw new Error(`Brain returned HTTP ${response.status}`);
        const parsed: unknown = await response.json();
        return { ok: true, data: brainResponseSchema.parse(parsed) };
      } catch (error) {
        lastMessage = error instanceof Error ? error.message : "Unknown Brain client error";
      } finally {
        clearTimeout(timer);
      }
    }
    return { ok: false, kind: "unavailable", message: lastMessage };
  }
}

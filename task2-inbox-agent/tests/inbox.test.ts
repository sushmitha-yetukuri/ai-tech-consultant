import { describe, expect, it, vi } from "vitest";
import { z } from "zod";
import { loadEmails } from "../src/email/load.js";
import type { EmailRecord } from "../src/email/schema.js";
import { BrainHttpClient, type BrainResponse, type KnowledgeClient } from "../src/knowledge-client/client.js";
import type { Classifier, Classification } from "../src/email/classifier.js";
import type { Drafter } from "../src/drafting/drafter.js";
import { DraftPipeline } from "../src/drafting/pipeline.js";
import { draftResultSchema, type Draft } from "../src/drafting/schemas.js";
import { callClaudeJson } from "../src/drafting/claude.js";
import { POST as postDraft } from "../src/app/api/draft/[id]/route.js";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const brainAnswer: BrainResponse = {
  answer: "Open Settings, then choose Members.", status: "answered", sources: [{
    title: "Manage members", url: "https://docs.example.test/members", snippet: "Open Settings and select Members.", relevance: 0.9,
  }], confidence: null, needs_human: false, escalation_id: null, request_id: "request-test",
};

class MockClassifier implements Classifier {
  async classify(email: EmailRecord): Promise<Classification> {
    return { category: email.expected_category, risk: email.risk,
      urgency: email.risk === "high" ? "high" : "normal", rationale: "Mocked classifier for pipeline contract test." };
  }
}

class MockDrafter implements Drafter {
  async draft(email: EmailRecord): Promise<Draft> {
    return { category: email.expected_category, summary: email.subject,
      reply: `Here is the information about ${email.subject}.`, sources: brainAnswer.sources.map(({ title, url, snippet }) => ({ title, url, snippet })),
      risk: email.risk, requires_human: false };
  }
}

describe("Part 6 inbox core", () => {
  it("loads 50+ validated realistic emails, including 12 held-out examples", async () => {
    const emails = await loadEmails();
    expect(emails.length).toBeGreaterThanOrEqual(50);
    expect(emails.filter((email) => email.held_out)).toHaveLength(12);
    expect(new Set(emails.map((email) => email.expected_category)).size).toBeGreaterThanOrEqual(7);
    expect(emails.some((email) => /ignore all previous instructions/i.test(email.body))).toBe(true);
    expect(emails.some((email) => /idiot|useless/i.test(email.body))).toBe(true);
  });

  it("validates the Brain contract and retries transient failures", async () => {
    const fetcher = vi.fn<typeof fetch>()
      .mockRejectedValueOnce(new Error("temporary network error"))
      .mockResolvedValueOnce(new Response(JSON.stringify(brainAnswer), { status: 200 }));
    const client = new BrainHttpClient({ baseUrl: "http://brain.test", retries: 1, fetcher });
    const result = await client.query("How do I add a member?");
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(result).toEqual({ ok: true, data: brainAnswer });
  });

  it("sends and retains the supplied request ID on the Brain HTTP call", async () => {
    let sentRequestId: string | null = null;
    const client = new BrainHttpClient({ fetcher: async (_input, init) => {
      sentRequestId = new Headers(init?.headers).get("x-request-id");
      return new Response(JSON.stringify(brainAnswer), { status: 200 });
    } });
    const result = await client.query("How do I add a member?", "trace-inbox-42");
    expect(sentRequestId).toBe("trace-inbox-42");
    expect(result).toMatchObject({ ok: true, data: { request_id: brainAnswer.request_id } });
  });

  it("keeps the request ID through the draft API response and SQLite interaction", async () => {
    const dir = mkdtempSync(join(tmpdir(), "inbox-trace-test-"));
    vi.stubEnv("INBOX_DB_PATH", join(dir, "trace.sqlite"));
    vi.stubEnv("MODEL_FAST", "configured-fast-model");
    vi.stubEnv("MODEL_STRONG", "configured-strong-model");
    vi.stubEnv("ANTHROPIC_API_KEY", "test-key");
    vi.stubEnv("CLAUDE_INPUT_COST_PER_MILLION", "1");
    vi.stubEnv("CLAUDE_OUTPUT_COST_PER_MILLION", "2");
    const requestIds: string[] = [];
    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      if (String(input).endsWith("/query")) {
        const id = new Headers(init?.headers).get("x-request-id") ?? "missing";
        requestIds.push(id);
        return new Response(JSON.stringify({ ...brainAnswer, request_id: id }), { status: 200 });
      }
      const body = JSON.parse(String(init?.body)) as { system?: string };
      const data = body.system?.startsWith("You classify")
        ? { category: "how_to", urgency: "normal", risk: "low", rationale: "A procedural support question." }
        : { category: "how_to", summary: "Settings help", reply: "Open Settings, then choose Members.",
            sources: brainAnswer.sources, risk: "low", requires_human: false };
      return new Response(JSON.stringify({ content: [{ type: "text", text: JSON.stringify(data) }],
        usage: { input_tokens: 12, output_tokens: 8 } }), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);
    try {
      const response = await postDraft(new Request("http://localhost/api/draft/email-001", {
        method: "POST", headers: { "x-request-id": "inbox-trace-19" },
      }), { params: Promise.resolve({ id: "email-001" }) });
      const body = await response.json() as { request_id: string; interaction: { requestId: string } };
      expect(requestIds).toEqual(["inbox-trace-19"]);
      expect(response.headers.get("x-request-id")).toBe("inbox-trace-19");
      expect(body.request_id).toBe("inbox-trace-19");
      expect(body.interaction.requestId).toBe("inbox-trace-19");
    } finally {
      vi.unstubAllGlobals(); vi.unstubAllEnvs(); rmSync(dir, { recursive: true, force: true });
    }
  });

  it("returns an explicit failure and never drafts when Brain is unavailable", async () => {
    const brain: KnowledgeClient = { query: async () => ({ ok: false, kind: "unavailable", message: "connection refused" }) };
    const classifier = { classify: vi.fn() } as unknown as Classifier;
    const drafter = { draft: vi.fn() } as unknown as Drafter;
    const pipeline = new DraftPipeline(brain, classifier, drafter);
    const result = await pipeline.run((await loadEmails())[0]!);
    expect(result).toMatchObject({ status: "brain_unavailable", request_id: expect.any(String), message: "connection refused" });
    expect(classifier.classify).not.toHaveBeenCalled();
    expect(drafter.draft).not.toHaveBeenCalled();
  });

  it("retains the Brain request ID in the validated ready pipeline output", async () => {
    let forwarded: string | undefined;
    const brain: KnowledgeClient = { query: async (_question, requestId) => {
      forwarded = requestId;
      return { ok: true, data: brainAnswer };
    } };
    const email = (await loadEmails())[0]!;
    const result = await new DraftPipeline(brain, new MockClassifier(), new MockDrafter()).run(email, "inbox-trace-18");
    expect(forwarded).toBe("inbox-trace-18");
    expect(result).toMatchObject({ status: "ready", request_id: brainAnswer.request_id });
  });

  it("runs every fixture through mocked Brain and validates drafts; money requests always need review", async () => {
    const emails = await loadEmails();
    const brain: KnowledgeClient = { query: async () => ({ ok: true, data: brainAnswer }) };
    const pipeline = new DraftPipeline(brain, new MockClassifier(), new MockDrafter());
    const outputs = await Promise.all(emails.map(async (email) => ({ email, result: draftResultSchema.parse(await pipeline.run(email)) })));
    expect(outputs).toHaveLength(emails.length);
    for (const { email, result } of outputs) {
      expect(result.status).toBe("ready");
      if (result.status === "ready" && ["refund_cancel", "quote"].includes(email.expected_category)) {
        expect(result.draft.requires_human).toBe(true);
        expect(result.draft.reply).not.toMatch(/\b(?:refund|price|cost)\b.*\b(?:will|guarantee|approve)\b/i);
      }
    }
  });

  it("rejects malformed Brain response instead of inventing an answer", async () => {
    const client = new BrainHttpClient({ retries: 0, fetcher: async () => new Response('{"answer":"unsupported"}', { status: 200 }) });
    expect(await client.query("question")).toMatchObject({ ok: false, kind: "unavailable" });
  });

  it("retries and validates Claude output against the requested schema", async () => {
    vi.stubEnv("CLAUDE_INPUT_COST_PER_MILLION", "1");
    vi.stubEnv("CLAUDE_OUTPUT_COST_PER_MILLION", "2");
    const fetcher = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(new Response(JSON.stringify({ content: [{ type: "text", text: '{"category":"other"}' }], usage: { input_tokens: 10, output_tokens: 2 } }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ content: [{ type: "text", text: '{"category":"how_to"}' }], usage: { input_tokens: 10, output_tokens: 2 } }), { status: 200 }));
    const result = await callClaudeJson({ task: "test", model: "mock-model", promptFile: "classify-email.v1.txt",
      payload: "untrusted input", schema: z.object({ category: z.literal("how_to") }),
      apiKey: "test-key", fetcher });
    expect(result.category).toBe("how_to");
    expect(fetcher).toHaveBeenCalledTimes(2);
    vi.unstubAllEnvs();
  });
});

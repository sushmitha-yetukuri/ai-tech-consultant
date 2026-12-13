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

  it("returns an explicit failure and never drafts when Brain is unavailable", async () => {
    const brain: KnowledgeClient = { query: async () => ({ ok: false, kind: "unavailable", message: "connection refused" }) };
    const classifier = { classify: vi.fn() } as unknown as Classifier;
    const drafter = { draft: vi.fn() } as unknown as Drafter;
    const pipeline = new DraftPipeline(brain, classifier, drafter);
    const result = await pipeline.run((await loadEmails())[0]!);
    expect(result).toEqual({ status: "brain_unavailable", message: "connection refused" });
    expect(classifier.classify).not.toHaveBeenCalled();
    expect(drafter.draft).not.toHaveBeenCalled();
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

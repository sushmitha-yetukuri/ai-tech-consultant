import { afterEach, describe, expect, it, vi } from "vitest";
import { z } from "zod";

const generate = vi.hoisted(() => vi.fn());
vi.mock("@google/genai", () => ({ GoogleGenAI: class { models = { generateContent: generate }; } }));
import { callClaudeJson } from "../src/drafting/claude.js";
import { geminiRates } from "../src/drafting/gemini.js";

afterEach(() => { vi.unstubAllEnvs(); vi.clearAllMocks(); });

describe("Gemini provider", () => {
  it("switches providers and retries invalid structured output", async () => {
    vi.stubEnv("LLM_PROVIDER", "gemini");
    vi.stubEnv("GEMINI_API_KEY", "test");
    vi.stubEnv("GEMINI_MODEL_FAST", "gemini-3.5-flash-lite");
    vi.stubEnv("GEMINI_INPUT_COST_PER_MILLION", "");
    vi.stubEnv("GEMINI_OUTPUT_COST_PER_MILLION", "");
    generate.mockResolvedValueOnce({ text: "invalid" }).mockResolvedValueOnce({ text: '{"category":"how_to"}' });
    const result = await callClaudeJson({ task: "email_classification", model: "claude-test",
      promptFile: "classify-email.v1.txt", payload: "test", schema: z.object({ category: z.string() }) });
    expect(result.category).toBe("how_to");
    expect(generate).toHaveBeenCalledTimes(2);
    expect(generate.mock.calls[0]?.[0].model).toBe("gemini-3.5-flash-lite");
  });

  it("uses the specified date for flash pricing", () => {
    vi.stubEnv("GEMINI_INPUT_COST_PER_MILLION", "");
    vi.stubEnv("GEMINI_OUTPUT_COST_PER_MILLION", "");
    expect(geminiRates("gemini-3.6-flash", new Date("2026-12-31T12:00:00Z"))).toEqual([0.75, 3.75]);
    expect(geminiRates("gemini-3.6-flash", new Date("2027-01-01T00:00:00Z"))).toEqual([1.5, 7.5]);
  });
});

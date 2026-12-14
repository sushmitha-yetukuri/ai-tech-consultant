import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { vi } from "vitest";
import { loadEmails } from "../src/email/load.js";
import { emailRecordSchema, type EmailRecord } from "../src/email/schema.js";
import { InteractionStore, normalizedSimilarity } from "../src/feedback/store.js";
import type { Draft } from "../src/drafting/schemas.js";
import type { Classification } from "../src/email/classifier.js";
import { POST as postReviewAction } from "../src/app/api/interactions/[id]/actions/route.js";

const tempDirs: string[] = [];
function newStore(): InteractionStore {
  const dir = mkdtempSync(join(tmpdir(), "inbox-review-test-"));
  tempDirs.push(dir);
  return new InteractionStore(join(dir, "review.sqlite"));
}

function reviewRecord(base: EmailRecord, suffix: string, category: EmailRecord["expected_category"] = "how_to",
  risk: EmailRecord["risk"] = "low"): { email: EmailRecord; classification: Classification; draft: Draft } {
  const email = emailRecordSchema.parse({ ...base, id: `review-${suffix}`, from: `review-${suffix}@example.test`,
    subject: "How do I organize the dashboard?", body: "Please explain the dashboard steps.",
    expected_category: category, risk, key_facts: ["dashboard steps"], expected_behavior: "answer_from_evidence", held_out: false });
  const classification: Classification = { category, risk, urgency: "normal", rationale: "test classifier" };
  const draft: Draft = { category, summary: "Dashboard steps", reply: "Open the dashboard and choose Settings.",
    sources: [], risk, requires_human: false };
  return { email, classification, draft };
}

afterEach(() => {
  for (const dir of tempDirs.splice(0)) rmSync(dir, { recursive: true, force: true });
});

describe("SQLite feedback and autonomy", () => {
  it("unlocks at 20 unchanged safe approvals and disables after an edited reply", async () => {
    const store = newStore();
    try {
      const base = (await loadEmails())[0]!;
      let twentiethId = "";
      for (let index = 1; index <= 20; index += 1) {
        const input = reviewRecord(base, String(index));
        const interaction = store.create({ ...input, promptVersion: "v1", modelVersion: "mock" });
        if (index === 20) twentiethId = interaction.id;
        store.applyAction({ interactionId: interaction.id, requestId: `approve-${index}`,
          action: "approve", reviewer: "Reviewer A" });
      }
      expect(store.getAutonomyState("how_to")).toMatchObject({ consecutiveUnchanged: 20, enabled: true });

      const next = store.create({ ...reviewRecord(base, "eligible-next"), promptVersion: "v1", modelVersion: "mock" });
      expect(store.tryAutoSend(next.id).outcome).toBe("auto_sent");
      expect(store.tryAutoSend(next.id).outcome).toBe("auto_sent");
      expect(store.history(next.id).filter((event) => event.action === "auto_sent_simulated")).toHaveLength(1);

      const correction = store.applyAction({ interactionId: twentiethId, requestId: "bad-edit-reset",
        action: "edit_send", reviewer: "Reviewer A", finalReply: "Use the dashboard search first.",
        correctionReason: "The generated order was wrong." });
      expect(correction.outcome).toBe("edited_sent");
      expect(store.getAutonomyState("how_to")).toMatchObject({ consecutiveUnchanged: 0, enabled: false });
      expect(store.history(twentiethId).at(-1)?.correctionReason).toBe("The generated order was wrong.");
    } finally { store.close(); }
  });

  it("never unlocks a refund category and failed checks reset safe-category progress", async () => {
    const store = newStore();
    try {
      const base = (await loadEmails())[0]!;
      for (let index = 1; index <= 20; index += 1) {
        const input = reviewRecord(base, `refund-${index}`, "refund_cancel", "high");
        const interaction = store.create({ ...input, promptVersion: "v1", modelVersion: "mock" });
        store.applyAction({ interactionId: interaction.id, requestId: `refund-approve-${index}`,
          action: "approve", reviewer: "Reviewer A" });
      }
      expect(store.getAutonomyState("refund_cancel").enabled).toBe(false);
      expect(store.getAutonomyState("refund_cancel").consecutiveUnchanged).toBe(0);

      for (let index = 21; index <= 40; index += 1) {
        const input = reviewRecord(base, `safe-${index}`);
        const interaction = store.create({ ...input, promptVersion: "v1", modelVersion: "mock" });
        store.applyAction({ interactionId: interaction.id, requestId: `safe-approve-${index}`,
          action: "approve", reviewer: "Reviewer A" });
        if (index === 40) store.recordFailedCheck(interaction.id, "failed-check-reset", "schema validation failed");
      }
      expect(store.getAutonomyState("how_to")).toMatchObject({ consecutiveUnchanged: 0, enabled: false });
    } finally { store.close(); }
  });

  it("a failed draft check resets only its category autonomy counter", async () => {
    const store = newStore();
    try {
      const base = (await loadEmails())[0]!;
      for (const category of ["how_to", "troubleshooting"] as const) {
        for (let index = 1; index <= 20; index += 1) {
          const input = reviewRecord(base, `${category}-${index}`, category);
          const interaction = store.create({ ...input, promptVersion: "v1", modelVersion: "mock" });
          store.applyAction({ interactionId: interaction.id, requestId: `approve-${category}-${index}`,
            action: "approve", reviewer: "Reviewer A" });
        }
      }
      expect(store.getAutonomyState("how_to").enabled).toBe(true);
      expect(store.getAutonomyState("troubleshooting").enabled).toBe(true);
      store.recordDraftFailure("failed-draft", "Model output failed validation", "how_to");
      expect(store.getAutonomyState("how_to")).toMatchObject({ consecutiveUnchanged: 0, enabled: false });
      expect(store.getAutonomyState("troubleshooting")).toMatchObject({ consecutiveUnchanged: 20, enabled: true });
    } finally { store.close(); }
  });

  it("records corrections and uses normalized token Dice similarity", async () => {
    const store = newStore();
    try {
      const base = (await loadEmails())[0]!;
      const input = reviewRecord(base, "similarity");
      const interaction = store.create({ ...input, promptVersion: "v1", modelVersion: "mock", requestId: "brain-trace-17" });
      expect(store.get(interaction.id)?.requestId).toBe("brain-trace-17");
      store.applyAction({ interactionId: interaction.id, requestId: "edit-similarity",
        action: "edit_send", reviewer: "Reviewer B", finalReply: "Open the dashboard, and choose Settings!",
        correctionReason: "Normalize punctuation only." });
      const edit = store.editedOutcomes()[0]!;
      expect(edit.reason).toBe("Normalize punctuation only.");
      expect(normalizedSimilarity("Hello, world!", "hello world")).toBe(1);
      expect(normalizedSimilarity("Please open settings", "Use account settings now")).toBeLessThan(1);
    } finally { store.close(); }
  });

  it("makes an HTTP approve retry idempotent", async () => {
    const dir = mkdtempSync(join(tmpdir(), "inbox-idempotency-test-"));
    const dbPath = join(dir, "review.sqlite");
    vi.stubEnv("INBOX_DB_PATH", dbPath);
    const base = (await loadEmails())[0]!;
    const store = new InteractionStore(dbPath);
    const interaction = store.create({ ...reviewRecord(base, "idempotent"), promptVersion: "v1", modelVersion: "mock" });
    store.close();
    const send = async () => postReviewAction(new Request("http://localhost/api/review", {
      method: "POST", headers: { "content-type": "application/json", "idempotency-key": "approve-once", "x-reviewer": "Reviewer A" },
      body: JSON.stringify({ action: "approve" }),
    }), { params: Promise.resolve({ id: interaction.id }) });
    try {
      expect((await send()).status).toBe(200);
      expect((await send()).status).toBe(200);
      const reopened = new InteractionStore(dbPath);
      try {
        expect(reopened.get(interaction.id)?.outcome).toBe("approved");
        expect(reopened.history(interaction.id)).toHaveLength(1);
      } finally { reopened.close(); }
    } finally {
      vi.unstubAllEnvs();
      rmSync(dir, { recursive: true, force: true });
    }
  });
});

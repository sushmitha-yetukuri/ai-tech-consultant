import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { emailCategorySchema, emailRecordSchema, riskSchema, type EmailCategory, type EmailRecord, type Risk } from "../email/schema.js";
import { draftSchema, type Draft } from "../drafting/schemas.js";
import type { Classification } from "../email/classifier.js";
import { z } from "zod";

export type Outcome = "pending" | "approved" | "edited_sent" | "rejected" | "escalated" | "auto_sent";
export type ReviewAction = "approve" | "edit_send" | "reject_write_own" | "escalate";

export interface InteractionInput {
  email: EmailRecord;
  classification: Classification;
  draft: Draft;
  promptVersion: string;
  modelVersion: string;
  requestId?: string | undefined;
}

export interface Interaction {
  id: string;
  email: EmailRecord;
  classification: Classification;
  draft: Draft;
  humanEditedReply: string | null;
  finalSentReply: string | null;
  promptVersion: string;
  modelVersion: string;
  requestId: string | null;
  outcome: Outcome;
  createdAt: string;
  updatedAt: string;
}

export interface FeedbackEvent {
  id: number;
  action: string;
  before: unknown;
  after: unknown;
  correctionReason: string | null;
  createdAt: string;
}

export interface AutonomyState {
  category: EmailCategory;
  consecutiveUnchanged: number;
  enabled: boolean;
  editRate: number;
  windowCount: number;
}

export interface ActionInput {
  interactionId: string;
  requestId: string;
  action: ReviewAction;
  reviewer: string;
  finalReply?: string;
  correctionReason?: string;
}

interface RawInteraction {
  id: string; email_json: string; classification_json: string; draft_json: string;
  human_edited_reply: string | null; final_sent_reply: string | null; correction_reason: string | null;
  prompt_version: string; model_version: string; outcome: Outcome;
  request_id: string | null;
  created_at: string; updated_at: string;
}

const blockedCategories = new Set<string>(["refund_cancel", "complaint", "legal", "security", "quote"]);
const alwaysGuardedContent = /\b(security|legal|lawsuit|threat|harass|refund|reimburse|cancel(?:lation)?|charge|billing|subscription|quote|pricing|price|cost|estimate)\b/i;
const storedClassificationSchema = z.object({ category: emailCategorySchema,
  urgency: z.enum(["low", "normal", "high", "urgent"]), risk: riskSchema, rationale: z.string().min(1) });

export class InteractionStore {
  private readonly db: DatabaseSync;
  private readonly editThreshold: number;
  private readonly windowSize: number;

  constructor(path = process.env.INBOX_DB_PATH ?? resolve(process.cwd(), ".inbox-agent.sqlite")) {
    mkdirSync(dirname(path), { recursive: true });
    this.db = new DatabaseSync(path);
    this.db.exec("PRAGMA foreign_keys = ON; PRAGMA journal_mode = WAL;");
    this.editThreshold = parseFraction(process.env.AUTONOMY_EDIT_RATE_THRESHOLD, 0.25);
    this.windowSize = parsePositiveInteger(process.env.AUTONOMY_EDIT_WINDOW, 20);
    this.initialize();
  }

  close(): void { this.db.close(); }

  create(input: InteractionInput): Interaction {
    const existing = this.getByEmailId(input.email.id);
    if (existing) return existing;
    const now = new Date().toISOString();
    this.db.prepare(`INSERT INTO interactions
      (id,email_json,classification_json,draft_json,prompt_version,model_version,request_id,outcome,created_at,updated_at)
      VALUES(?,?,?,?,?,?,?,'pending',?,?)`).run(input.email.id, JSON.stringify(input.email),
      JSON.stringify(input.classification), JSON.stringify(input.draft), input.promptVersion,
      input.modelVersion, input.requestId ?? null, now, now);
    return this.get(input.email.id)!;
  }

  get(id: string): Interaction | null {
    const row = this.db.prepare("SELECT * FROM interactions WHERE id=?").get(id) as RawInteraction | undefined;
    return row ? fromRow(row) : null;
  }

  getByEmailId(emailId: string): Interaction | null { return this.get(emailId); }

  list(): Interaction[] {
    const rows = this.db.prepare("SELECT * FROM interactions ORDER BY updated_at DESC, id").all() as unknown as RawInteraction[];
    return rows.map(fromRow);
  }

  history(id: string): FeedbackEvent[] {
    return this.db.prepare(`SELECT id,action,before_json,after_json,correction_reason,created_at
      FROM audit_events WHERE interaction_id=? ORDER BY id`).all(id).map((row) => {
      const item = row as { id: number; action: string; before_json: string | null; after_json: string | null;
        correction_reason: string | null; created_at: string };
      return { id: item.id, action: item.action, before: parseJson(item.before_json), after: parseJson(item.after_json),
        correctionReason: item.correction_reason, createdAt: item.created_at };
    });
  }

  applyAction(input: ActionInput): Interaction {
    this.db.exec("BEGIN IMMEDIATE");
    try {
      const duplicate = this.db.prepare("SELECT interaction_id FROM audit_events WHERE request_id=?").get(input.requestId) as { interaction_id: string } | undefined;
      if (duplicate) {
        if (duplicate.interaction_id !== input.interactionId) throw new Error("Idempotency key was already used for another interaction");
        const current = this.get(duplicate.interaction_id);
        if (!current) throw new Error("Idempotent action points to a missing interaction");
        this.db.exec("COMMIT");
        return current;
      }
      const current = this.get(input.interactionId);
      if (!current) throw new Error("Interaction not found");
      const before = serializeForAudit(current);
      const now = new Date().toISOString();
      let outcome: Outcome;
      let finalReply: string | null = null;
      let humanReply: string | null = null;
      let reason = input.correctionReason?.trim() || null;
      let unchanged = false;
      let draftFinalSimilarity = 1;
      switch (input.action) {
        case "approve":
          outcome = "approved";
          finalReply = current.draft.reply;
          unchanged = sameReply(current.draft.reply, finalReply) && !current.draft.requires_human;
          break;
        case "edit_send":
          if (!input.finalReply?.trim() || !reason) throw new Error("An edited reply and correction reason are required");
          outcome = "edited_sent";
          finalReply = input.finalReply.trim();
          humanReply = finalReply;
          draftFinalSimilarity = normalizedSimilarity(current.draft.reply, finalReply);
          unchanged = false;
          break;
        case "reject_write_own":
          if (!input.finalReply?.trim() || !reason) throw new Error("A replacement reply and correction reason are required");
          outcome = "rejected";
          finalReply = input.finalReply.trim();
          humanReply = finalReply;
          draftFinalSimilarity = normalizedSimilarity(current.draft.reply, finalReply);
          unchanged = false;
          break;
        case "escalate":
          outcome = "escalated";
          unchanged = false;
          break;
      }
      this.db.prepare(`UPDATE interactions SET human_edited_reply=?,final_sent_reply=?,outcome=?,updated_at=? WHERE id=?`)
        .run(humanReply, finalReply, outcome, now, input.interactionId);
      this.db.prepare("UPDATE interactions SET correction_reason=? WHERE id=?").run(reason, input.interactionId);
      const state = this.recordAutonomyOutcome(current.classification.category, current.classification.risk,
        current.email, outcome, unchanged);
      const afterInteraction = this.get(input.interactionId)!;
      this.db.prepare(`INSERT INTO audit_events(interaction_id,request_id,action,before_json,after_json,correction_reason,reviewer,created_at)
        VALUES(?,?,?,?,?,?,?,?)`).run(input.interactionId, input.requestId, input.action,
        JSON.stringify(before), JSON.stringify({ interaction: serializeForAudit(afterInteraction), autonomy: state, draftFinalSimilarity }),
        reason, input.reviewer, now);
      this.db.exec("COMMIT");
      return afterInteraction;
    } catch (error) {
      this.db.exec("ROLLBACK");
      throw error;
    }
  }

  recordFailedCheck(interactionId: string, requestId: string, reason: string): void {
    this.db.exec("BEGIN IMMEDIATE");
    try {
      const current = this.get(interactionId);
      if (!current) throw new Error("Interaction not found");
      if (this.db.prepare("SELECT 1 FROM audit_events WHERE request_id=?").get(requestId)) {
        this.db.exec("COMMIT"); return;
      }
      const now = new Date().toISOString();
      const state = this.recordAutonomyOutcome(current.classification.category, current.classification.risk,
        current.email, "failed_check", false);
      this.db.prepare(`INSERT INTO audit_events(interaction_id,request_id,action,before_json,after_json,correction_reason,reviewer,created_at)
        VALUES(?,?, 'failed_check', ?, ?, ?, 'system', ?)`)
        .run(interactionId, requestId, JSON.stringify(serializeForAudit(current)), JSON.stringify({ autonomy: state }), reason, now);
      this.db.exec("COMMIT");
    } catch (error) { this.db.exec("ROLLBACK"); throw error; }
  }

  recordDraftFailure(emailId: string, reason: string, category?: EmailCategory): void {
    const now = new Date().toISOString();
    const before = category ? { [category]: this.getAutonomyState(category) } : this.autonomyStates();
    this.db.exec("BEGIN IMMEDIATE");
    try {
      if (category) this.db.prepare("UPDATE autonomy_state SET consecutive_unchanged=0, enabled=0 WHERE category=?").run(category);
      else this.db.prepare("UPDATE autonomy_state SET consecutive_unchanged=0, enabled=0").run();
      this.db.prepare(`INSERT INTO system_audit(action,before_value,after_value,actor,created_at)
        VALUES('failed_draft_check',?,?, 'system', ?)`)
        .run(JSON.stringify(before), JSON.stringify({ emailId, category: category ?? null,
          reason: reason.slice(0, 500), reset: true }), now);
      this.db.exec("COMMIT");
    } catch (error) { this.db.exec("ROLLBACK"); throw error; }
  }

  tryAutoSend(interactionId: string): Interaction {
    this.db.exec("BEGIN IMMEDIATE");
    try {
      const current = this.get(interactionId);
      if (!current) throw new Error("Interaction not found");
      const requestId = `auto-send:${interactionId}`;
      if (this.db.prepare("SELECT 1 FROM audit_events WHERE request_id=?").get(requestId)) {
        this.db.exec("COMMIT"); return current;
      }
      const before = serializeForAudit(current);
      const state = this.getAutonomyState(current.classification.category);
      const blocked = !state.enabled || !isAutonomySafe(current.classification.category, current.classification.risk, current.email)
        || current.draft.requires_human || current.outcome !== "pending";
      const now = new Date().toISOString();
      if (blocked) {
        this.db.prepare(`INSERT INTO audit_events(interaction_id,request_id,action,before_json,after_json,reviewer,created_at)
          VALUES(?,?,'auto_send_blocked',?,?,'system',?)`).run(interactionId, requestId,
          JSON.stringify(before), JSON.stringify({ reason: "not_eligible", autonomy: state }), now);
        this.db.exec("COMMIT"); return current;
      }
      this.db.prepare("UPDATE interactions SET final_sent_reply=?, outcome='auto_sent', updated_at=? WHERE id=?")
        .run(current.draft.reply, now, interactionId);
      const after = this.get(interactionId)!;
      this.db.prepare(`INSERT INTO audit_events(interaction_id,request_id,action,before_json,after_json,reviewer,created_at)
        VALUES(?,?,'auto_sent_simulated',?,?,'system',?)`).run(interactionId, requestId,
        JSON.stringify(before), JSON.stringify(serializeForAudit(after)), now);
      this.db.exec("COMMIT");
      return after;
    } catch (error) { this.db.exec("ROLLBACK"); throw error; }
  }

  autonomyStates(): AutonomyState[] {
    const categories = this.db.prepare("SELECT category FROM autonomy_state ORDER BY category").all() as { category: EmailCategory }[];
    return categories.map(({ category }) => this.getAutonomyState(category));
  }

  getAutonomyState(category: EmailCategory): AutonomyState {
    const row = this.db.prepare(`SELECT consecutive_unchanged,enabled FROM autonomy_state WHERE category=?`)
      .get(category) as { consecutive_unchanged: number; enabled: number } | undefined;
    const events = this.db.prepare(`SELECT was_edit FROM autonomy_events WHERE category=? ORDER BY id DESC LIMIT ?`)
      .all(category, this.windowSize) as { was_edit: number }[];
    const edits = events.filter((event) => event.was_edit === 1).length;
    return { category, consecutiveUnchanged: row?.consecutive_unchanged ?? 0,
      enabled: row?.enabled === 1, editRate: events.length === 0 ? 0 : edits / events.length, windowCount: events.length };
  }

  promptVersion(): string {
    const row = this.db.prepare("SELECT value FROM settings WHERE key='active_draft_prompt'").get() as { value: string } | undefined;
    return row?.value ?? "v1";
  }

  setPromptVersion(version: "v1" | "v2", reviewer = "system"): void {
    const before = this.promptVersion();
    this.db.prepare(`INSERT INTO settings(key,value) VALUES('active_draft_prompt',?)
      ON CONFLICT(key) DO UPDATE SET value=excluded.value`).run(version);
    const now = new Date().toISOString();
    this.db.prepare(`INSERT INTO system_audit(action,before_value,after_value,actor,created_at) VALUES('prompt_version_change',?,?,?,?)`)
      .run(before, version, reviewer, now);
  }

  interactionForEdit(emailId: string): Interaction | null { return this.get(emailId); }

  editedOutcomes(): Array<{ emailId: string; draft: Draft; finalReply: string; reason: string | null; createdAt: string }> {
    const rows = this.db.prepare(`SELECT id,draft_json,final_sent_reply,correction_reason,updated_at
      FROM interactions WHERE outcome IN ('edited_sent','rejected') AND final_sent_reply IS NOT NULL ORDER BY updated_at`).all() as Array<{
        id: string; draft_json: string; final_sent_reply: string; correction_reason: string | null; updated_at: string }>;
    return rows.map((row) => ({ emailId: row.id, draft: draftSchema.parse(JSON.parse(row.draft_json)),
      finalReply: row.final_sent_reply, reason: row.correction_reason, createdAt: row.updated_at }));
  }

  editRatesFor(emailIds: string[]): Map<string, number | null> {
    const result = new Map<string, number | null>();
    for (const emailId of emailIds) {
      const row = this.db.prepare(`SELECT outcome FROM interactions WHERE id=?`).get(emailId) as { outcome: Outcome } | undefined;
      result.set(emailId, !row || row.outcome === "pending" || row.outcome === "escalated" ? null
        : row.outcome === "edited_sent" || row.outcome === "rejected" ? 1 : 0);
    }
    return result;
  }

  private recordAutonomyOutcome(category: EmailCategory, risk: Risk, email: EmailRecord,
    outcome: string, unchanged: boolean): AutonomyState {
    const current = this.getAutonomyState(category);
    const isApproval = outcome === "approved" && unchanged;
    const safe = isAutonomySafe(category, risk, email);
    const consecutive = isApproval && safe ? current.consecutiveUnchanged + 1 : 0;
    const now = new Date().toISOString();
    const wasEdit = outcome === "edited_sent" || outcome === "rejected" ? 1 : 0;
    this.db.prepare("INSERT INTO autonomy_events(category,was_edit,created_at) VALUES(?,?,?)").run(category, wasEdit, now);
    const events = this.db.prepare("SELECT was_edit FROM autonomy_events WHERE category=? ORDER BY id DESC LIMIT ?")
      .all(category, this.windowSize) as { was_edit: number }[];
    const rate = events.length === 0 ? 0 : events.filter((event) => event.was_edit === 1).length / events.length;
    const thresholdTripped = rate > this.editThreshold;
    const enabled = safe && consecutive >= 20 && !thresholdTripped && outcome !== "edited_sent"
      && outcome !== "rejected" && outcome !== "escalated" && outcome !== "failed_check";
    this.db.prepare(`INSERT INTO autonomy_state(category,consecutive_unchanged,enabled) VALUES(?,?,?)
      ON CONFLICT(category) DO UPDATE SET consecutive_unchanged=excluded.consecutive_unchanged, enabled=excluded.enabled`)
      .run(category, consecutive, enabled ? 1 : 0);
    this.db.prepare(`DELETE FROM autonomy_events WHERE category=? AND id NOT IN
      (SELECT id FROM autonomy_events WHERE category=? ORDER BY id DESC LIMIT ?)`)
      .run(category, category, this.windowSize);
    return this.getAutonomyState(category);
  }

  private initialize(): void {
    this.db.exec(`CREATE TABLE IF NOT EXISTS interactions (
      id TEXT PRIMARY KEY, email_json TEXT NOT NULL, classification_json TEXT NOT NULL, draft_json TEXT NOT NULL,
      human_edited_reply TEXT, final_sent_reply TEXT, correction_reason TEXT, prompt_version TEXT NOT NULL, model_version TEXT NOT NULL,
      outcome TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, request_id TEXT);
      CREATE TABLE IF NOT EXISTS audit_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, interaction_id TEXT NOT NULL REFERENCES interactions(id),
        request_id TEXT NOT NULL UNIQUE, action TEXT NOT NULL, before_json TEXT, after_json TEXT,
        correction_reason TEXT, reviewer TEXT NOT NULL, created_at TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS autonomy_state (
        category TEXT PRIMARY KEY, consecutive_unchanged INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL DEFAULT 0);
      CREATE TABLE IF NOT EXISTS autonomy_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT NOT NULL, was_edit INTEGER NOT NULL, created_at TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS system_audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL, before_value TEXT, after_value TEXT,
        actor TEXT NOT NULL, created_at TEXT NOT NULL);`);
    const columns = this.db.prepare("PRAGMA table_info(interactions)").all() as Array<{ name: string }>;
    if (!columns.some((column) => column.name === "request_id")) this.db.exec("ALTER TABLE interactions ADD COLUMN request_id TEXT");
  }
}

function fromRow(row: RawInteraction): Interaction {
  return { id: row.id, email: emailRecordSchema.parse(JSON.parse(row.email_json)),
    classification: storedClassificationSchema.parse(JSON.parse(row.classification_json)),
    draft: draftSchema.parse(JSON.parse(row.draft_json)), humanEditedReply: row.human_edited_reply,
    finalSentReply: row.final_sent_reply, promptVersion: row.prompt_version, modelVersion: row.model_version,
    requestId: row.request_id, outcome: row.outcome, createdAt: row.created_at, updatedAt: row.updated_at };
}

function parseJson(value: string | null): unknown { return value ? JSON.parse(value) as unknown : null; }
function serializeForAudit(interaction: Interaction): unknown {
  return { id: interaction.id, emailId: interaction.email.id, category: interaction.classification.category,
    draft: interaction.draft, humanEditedReply: interaction.humanEditedReply,
    finalSentReply: interaction.finalSentReply, outcome: interaction.outcome,
    promptVersion: interaction.promptVersion, modelVersion: interaction.modelVersion,
    requestId: interaction.requestId };
}

export function normalizedSimilarity(left: string, right: string): number {
  const normalize = (value: string): string[] => value.toLowerCase().normalize("NFKC")
    .replace(/[^\p{L}\p{N}\s]/gu, " ").split(/\s+/).filter(Boolean);
  const a = normalize(left);
  const b = normalize(right);
  if (a.length === 0 && b.length === 0) return 1;
  const counts = new Map<string, number>();
  for (const token of a) counts.set(token, (counts.get(token) ?? 0) + 1);
  let common = 0;
  for (const token of b) {
    const remaining = counts.get(token) ?? 0;
    if (remaining > 0) { common += 1; counts.set(token, remaining - 1); }
  }
  return (2 * common) / (a.length + b.length);
}

function sameReply(left: string, right: string): boolean {
  return left.replace(/\r\n/g, "\n").trim() === right.replace(/\r\n/g, "\n").trim();
}

export function isAutonomySafe(category: EmailCategory, risk: Risk, email: EmailRecord): boolean {
  return !blockedCategories.has(category) && risk !== "high" && !alwaysGuardedContent.test(`${email.subject}\n${email.body}`);
}

function parseFraction(raw: string | undefined, fallback: number): number {
  if (raw === undefined) return fallback;
  const value = Number(raw);
  if (!Number.isFinite(value) || value < 0 || value > 1) throw new Error("AUTONOMY_EDIT_RATE_THRESHOLD must be between 0 and 1");
  return value;
}

function parsePositiveInteger(raw: string | undefined, fallback: number): number {
  if (raw === undefined) return fallback;
  const value = Number(raw);
  if (!Number.isInteger(value) || value < 1) throw new Error("AUTONOMY_EDIT_WINDOW must be a positive integer");
  return value;
}

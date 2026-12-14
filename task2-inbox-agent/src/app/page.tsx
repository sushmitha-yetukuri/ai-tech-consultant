"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

interface EmailItem { id: string; from: string; subject: string; body: string }
interface PublicInteraction {
  id: string; email: EmailItem; classification: { category: string; urgency: string; risk: string; rationale: string };
  draft: { category: string; summary: string; reply: string; sources: Array<{ title: string; url: string; snippet: string }>;
    risk: string; requires_human: boolean; followup_date?: string };
  humanEditedReply: string | null; finalSentReply: string | null; promptVersion: string; modelVersion: string;
  outcome: string; requestId: string | null; createdAt: string; updatedAt: string;
}
interface FeedbackEvent { id: number; action: string; correctionReason: string | null; createdAt: string; after: { draftFinalSimilarity?: number } | null }
interface Detail { interaction: PublicInteraction; history: FeedbackEvent[]; autonomy: { category: string; consecutiveUnchanged: number; enabled: boolean; editRate: number; windowCount: number } }
interface ReviewState { activePromptVersion: string; autonomy: Array<{ category: string; consecutiveUnchanged: number; enabled: boolean; editRate: number; windowCount: number }> }

export default function Home() {
  const [emails, setEmails] = useState<EmailItem[]>([]);
  const [knownInteractions, setKnownInteractions] = useState<Map<string, PublicInteraction>>(new Map());
  const [detail, setDetail] = useState<Detail | null>(null);
  const [selectedEmail, setSelectedEmail] = useState<EmailItem | null>(null);
  const [reply, setReply] = useState("");
  const [reason, setReason] = useState("");
  const [reviewer, setReviewer] = useState("");
  const [reviewState, setReviewState] = useState<ReviewState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const retryKeys = useRef(new Map<string, string>());

  const refresh = useCallback(async () => {
    const [emailResponse, interactionResponse, stateResponse] = await Promise.all([
      fetch("/api/emails"), fetch("/api/interactions"), fetch("/api/learning/state"),
    ]);
    if (!emailResponse.ok || !interactionResponse.ok || !stateResponse.ok) throw new Error("Could not load the review workspace.");
    const nextEmails = await emailResponse.json() as EmailItem[];
    const interactions = await interactionResponse.json() as PublicInteraction[];
    setEmails(nextEmails);
    setKnownInteractions(new Map(interactions.map((item) => [item.email.id, item])));
    setReviewState(await stateResponse.json() as ReviewState);
  }, []);

  useEffect(() => { void refresh().catch((cause: unknown) => setError(cause instanceof Error ? cause.message : "Load failed")); }, [refresh]);

  const selectEmail = async (email: EmailItem) => {
    setSelectedEmail(email);
    setError(null);
    const prior = knownInteractions.get(email.id);
    if (!prior) { setDetail(null); setReply(""); setReason(""); return; }
    const response = await fetch(`/api/interactions/${encodeURIComponent(prior.id)}`);
    if (!response.ok) { setError("Could not load feedback history."); return; }
    const loaded = await response.json() as Detail;
    setDetail(loaded);
    setReply(loaded.interaction.draft.reply);
    setReason("");
  };

  const prepareDraft = async () => {
    if (!selectedEmail) return;
    setBusy(true); setError(null);
    try {
      const response = await fetch(`/api/draft/${encodeURIComponent(selectedEmail.id)}`, { method: "POST" });
      const body = await response.json() as { interaction?: PublicInteraction; status?: string; message?: string; error?: string };
      if (!response.ok) throw new Error(body.message ?? body.error ?? "Draft generation failed.");
      if (!body.interaction) throw new Error("No draft interaction was returned.");
      setDetail({ interaction: body.interaction, history: [], autonomy: { category: body.interaction.classification.category,
        consecutiveUnchanged: 0, enabled: false, editRate: 0, windowCount: 0 } });
      setReply(body.interaction.draft.reply);
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Draft generation failed."); }
    finally { setBusy(false); }
  };

  const performAction = async (action: "approve" | "edit_send" | "reject_write_own" | "escalate") => {
    if (!detail || !reviewer.trim() || reviewer.trim().length > 120) { setError("Enter a reviewer name of at most 120 characters before recording a decision."); return; }
    if ((action === "edit_send" || action === "reject_write_own") && !reason.trim()) {
      setError("Add a correction reason for this change."); return;
    }
    setBusy(true); setError(null);
    const payload = { action, ...(action === "edit_send" || action === "reject_write_own" ? { finalReply: reply } : {}),
      ...(reason.trim() ? { correctionReason: reason.trim() } : {}) };
    const key = `${detail.interaction.id}:${action}:${JSON.stringify(payload)}`;
    const requestId = retryKeys.current.get(key) ?? crypto.randomUUID();
    retryKeys.current.set(key, requestId);
    try {
      const response = await fetch(`/api/interactions/${encodeURIComponent(detail.interaction.id)}/actions`, {
        method: "POST", headers: { "content-type": "application/json", "idempotency-key": requestId, "x-reviewer": reviewer.trim() },
        body: JSON.stringify(payload),
      });
      const body = await response.json() as Detail & { error?: string };
      if (!response.ok) throw new Error(body.error ?? "Could not record the review action.");
      retryKeys.current.delete(key);
      setDetail(body);
      setKnownInteractions((previous) => new Map(previous).set(body.interaction.email.id, body.interaction));
      setReason("");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Review action failed."); }
    finally { setBusy(false); }
  };

  const rollback = async () => {
    if (!reviewer.trim() || reviewer.trim().length > 120) { setError("Enter a reviewer name of at most 120 characters before rolling back a prompt."); return; }
    setBusy(true); setError(null);
    try {
      const response = await fetch("/api/learning/rollback", { method: "POST", headers: { "x-reviewer": reviewer.trim() } });
      const result = await response.json() as { error?: string };
      if (!response.ok) throw new Error(result.error ?? "Prompt rollback failed.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Prompt rollback failed."); }
    finally { setBusy(false); }
  };

  const interactionCount = knownInteractions.size;
  const selectedAutonomy = useMemo(() => detail?.autonomy ?? null, [detail]);

  return <main className="shell">
    <header className="topbar">
      <div><p className="eyebrow">AI TECH CONSULTANT · TASK 2</p><h1>Inbox review</h1>
        <p className="subtle">Review every generated reply against its evidence before simulated sending.</p></div>
      <div className="reviewer"><label htmlFor="reviewer">Reviewer name</label><input id="reviewer" value={reviewer}
        onChange={(event) => setReviewer(event.target.value)} placeholder="Name" /></div>
    </header>
    <section className="learning-banner">
      <div><strong>Draft prompt: {reviewState?.activePromptVersion ?? "loading"}</strong>
        <span>{interactionCount} reviewed interactions stored in SQLite. Sends are simulated.</span></div>
      <button className="secondary" onClick={() => void rollback()} disabled={busy}>Rollback prompt to v1</button>
    </section>
    {error && <div className="error" role="alert">{error}</div>}
    <div className="workspace">
      <aside className="email-list" aria-label="Email list">
        <div className="list-heading"><h2>Emails</h2><span>{emails.length}</span></div>
        {emails.map((email) => {
          const existing = knownInteractions.get(email.id);
          return <button key={email.id} className={`email-row ${selectedEmail?.id === email.id ? "selected" : ""}`}
            onClick={() => void selectEmail(email)}>
            <span className="row-top"><strong>{email.from}</strong><span>{existing?.outcome ?? "new"}</span></span>
            <span className="row-subject">{email.subject}</span>
          </button>;
        })}
      </aside>
      <section className="review-panel" aria-label="Selected email review">
        {!selectedEmail && <div className="empty"><h2>Select an email</h2><p>Choose a message to prepare a draft or review its history.</p></div>}
        {selectedEmail && <>
          <div className="email-content"><p className="eyebrow">{selectedEmail.from}</p><h2>{selectedEmail.subject}</h2><p>{selectedEmail.body}</p></div>
          {!detail && <button className="primary" onClick={() => void prepareDraft()} disabled={busy}>Prepare draft</button>}
          {detail && <>
            <div className="classification"><span>Category: <b>{detail.interaction.classification.category}</b></span>
              <span>Urgency: <b>{detail.interaction.classification.urgency}</b></span>
              <span>Risk: <b>{detail.interaction.classification.risk}</b></span>
              <span>Request ID: <b>{detail.interaction.requestId ?? "unavailable"}</b></span>
              <span>Outcome: <b>{detail.interaction.outcome}</b></span></div>
            <p className="summary">{detail.interaction.draft.summary}</p>
            <h3>Evidence</h3>
            {detail.interaction.draft.sources.length === 0 ? <p className="subtle">No source evidence attached.</p> :
              <ul className="sources">{detail.interaction.draft.sources.map((source) => <li key={source.url}>
                <a href={source.url} target="_blank" rel="noreferrer">{source.title}</a><p>{source.snippet}</p>
              </li>)}</ul>}
            <label className="field-label" htmlFor="reply">Draft or final reply</label>
            <textarea id="reply" value={reply} onChange={(event) => setReply(event.target.value)} rows={7} />
            <label className="field-label" htmlFor="reason">Correction reason</label>
            <input id="reason" value={reason} onChange={(event) => setReason(event.target.value)}
              placeholder="Why did you edit or reject this draft?" />
            <div className="actions">
              <button className="primary" disabled={busy || !reviewer.trim()} onClick={() => void performAction("approve")}>Approve</button>
              <button disabled={busy || !reviewer.trim()} onClick={() => void performAction("edit_send")}>Edit + send</button>
              <button disabled={busy || !reviewer.trim()} onClick={() => void performAction("reject_write_own")}>Reject + write own</button>
              <button className="secondary" disabled={busy || !reviewer.trim()} onClick={() => void performAction("escalate")}>Escalate</button>
            </div>
            <section className="autonomy"><h3>Autonomy: {selectedAutonomy?.enabled ? "unlocked" : "locked"}</h3>
              <p>{selectedAutonomy?.consecutiveUnchanged ?? 0} consecutive unchanged approvals · edit rate {selectedAutonomy?.windowCount ? `${(selectedAutonomy.editRate * 100).toFixed(0)}%` : "no reviewed window yet"}</p>
            </section>
            {detail.interaction.finalSentReply && <section className="final-reply"><h3>Simulated final reply</h3><p>{detail.interaction.finalSentReply}</p></section>}
            {detail.interaction.humanEditedReply && <section className="final-reply"><h3>Human edited reply</h3><p>{detail.interaction.humanEditedReply}</p></section>}
            <section className="history"><h3>Feedback history</h3>
              {detail.history.length === 0 ? <p className="subtle">No review decisions yet.</p> : <ol>{detail.history.map((event) =>
                <li key={event.id}><b>{event.action}</b><time>{new Date(event.createdAt).toLocaleString()}</time>
                  {event.correctionReason && <p>{event.correctionReason}</p>}
                  {typeof event.after?.draftFinalSimilarity === "number" && <p>Draft/final token similarity: {event.after.draftFinalSimilarity.toFixed(2)}</p>}</li>)}</ol>}
            </section>
          </>}
        </>}
      </section>
    </div>
  </main>;
}

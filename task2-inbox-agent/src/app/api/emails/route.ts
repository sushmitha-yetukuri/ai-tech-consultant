import { loadEmails } from "../../../email/load.js";
import { jsonResponse } from "../view.js";

export const runtime = "nodejs";

export async function GET() {
  const emails = await loadEmails();
  return jsonResponse(emails.map(({ id, from, subject, body }) => ({ id, from, subject, body })));
}

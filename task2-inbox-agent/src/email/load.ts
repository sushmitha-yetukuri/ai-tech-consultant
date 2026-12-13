import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { emailRecordsSchema, type EmailRecord } from "./schema.js";

const defaultDataPath = fileURLToPath(new URL("../../data/emails.json", import.meta.url));

export async function loadEmails(path = defaultDataPath): Promise<EmailRecord[]> {
  const parsed: unknown = JSON.parse(await readFile(path, "utf8"));
  return emailRecordsSchema.parse(parsed);
}

export async function loadEmail(id: string, path?: string): Promise<EmailRecord> {
  const email = (await loadEmails(path)).find((item) => item.id === id);
  if (!email) throw new Error(`Email not found: ${id}`);
  return email;
}

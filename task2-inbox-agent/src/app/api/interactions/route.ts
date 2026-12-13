import { InteractionStore } from "../../../feedback/store.js";
import { interactionForClient, jsonResponse } from "../view.js";

export const runtime = "nodejs";

export async function GET() {
  const store = new InteractionStore();
  try { return jsonResponse(store.list().map(interactionForClient)); }
  finally { store.close(); }
}

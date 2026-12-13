import { InteractionStore } from "../../../../feedback/store.js";
import { jsonResponse } from "../../view.js";

export const runtime = "nodejs";

export async function GET() {
  const store = new InteractionStore();
  try { return jsonResponse({ activePromptVersion: store.promptVersion(), autonomy: store.autonomyStates() }); }
  finally { store.close(); }
}

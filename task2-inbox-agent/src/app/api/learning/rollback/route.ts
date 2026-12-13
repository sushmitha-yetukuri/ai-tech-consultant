import { InteractionStore } from "../../../../feedback/store.js";
import { jsonResponse } from "../../view.js";

export const runtime = "nodejs";

export async function POST(request: Request) {
  const reviewer = request.headers.get("x-reviewer")?.trim();
  if (!reviewer || reviewer.length > 120) return jsonResponse({ error: "x-reviewer must contain a name of at most 120 characters" }, { status: 400 });
  const store = new InteractionStore();
  try {
    store.setPromptVersion("v1", reviewer);
    return jsonResponse({ activePromptVersion: store.promptVersion() });
  } finally { store.close(); }
}

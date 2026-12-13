import { InteractionStore } from "../../../../feedback/store.js";
import { interactionForClient, jsonResponse } from "../../view.js";

export const runtime = "nodejs";

export async function GET(_request: Request, context: { params: Promise<{ id: string }> }) {
  const { id } = await context.params;
  const store = new InteractionStore();
  try {
    const interaction = store.get(id);
    if (!interaction) return jsonResponse({ error: "Interaction not found" }, { status: 404 });
    return jsonResponse({ interaction: interactionForClient(interaction),
      history: store.history(id), autonomy: store.getAutonomyState(interaction.classification.category) });
  } finally { store.close(); }
}

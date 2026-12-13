import { BrainHttpClient } from "../knowledge-client/client.js";
import { ClaudeClassifier } from "../email/classifier.js";
import { loadEmail } from "../email/load.js";
import { ClaudeDrafter } from "./drafter.js";
import { DraftPipeline } from "./pipeline.js";
import { draftResultSchema } from "./schemas.js";

const id = process.argv[2];
if (!id) {
  console.error("Usage: npm run draft -- <email-id>");
  process.exitCode = 2;
} else {
  try {
    const email = await loadEmail(id);
    const fastModel = process.env.MODEL_FAST;
    const strongModel = process.env.MODEL_STRONG;
    if (!fastModel || !strongModel) throw new Error("Set MODEL_FAST and MODEL_STRONG in the environment.");
    const pipeline = new DraftPipeline(new BrainHttpClient(), new ClaudeClassifier(fastModel), new ClaudeDrafter(strongModel));
    const result = draftResultSchema.parse(await pipeline.run(email));
    console.log(JSON.stringify(result, null, 2));
    if (result.status === "brain_unavailable") process.exitCode = 1;
  } catch (error) {
    console.error(error instanceof Error ? error.message : "Draft failed");
    process.exitCode = 1;
  }
}

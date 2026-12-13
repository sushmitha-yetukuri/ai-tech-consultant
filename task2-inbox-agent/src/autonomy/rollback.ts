import { InteractionStore } from "../feedback/store.js";

const store = new InteractionStore();
try {
  store.setPromptVersion("v1", process.env.LEARNING_REVIEWER ?? "cli-reviewer");
  console.log("Active draft prompt set to v1");
} finally { store.close(); }

from __future__ import annotations
from app.core.llm import StructuredLLM
from app.core.schemas import ScopeAgentInput, ScopeAgentOutput, ScopePlan, ScopeTask

class ScopeAgent:
    def __init__(self, llm: StructuredLLM, model: str) -> None:
        self.llm, self.model = llm, model
    async def run(self, payload: ScopeAgentInput) -> ScopePlan:
        known = {r.id for r in payload.project.requirements}
        def validate(output: ScopeAgentOutput) -> None:
            if any(not set(t.requirement_ids) <= known for t in output.tasks):
                raise ValueError("Scope references unknown requirement")
        result = await self.llm.generate(prompt_name="scope", payload=payload.model_dump(mode="json"), output_model=ScopeAgentOutput, model=self.model, validate=validate)
        tasks = [ScopeTask(task_id=f"TASK-{i:03d}", **task.model_dump()) for i, task in enumerate(result.tasks, 1)]
        ids = {t.task_id for t in tasks}
        if any(not set(t.dependencies) <= ids for t in tasks): raise ValueError("Unknown task dependency")
        return ScopePlan(summary=result.summary, tasks=tasks, assumptions=result.assumptions, out_of_scope=result.out_of_scope, open_questions=result.open_questions)

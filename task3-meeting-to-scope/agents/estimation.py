from __future__ import annotations
from decimal import Decimal
from app.core.llm import StructuredLLM
from app.core.schemas import EstimationAgentOutput, EstimationInput, EstimationPlan, EstimateSummary

class EstimationAgent:
    def __init__(self, llm: StructuredLLM, model: str) -> None: self.llm, self.model = llm, model
    async def run(self, payload: EstimationInput) -> EstimationPlan:
        expected = {t.task_id for t in payload.scope.tasks}
        def validate(output: EstimationAgentOutput) -> None:
            ids = [t.task_id for t in output.tasks]
            if set(ids) != expected or len(ids) != len(expected): raise ValueError("Estimate every task exactly once")
        result = await self.llm.generate(prompt_name="estimation", payload=payload.model_dump(mode="json"), output_model=EstimationAgentOutput, model=self.model, validate=validate)
        low = sum((t.hours_low for t in result.tasks), Decimal(0)); likely = sum((t.hours_likely for t in result.tasks), Decimal(0)); high = sum((t.hours_high for t in result.tasks), Decimal(0)); rate = payload.hourly_rate
        summary = EstimateSummary(currency=payload.currency, hourly_rate=rate, hours_low=low, hours_likely=likely, hours_high=high, cost_low=low*rate, cost_likely=likely*rate, cost_high=high*rate)
        return EstimationPlan(tasks=result.tasks, shared_assumptions=result.shared_assumptions, summary=summary)

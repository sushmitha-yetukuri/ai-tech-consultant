from __future__ import annotations
import re
from typing import Any
from decimal import Decimal
from app.core.schemas import (EstimationPlan, PipelineOutput, ProjectScope, RequirementStatus,
                              EstimateSummary)
from .models import DiffItem, ScopeChangeReport

_WORDS = re.compile(r"[a-z0-9]+")

def _tokens(text: str) -> set[str]:
    return set(_WORDS.findall(text.lower()))

def _similarity(left: str, right: str) -> float:
    a, b = _tokens(left), _tokens(right)
    return len(a & b) / len(a | b) if a or b else 1.0

def compare_scopes(project_id: str, baseline_version: dict[str, Any], baseline: ProjectScope,
                   revised: ProjectScope, *, similarity_threshold: float = 0.45) -> ScopeChangeReport:
    old = {r.id: r for r in baseline.requirements}
    new = {r.id: r for r in revised.requirements}
    changes: list[DiffItem] = []
    paired_old: set[str] = set()
    paired_new: set[str] = set()
    # Stable source-derived IDs identify exact unchanged source evidence first.
    for rid in old.keys() & new.keys():
        before, after = old[rid], new[rid]
        paired_old.add(rid); paired_new.add(rid)
        if before.model_dump(exclude={"id"}) != after.model_dump(exclude={"id"}):
            changes.append(DiffItem(change="modified", requirement_id=rid,
                description=after.description, previous_description=before.description,
                reason="Stable requirement ID matched; requirement content changed."))
    # Semantically pair changed descriptions whose source IDs changed.
    candidates = sorted(((_similarity(o.description, n.description), oid, nid)
                         for oid, o in old.items() if oid not in paired_old
                         for nid, n in new.items() if nid not in paired_new), reverse=True)
    for score, oid, nid in candidates:
        if score < similarity_threshold or oid in paired_old or nid in paired_new:
            continue
        paired_old.add(oid); paired_new.add(nid)
        changes.append(DiffItem(change="modified", requirement_id=nid,
            description=new[nid].description, previous_description=old[oid].description,
            reason=f"Semantic match (token Jaccard {score:.2f}); source identity changed."))
    for nid, req in new.items():
        if nid not in paired_new:
            changes.append(DiffItem(change="added", requirement_id=nid,
                description=req.description, reason="No baseline requirement matched."))
    for oid, req in old.items():
        if oid not in paired_old:
            changes.append(DiffItem(change="removed", requirement_id=oid,
                description=req.description, reason="No revised requirement matched."))
    questions = [q for q in revised.questions if q not in baseline.questions]
    questions.extend(r.description for r in revised.requirements
                     if r.status == RequirementStatus.DISPUTED and r.description not in questions)
    extras = [q.quote for req in revised.requirements for q in req.sources
              if req.id not in paired_new and req.status == RequirementStatus.UNCLEAR]
    return ScopeChangeReport(project_id=project_id,
        baseline_version_id=str(baseline_version["id"]), changes=changes,
        unresolved_conflicts=questions, out_of_scope_quote_extras=extras,
        baseline_scope=baseline, revised_scope=revised)

def reconcile_incremental_estimates(baseline: PipelineOutput, revised: PipelineOutput,
                                    report: ScopeChangeReport) -> PipelineOutput:
    """Keep baseline estimates on unchanged tasks and use draft estimates on changed tasks."""
    changed_ids = {item.requirement_id for item in report.changes}
    old_estimates = {item.task_id: item for item in baseline.estimates.tasks}
    revised_estimates = {item.task_id: item for item in revised.estimates.tasks}
    old_by_requirements = {frozenset(task.requirement_ids): task for task in baseline.scope.tasks}
    chosen = []
    affected: list[str] = []
    for task in revised.scope.tasks:
        previous_task = old_by_requirements.get(frozenset(task.requirement_ids))
        unchanged = not changed_ids.intersection(task.requirement_ids) and previous_task is not None
        prior = old_estimates.get(previous_task.task_id) if previous_task else None
        if unchanged and prior is not None:
            chosen.append(prior.model_copy(update={"task_id": task.task_id}))
        else:
            affected.append(task.task_id)
            chosen.append(revised_estimates[task.task_id])
    report.affected_task_ids = affected
    rate = revised.estimates.summary.hourly_rate
    low = sum((item.hours_low for item in chosen), Decimal(0))
    likely = sum((item.hours_likely for item in chosen), Decimal(0))
    high = sum((item.hours_high for item in chosen), Decimal(0))
    summary = EstimateSummary(currency=revised.estimates.summary.currency, hourly_rate=rate,
        hours_low=low, hours_likely=likely, hours_high=high, cost_low=low*rate,
        cost_likely=likely*rate, cost_high=high*rate)
    estimates = EstimationPlan(tasks=chosen, shared_assumptions=revised.estimates.shared_assumptions,
        summary=summary)
    proposal = revised.proposal.model_copy(update={"estimate": summary})
    return revised.model_copy(update={"estimates": estimates, "proposal": proposal})

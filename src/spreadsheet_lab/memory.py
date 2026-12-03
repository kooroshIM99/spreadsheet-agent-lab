from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


PHASES = ("DISCOVER", "DIAGNOSE", "PATCH", "VERIFY", "AUDIT", "FINISH")
ALLOWED_PHASE_TRANSITIONS = {
    "DISCOVER": {"DISCOVER", "DIAGNOSE"},
    "DIAGNOSE": {"DIAGNOSE", "PATCH"},
    "PATCH": {"PATCH", "VERIFY"},
    "VERIFY": {"VERIFY", "PATCH", "AUDIT"},
    "AUDIT": {"AUDIT", "DIAGNOSE", "FINISH"},
    "FINISH": {"FINISH"},
}
ISSUE_STATUSES = ("OPEN", "PATCHED", "RESOLVED", "REJECTED")
ALLOWED_STATUS_TRANSITIONS = {
    "OPEN": {"OPEN", "PATCHED", "REJECTED"},
    "PATCHED": {"PATCHED", "RESOLVED", "OPEN"},
    "RESOLVED": {"RESOLVED"},
    "REJECTED": {"REJECTED", "OPEN"},
}


@dataclass
class Evidence:
    id: str
    claim: str
    source: str

    def public(self) -> dict[str, str]:
        return {"id": self.id, "claim": self.claim, "source": self.source}


@dataclass
class Issue:
    id: str
    description: str
    status: str
    evidence_ids: list[str]
    proposed_fix: str

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "description": self.description,
            "status": self.status,
            "evidence_ids": self.evidence_ids,
            "proposed_fix": self.proposed_fix,
        }


@dataclass
class WorkingMemory:
    """Append-oriented external state that survives long ReAct trajectories."""

    task_contract: str
    phase: str = "DISCOVER"
    constraints: list[str] = field(
        default_factory=lambda: [
            "Preserve every unrelated cell and workbook structure.",
            "Never inspect benchmark gold files, reference answers, or evaluator internals.",
            "Verify after the final workbook mutation before finishing.",
        ]
    )
    evidence: dict[str, Evidence] = field(default_factory=dict)
    issues: dict[str, Issue] = field(default_factory=dict)
    completed_checks: list[str] = field(default_factory=list)
    next_action: str = "Read working memory, then map the workbook."
    checkpoint_count: int = 0
    audit_count: int = 0
    last_audit_verdict: str | None = None
    audit_history: list[dict[str, Any]] = field(default_factory=list)

    def snapshot(self) -> dict[str, Any]:
        return {
            "task_contract": self.task_contract,
            "phase": self.phase,
            "constraints": list(self.constraints),
            "evidence": [item.public() for item in self.evidence.values()],
            "issues": [item.public() for item in self.issues.values()],
            "completed_checks": list(self.completed_checks),
            "next_action": self.next_action,
            "checkpoint_count": self.checkpoint_count,
            "audit_count": self.audit_count,
            "last_audit_verdict": self.last_audit_verdict,
            "audit_history": list(self.audit_history),
        }

    def checkpoint(
        self,
        *,
        phase: str,
        new_constraints: list[str],
        new_evidence: list[dict[str, str]],
        issue_updates: list[dict[str, Any]],
        completed_checks: list[str],
        next_action: str | None,
        workbook_revision: int,
        workbook_verified: bool,
    ) -> dict[str, Any]:
        if phase not in PHASES:
            raise ValueError(f"Unknown phase: {phase}")
        if phase not in ALLOWED_PHASE_TRANSITIONS[self.phase]:
            raise ValueError(f"Illegal phase transition: {self.phase} -> {phase}")
        if phase in {"VERIFY", "AUDIT", "FINISH"} and workbook_revision == 0:
            raise ValueError("Cannot verify, audit, or finish before applying a patch")
        if phase == "AUDIT" and not workbook_verified:
            raise ValueError("Cannot enter AUDIT before deterministic verification")
        if self.phase == "AUDIT" and phase == "DIAGNOSE" and self.last_audit_verdict != "ISSUES":
            raise ValueError("AUDIT can return to DIAGNOSE only after an ISSUES verdict")
        if self.phase == "AUDIT" and phase == "FINISH" and self.last_audit_verdict != "CLEAN":
            raise ValueError("AUDIT can enter FINISH only after a CLEAN verdict")

        next_constraints = list(self.constraints)
        next_evidence = dict(self.evidence)
        next_issues = dict(self.issues)
        next_completed_checks = list(self.completed_checks)

        for constraint in new_constraints:
            normalized = constraint.strip()
            if normalized and normalized not in next_constraints:
                next_constraints.append(normalized)

        for item in new_evidence:
            evidence = Evidence(item["id"].strip(), item["claim"].strip(), item["source"].strip())
            if not evidence.id or not evidence.claim or not evidence.source:
                raise ValueError("Evidence requires non-empty id, claim, and source")
            existing = next_evidence.get(evidence.id)
            if existing and existing != evidence:
                raise ValueError(f"Evidence {evidence.id} is immutable once recorded")
            next_evidence[evidence.id] = evidence

        for item in issue_updates:
            issue_id = item["id"].strip()
            status = item["status"]
            evidence_ids = list(dict.fromkeys(item["evidence_ids"]))
            if not issue_id or status not in ISSUE_STATUSES:
                raise ValueError("Issue requires a valid id and status")
            missing = [evidence_id for evidence_id in evidence_ids if evidence_id not in next_evidence]
            if missing:
                raise ValueError(f"Issue {issue_id} cites unknown evidence: {missing}")
            if status in {"OPEN", "PATCHED", "RESOLVED"} and not evidence_ids:
                raise ValueError(f"Issue {issue_id} must cite evidence")
            existing = next_issues.get(issue_id)
            if status == "RESOLVED" and (
                existing is None or existing.status != "RESOLVED"
            ):
                raise ValueError("Only the independent auditor can newly resolve an issue")
            updated = Issue(
                id=issue_id,
                description=item["description"].strip(),
                status=status,
                evidence_ids=evidence_ids,
                proposed_fix=item["proposed_fix"].strip(),
            )
            if not updated.description:
                raise ValueError(f"Issue {issue_id} requires a description")
            if existing:
                if status not in ALLOWED_STATUS_TRANSITIONS[existing.status]:
                    raise ValueError(
                        f"Illegal issue transition for {issue_id}: {existing.status} -> {status}"
                    )
                if existing.description != updated.description:
                    raise ValueError(f"Issue {issue_id} description is immutable")
            next_issues[issue_id] = updated

        for check in completed_checks:
            normalized = check.strip()
            if normalized and normalized not in next_completed_checks:
                next_completed_checks.append(normalized)

        if phase != "FINISH" and not (next_action or "").strip():
            raise ValueError("A non-final checkpoint requires next_action")
        if phase == "FINISH":
            active = [
                issue.id for issue in next_issues.values() if issue.status in {"OPEN", "PATCHED"}
            ]
            if not workbook_verified:
                raise ValueError("Cannot enter FINISH before verifying the current revision")
            if self.last_audit_verdict != "CLEAN":
                raise ValueError("Cannot enter FINISH without a fresh CLEAN independent audit")
            if active:
                raise ValueError(f"Cannot enter FINISH with active issues: {active}")

        self.constraints = next_constraints
        self.evidence = next_evidence
        self.issues = next_issues
        self.completed_checks = next_completed_checks
        self.phase = phase
        self.next_action = (next_action or "Task complete.").strip()
        self.checkpoint_count += 1
        return self.snapshot()

    def validate_patch_issues(self, issue_ids: list[str]) -> None:
        if self.phase != "PATCH":
            raise ValueError("stage_patch is allowed only in PATCH phase")
        if not issue_ids:
            raise ValueError("A patch must cite at least one recorded issue")
        for issue_id in issue_ids:
            issue = self.issues.get(issue_id)
            if issue is None:
                raise ValueError(f"Patch cites unknown issue: {issue_id}")
            if issue.status != "OPEN":
                raise ValueError(f"Patch issue {issue_id} is not OPEN")
            if not issue.evidence_ids or not issue.proposed_fix:
                raise ValueError(f"Patch issue {issue_id} lacks evidence or a proposed fix")

    def mark_patched(self, issue_ids: list[str]) -> None:
        for issue_id in issue_ids:
            self.issues[issue_id].status = "PATCHED"
        self.last_audit_verdict = None

    def record_audit(self, result: dict[str, Any]) -> dict[str, Any]:
        if self.phase != "AUDIT":
            raise ValueError("Independent audit can run only in AUDIT phase")
        verdict = result.get("verdict")
        if verdict not in {"CLEAN", "ISSUES"}:
            raise ValueError("Audit verdict must be CLEAN or ISSUES")
        evidence_items = result.get("evidence") or []
        issue_items = result.get("issues") or []
        if not evidence_items:
            raise ValueError("Independent audit must return evidence")
        if verdict == "CLEAN" and issue_items:
            raise ValueError("A CLEAN audit cannot return issues")
        if verdict == "ISSUES" and not issue_items:
            raise ValueError("An ISSUES audit must return at least one issue")

        audit_number = self.audit_count + 1
        prefix = f"A{audit_number}-"
        next_evidence = dict(self.evidence)
        next_issues = dict(self.issues)
        evidence_id_map: dict[str, str] = {}
        for item in evidence_items:
            original_id = str(item["id"]).strip()
            new_id = prefix + original_id
            evidence = Evidence(new_id, str(item["claim"]).strip(), str(item["source"]).strip())
            if not original_id or not evidence.claim or not evidence.source:
                raise ValueError("Audit evidence requires id, claim, and source")
            evidence_id_map[original_id] = new_id
            next_evidence[new_id] = evidence

        audit_result_id = prefix + "RESULT"
        next_evidence[audit_result_id] = Evidence(
            audit_result_id,
            str(result.get("summary") or f"Independent audit verdict: {verdict}"),
            f"independent_audit #{audit_number}",
        )
        for issue in list(next_issues.values()):
            if issue.status == "PATCHED":
                issue = Issue(
                    id=issue.id,
                    description=issue.description,
                    status="RESOLVED",
                    evidence_ids=list(dict.fromkeys([*issue.evidence_ids, audit_result_id])),
                    proposed_fix=issue.proposed_fix,
                )
                next_issues[issue.id] = issue

        for item in issue_items:
            original_id = str(item["id"]).strip()
            new_id = prefix + original_id
            unknown_evidence = [
                evidence_id for evidence_id in item["evidence_ids"] if evidence_id not in evidence_id_map
            ]
            if unknown_evidence:
                raise ValueError(
                    f"Audit issue {original_id} cites unknown evidence: {unknown_evidence}"
                )
            mapped_evidence = [evidence_id_map[eid] for eid in item["evidence_ids"]]
            if not original_id or not mapped_evidence:
                raise ValueError("Audit issues require an id and evidence")
            description = str(item["description"]).strip()
            proposed_fix = str(item["proposed_fix"]).strip()
            if not description or not proposed_fix:
                raise ValueError("Audit issues require a description and proposed fix")
            next_issues[new_id] = Issue(
                id=new_id,
                description=description,
                status="OPEN",
                evidence_ids=mapped_evidence,
                proposed_fix=proposed_fix,
            )

        history_item = {
            "audit": audit_number,
            "verdict": verdict,
            "summary": str(result.get("summary") or ""),
            "new_issue_ids": [prefix + str(item["id"]).strip() for item in issue_items],
        }
        self.evidence = next_evidence
        self.issues = next_issues
        self.audit_count = audit_number
        self.last_audit_verdict = verdict
        self.audit_history.append(history_item)
        self.next_action = (
            "Return to DIAGNOSE and repair the independent audit issues."
            if verdict == "ISSUES"
            else "Enter FINISH; the independent audit found no remaining issue."
        )
        return {"audit": history_item, "working_memory": self.snapshot()}

    def ready_to_finish(self, workbook_verified: bool) -> bool:
        return (
            self.phase == "FINISH"
            and workbook_verified
            and self.last_audit_verdict == "CLEAN"
            and bool(self.issues)
            and all(issue.status in {"RESOLVED", "REJECTED"} for issue in self.issues.values())
        )

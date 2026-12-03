from __future__ import annotations

from typing import Any, Callable

from .memory import WorkingMemory
from .workbook import WorkbookSession


EMPTY_OBJECT = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}

EVIDENCE_SCHEMA = {
    "type": "object",
    "properties": {
        "id": {"type": "string", "description": "Stable ID such as E1"},
        "claim": {"type": "string"},
        "source": {"type": "string", "description": "Precise range or tool observation"},
    },
    "required": ["id", "claim", "source"],
    "additionalProperties": False,
}

ISSUE_SCHEMA = {
    "type": "object",
    "properties": {
        "id": {"type": "string", "description": "Stable ID such as I1"},
        "description": {"type": "string"},
        "status": {"type": "string", "enum": ["OPEN", "PATCHED", "RESOLVED", "REJECTED"]},
        "evidence_ids": {"type": "array", "items": {"type": "string"}},
        "proposed_fix": {"type": "string"},
    },
    "required": ["id", "description", "status", "evidence_ids", "proposed_fix"],
    "additionalProperties": False,
}


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "read_working_memory",
        "description": "Read the immutable task contract, phase, evidence, issues, and next action.",
        "parameters": EMPTY_OBJECT,
        "strict": True,
    },
    {
        "type": "function",
        "name": "checkpoint_memory",
        "description": "Append durable evidence, issue updates, checks, and move the ReAct controller phase.",
        "parameters": {
            "type": "object",
            "properties": {
                "phase": {
                    "type": "string",
                    "enum": ["DISCOVER", "DIAGNOSE", "PATCH", "VERIFY", "AUDIT", "FINISH"],
                },
                "new_constraints": {"type": "array", "items": {"type": "string"}},
                "new_evidence": {"type": "array", "items": EVIDENCE_SCHEMA},
                "issue_updates": {"type": "array", "items": ISSUE_SCHEMA},
                "completed_checks": {"type": "array", "items": {"type": "string"}},
                "next_action": {"type": ["string", "null"]},
            },
            "required": [
                "phase",
                "new_constraints",
                "new_evidence",
                "issue_updates",
                "completed_checks",
                "next_action",
            ],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "workbook_summary",
        "description": "Map sheets, used ranges, and formula density before detailed inspection.",
        "parameters": EMPTY_OBJECT,
        "strict": True,
    },
    {
        "type": "function",
        "name": "read_range",
        "description": "Read a bounded A1 range with formulas, cached values, and number formats.",
        "parameters": {
            "type": "object",
            "properties": {
                "sheet": {"type": "string"},
                "range_ref": {"type": "string", "description": "A1 range such as B2:F20"},
            },
            "required": ["sheet", "range_ref"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "inspect_formula_patterns",
        "description": "Group translated formulas in a range and expose blank or constant outliers.",
        "parameters": {
            "type": "object",
            "properties": {"sheet": {"type": "string"}, "range_ref": {"type": "string"}},
            "required": ["sheet", "range_ref"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "find_cells",
        "description": "Find labels, constants, error strings, or formula fragments across the workbook.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "sheet": {"type": ["string", "null"]},
                "search_in": {"type": "string", "enum": ["values", "formulas", "both"]},
            },
            "required": ["query", "sheet", "search_in"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "trace_formula",
        "description": "Show direct A1-style precedents and dependents for one formula cell.",
        "parameters": {
            "type": "object",
            "properties": {"sheet": {"type": "string"}, "cell": {"type": "string"}},
            "required": ["sheet", "cell"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "stage_patch",
        "description": "Stage a reviewable patch tied to evidence-backed issue IDs; does not mutate the workbook.",
        "parameters": {
            "type": "object",
            "properties": {
                "issue_ids": {"type": "array", "items": {"type": "string"}},
                "rationale": {"type": "string"},
                "edits": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "sheet": {"type": "string"},
                            "cell": {"type": "string"},
                            "expected_old": {
                                "type": "string",
                                "description": "Exact displayed old value; use <blank> for an empty cell.",
                            },
                            "new_value": {"type": ["string", "number", "boolean", "null"]},
                        },
                        "required": ["sheet", "cell", "expected_old", "new_value"],
                        "additionalProperties": False,
                    },
                },
                "fills": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "sheet": {"type": "string"},
                            "source_cell": {"type": "string"},
                            "target_range": {"type": "string"},
                        },
                        "required": ["sheet", "source_cell", "target_range"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["issue_ids", "rationale", "edits", "fills"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "apply_patch",
        "description": "Apply one staged patch after reviewing its exact diff.",
        "parameters": {
            "type": "object",
            "properties": {"patch_id": {"type": "string"}},
            "required": ["patch_id"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "verification_report",
        "description": "In VERIFY phase, reopen the workbook and report mutations and structural anomalies.",
        "parameters": EMPTY_OBJECT,
        "strict": True,
    },
    {
        "type": "function",
        "name": "independent_audit",
        "description": "In AUDIT phase, launch a fresh-context read-only agent to re-diagnose the workbook.",
        "parameters": EMPTY_OBJECT,
        "strict": True,
    },
]


class ToolRuntime:
    """Routes custom tools and enforces memory/evidence gates around mutations."""

    def __init__(
        self,
        session: WorkbookSession,
        memory: WorkingMemory,
        audit_callback: Callable[[], dict[str, Any]] | None = None,
    ):
        self.session = session
        self.memory = memory
        self.audit_callback = audit_callback
        self.patch_issues: dict[str, list[str]] = {}

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "read_working_memory":
            return self.memory.snapshot()
        if name == "checkpoint_memory":
            return self.memory.checkpoint(
                **args,
                workbook_revision=self.session.revision,
                workbook_verified=self.session.is_verified,
            )
        if name == "workbook_summary":
            return self.session.summary()
        if name == "read_range":
            return self.session.read_range(**args)
        if name == "inspect_formula_patterns":
            return self.session.formula_patterns(**args)
        if name == "find_cells":
            return self.session.find_cells(**args)
        if name == "trace_formula":
            return self.session.trace_formula(**args)
        if name == "stage_patch":
            issue_ids = args.pop("issue_ids")
            self.memory.validate_patch_issues(issue_ids)
            staged = self.session.stage_patch(**args)
            self.patch_issues[staged["patch_id"]] = issue_ids
            staged["issue_ids"] = issue_ids
            return staged
        if name == "apply_patch":
            patch_id = args["patch_id"]
            if patch_id not in self.patch_issues:
                raise ValueError("Patch has no recorded issue linkage")
            result = self.session.apply_patch(patch_id)
            issue_ids = self.patch_issues.pop(patch_id)
            self.memory.mark_patched(issue_ids)
            result["issue_ids_marked_patched"] = issue_ids
            return result
        if name == "verification_report":
            if self.memory.phase != "VERIFY":
                raise ValueError("verification_report is allowed only in VERIFY phase")
            return self.session.verify()
        if name == "independent_audit":
            if self.memory.phase != "AUDIT":
                raise ValueError("independent_audit is allowed only in AUDIT phase")
            if not self.session.is_verified:
                raise ValueError("Current workbook revision must be verified before audit")
            if self.audit_callback is None:
                raise ValueError("Independent auditor is not configured")
            return self.memory.record_audit(self.audit_callback())
        raise ValueError(f"Unknown tool: {name}")

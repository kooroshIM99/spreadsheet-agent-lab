from __future__ import annotations

import json
from typing import Any, Callable

from .workbook import WorkbookSession


AUDITOR_PROMPT = """You are an independent spreadsheet auditor.

Inspect the current workbook from scratch against the task contract. You have no
access to the executor's memory, hypotheses, patch journal, or prior trajectory.
Use only read-only workbook tools. Search for missed, newly exposed, or collateral
problems. Do not assume the workbook is correct because most formulas are regular.

When the audit is complete, call submit_audit exactly once. Return CLEAN only when
you found no remaining task-relevant issue and your evidence covers the requested
work. Return ISSUES with precise evidence and proposed fixes otherwise.
"""

EMPTY_OBJECT = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}

AUDIT_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "workbook_summary",
        "description": "Map the current workbook without executor history.",
        "parameters": EMPTY_OBJECT,
        "strict": True,
    },
    {
        "type": "function",
        "name": "read_range",
        "description": "Read a bounded A1 range with formulas, values, and formats.",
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
        "name": "inspect_formula_patterns",
        "description": "Find formula groups, blanks, and constant outliers in a bounded range.",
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
        "description": "Find labels, error strings, values, or formula fragments.",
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
        "description": "Inspect A1-style precedents and dependents for one formula.",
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
        "name": "submit_audit",
        "description": "Submit the final independent verdict with evidence and any remaining issues.",
        "parameters": {
            "type": "object",
            "properties": {
                "verdict": {"type": "string", "enum": ["CLEAN", "ISSUES"]},
                "summary": {"type": "string"},
                "evidence": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "claim": {"type": "string"},
                            "source": {"type": "string"},
                        },
                        "required": ["id", "claim", "source"],
                        "additionalProperties": False,
                    },
                },
                "issues": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "description": {"type": "string"},
                            "evidence_ids": {"type": "array", "items": {"type": "string"}},
                            "proposed_fix": {"type": "string"},
                        },
                        "required": ["id", "description", "evidence_ids", "proposed_fix"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["verdict", "summary", "evidence", "issues"],
            "additionalProperties": False,
        },
        "strict": True,
    },
]


def validate_audit_result(result: dict[str, Any]) -> dict[str, Any]:
    verdict = result.get("verdict")
    evidence = result.get("evidence") or []
    issues = result.get("issues") or []
    if verdict not in {"CLEAN", "ISSUES"}:
        raise ValueError("Audit verdict must be CLEAN or ISSUES")
    if not str(result.get("summary") or "").strip():
        raise ValueError("Audit requires a summary")
    if not evidence:
        raise ValueError("Audit requires evidence")
    evidence_ids = {str(item["id"]).strip() for item in evidence}
    if "" in evidence_ids or len(evidence_ids) != len(evidence):
        raise ValueError("Audit evidence IDs must be non-empty and unique")
    if verdict == "CLEAN" and issues:
        raise ValueError("CLEAN audit cannot contain issues")
    if verdict == "ISSUES" and not issues:
        raise ValueError("ISSUES audit must contain at least one issue")
    issue_ids = [str(issue.get("id") or "").strip() for issue in issues]
    if "" in issue_ids or len(set(issue_ids)) != len(issue_ids):
        raise ValueError("Audit issue IDs must be non-empty and unique")
    for issue in issues:
        cited = issue.get("evidence_ids") or []
        if not cited or any(evidence_id not in evidence_ids for evidence_id in cited):
            raise ValueError(f"Audit issue {issue.get('id')} cites missing evidence")
        if not str(issue.get("description") or "").strip():
            raise ValueError("Audit issue requires a description")
        if not str(issue.get("proposed_fix") or "").strip():
            raise ValueError("Audit issue requires a proposed fix")
    return result


class IndependentAuditor:
    def __init__(
        self,
        *,
        client: Any,
        model: str,
        session: WorkbookSession,
        task_contract: str,
        reasoning_effort: str,
        max_rounds: int,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ):
        self.client = client
        self.model = model
        self.session = session
        self.task_contract = task_contract
        self.reasoning_effort = reasoning_effort
        self.max_rounds = max_rounds
        self.on_event = on_event or (lambda event: None)

    def run(self) -> dict[str, Any]:
        self._view = WorkbookSession.read_only(self.session.output_path)
        # This list is intentionally new for every audit. No executor output,
        # working memory, issue ledger, or patch journal is copied into it.
        conversation: list[Any] = [
            {
                "role": "user",
                "content": f"Task contract:\n{self.task_contract}\n\nAudit the current workbook from scratch.",
            }
        ]
        instructions = AUDITOR_PROMPT + "\n\nIMMUTABLE TASK CONTRACT:\n" + self.task_contract
        for round_index in range(1, self.max_rounds + 1):
            response = self.client.responses.create(
                model=self.model,
                instructions=instructions,
                input=conversation,
                tools=AUDIT_TOOL_SCHEMAS,
                parallel_tool_calls=False,
                reasoning={"effort": self.reasoning_effort},
                text={"verbosity": "low"},
                store=False,
            )
            self.on_event(
                {
                    "type": "audit_model",
                    "round": round_index,
                    "model": self.model,
                    "output": [item.model_dump(mode="json") for item in response.output],
                }
            )
            conversation.extend(response.output)
            calls = [item for item in response.output if item.type == "function_call"]
            if not calls:
                conversation.append(
                    {"role": "user", "content": "Complete the audit by calling submit_audit."}
                )
                continue
            for tool_call in calls:
                try:
                    args = json.loads(tool_call.arguments)
                    if tool_call.name == "submit_audit":
                        result = validate_audit_result(args)
                        self.on_event({"type": "audit_verdict", "result": result})
                        return result
                    result = self._call_read_tool(tool_call.name, args)
                    payload = {"ok": True, "result": result}
                except Exception as exc:
                    payload = {
                        "ok": False,
                        "error": type(exc).__name__,
                        "message": str(exc),
                    }
                self.on_event(
                    {
                        "type": "audit_tool",
                        "round": round_index,
                        "name": tool_call.name,
                        "arguments": tool_call.arguments,
                        "result": payload,
                    }
                )
                conversation.append(
                    {
                        "type": "function_call_output",
                        "call_id": tool_call.call_id,
                        "output": json.dumps(payload, ensure_ascii=False, default=str),
                    }
                )
        raise RuntimeError(
            f"Independent auditor exhausted LAB_AUDIT_MAX_ROUNDS={self.max_rounds}"
        )

    def _call_read_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "workbook_summary":
            result = self._view.summary()
            result.pop("revision", None)
            result.pop("verified", None)
            return result
        if name == "read_range":
            return self._view.read_range(**args)
        if name == "inspect_formula_patterns":
            return self._view.formula_patterns(**args)
        if name == "find_cells":
            return self._view.find_cells(**args)
        if name == "trace_formula":
            return self._view.trace_formula(**args)
        raise ValueError(f"Auditor cannot call tool: {name}")

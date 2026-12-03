from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from .auditor import IndependentAuditor
from .config import DEFAULT_MODEL
from .memory import WorkingMemory
from .prompt import SYSTEM_PROMPT
from .tools import TOOL_SCHEMAS, ToolRuntime
from .workbook import WorkbookSession


def _append_trace(path: Path | None, event: dict[str, Any]) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")


def run_agent(
    instruction: str,
    input_path: Path,
    output_path: Path,
    trace_path: Path | None = None,
) -> str:
    try:
        from openai import OpenAI
    except ImportError as exc:
        raise RuntimeError("Install the project first: python -m pip install -e .") from exc

    model = os.getenv("LAB_MODEL", DEFAULT_MODEL)
    effort = os.getenv("LAB_REASONING_EFFORT", "medium")
    max_rounds = int(os.getenv("LAB_MAX_ROUNDS", "36"))
    audit_max_rounds = int(os.getenv("LAB_AUDIT_MAX_ROUNDS", "14"))
    session = WorkbookSession(input_path, output_path)
    memory = WorkingMemory(instruction.strip())
    client = OpenAI()

    def record_audit_event(event: dict[str, Any]) -> None:
        _append_trace(trace_path, event)

    auditor = IndependentAuditor(
        client=client,
        model=model,
        session=session,
        task_contract=instruction.strip(),
        reasoning_effort=effort,
        max_rounds=audit_max_rounds,
        on_event=record_audit_event,
    )
    runtime = ToolRuntime(session, memory, audit_callback=auditor.run)
    conversation: list[Any] = [
        {
            "role": "user",
            "content": (
                f"Workbook task:\n{instruction.strip()}\n\n"
                "Use the workbook tools to produce the corrected output file."
            ),
        }
    ]

    if trace_path and trace_path.exists():
        trace_path.unlink()
    for round_index in range(1, max_rounds + 1):
        state_before = memory.snapshot()
        turn_instructions = (
            SYSTEM_PROMPT
            + "\n\nAUTHORITATIVE TASK AND WORKING MEMORY:\n"
            + json.dumps(state_before, ensure_ascii=False)
        )
        response = client.responses.create(
            model=model,
            instructions=turn_instructions,
            input=conversation,
            tools=TOOL_SCHEMAS,
            parallel_tool_calls=False,
            reasoning={"effort": effort},
            text={"verbosity": "low"},
            store=False,
        )
        dumped = [item.model_dump(mode="json") for item in response.output]
        _append_trace(
            trace_path,
            {
                "type": "model",
                "round": round_index,
                "model": model,
                "state_before": state_before,
                "output": dumped,
            },
        )
        conversation.extend(response.output)
        calls = [item for item in response.output if item.type == "function_call"]
        if not calls:
            if memory.ready_to_finish(session.is_verified):
                _append_trace(
                    trace_path,
                    {
                        "type": "finish",
                        "round": round_index,
                        "state": memory.snapshot(),
                        "text": response.output_text,
                    },
                )
                return response.output_text
            conversation.append(
                {
                    "role": "user",
                    "content": (
                        "You cannot finish yet. Follow the controller gates: record evidence-backed "
                        "issues, patch them, verify the current revision, run the independent audit, "
                        "and enter FINISH only after its CLEAN verdict."
                    ),
                }
            )
            continue
        for tool_call in calls:
            try:
                args = json.loads(tool_call.arguments)
                result = runtime.call(tool_call.name, args)
                payload = {"ok": True, "result": result}
            except Exception as exc:
                payload = {"ok": False, "error": type(exc).__name__, "message": str(exc)}
            _append_trace(
                trace_path,
                {
                    "type": "tool",
                    "round": round_index,
                    "name": tool_call.name,
                    "arguments": tool_call.arguments,
                    "result": payload,
                    "state_after": memory.snapshot(),
                },
            )
            conversation.append(
                {
                    "type": "function_call_output",
                    "call_id": tool_call.call_id,
                    "output": json.dumps(payload, ensure_ascii=False, default=str),
                }
            )
    raise RuntimeError(f"Agent exhausted LAB_MAX_ROUNDS={max_rounds} without verified completion")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the spreadsheet repair agent")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--instruction")
    parser.add_argument("--instruction-file", type=Path)
    parser.add_argument("--trace", type=Path)
    args = parser.parse_args()
    if bool(args.instruction) == bool(args.instruction_file):
        parser.error("Provide exactly one of --instruction or --instruction-file")
    instruction = (
        args.instruction_file.read_text(encoding="utf-8")
        if args.instruction_file
        else args.instruction
    )
    print(run_agent(instruction, args.input, args.output, args.trace))


if __name__ == "__main__":
    main()

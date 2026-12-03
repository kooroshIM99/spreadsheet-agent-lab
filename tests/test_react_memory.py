import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from spreadsheet_lab.auditor import IndependentAuditor
from spreadsheet_lab.memory import WorkingMemory
from spreadsheet_lab.tools import ToolRuntime
from spreadsheet_lab.workbook import WorkbookSession


class ReActMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        source = root / "input.xlsx"
        output = root / "output.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "P&L"
        sheet.append(["Units", "Price", "Revenue"])
        sheet.append([2, 10, "=A2*B2"])
        sheet.append([3, 12, None])
        sheet.append([4, 8, "=A4*B4"])
        book.save(source)
        self.session = WorkbookSession(source, output)
        self.memory = WorkingMemory("Repair missing Revenue formulas only.")
        self.audit_result = {
            "verdict": "CLEAN",
            "summary": "Current Revenue formulas satisfy the task contract.",
            "evidence": [
                {
                    "id": "E1",
                    "claim": "C2:C4 contains a complete translated Revenue formula series.",
                    "source": "P&L!C2:C4",
                }
            ],
            "issues": [],
        }
        self.runtime = ToolRuntime(
            self.session, self.memory, audit_callback=lambda: self.audit_result
        )

    def tearDown(self):
        self.temp.cleanup()

    def _record_issue_and_enter_patch(self):
        self.runtime.call(
            "checkpoint_memory",
            {
                "phase": "DIAGNOSE",
                "new_constraints": ["Only Revenue formulas may change."],
                "new_evidence": [
                    {
                        "id": "E1",
                        "claim": "C3 is blank between matching translated formulas in C2 and C4.",
                        "source": "inspect_formula_patterns P&L!C2:C4",
                    }
                ],
                "issue_updates": [
                    {
                        "id": "I1",
                        "description": "Missing Revenue formula at P&L!C3",
                        "status": "OPEN",
                        "evidence_ids": ["E1"],
                        "proposed_fix": "Translate the formula from C2 into C3.",
                    }
                ],
                "completed_checks": ["Mapped target formula region"],
                "next_action": "Move to PATCH and stage the C3 repair.",
            },
        )
        self.runtime.call(
            "checkpoint_memory",
            {
                "phase": "PATCH",
                "new_constraints": [],
                "new_evidence": [],
                "issue_updates": [],
                "completed_checks": [],
                "next_action": "Stage the smallest patch for I1.",
            },
        )

    def test_task_contract_is_immutable_and_present_in_every_snapshot(self):
        snapshot = self.runtime.call("read_working_memory", {})
        self.assertEqual(snapshot["task_contract"], "Repair missing Revenue formulas only.")
        self.assertIn("Preserve every unrelated cell and workbook structure.", snapshot["constraints"])

    def test_patch_without_recorded_issue_is_blocked(self):
        with self.assertRaisesRegex(ValueError, "PATCH phase"):
            self.runtime.call(
                "stage_patch",
                {
                    "issue_ids": ["I-does-not-exist"],
                    "rationale": "guess",
                    "edits": [],
                    "fills": [{"sheet": "P&L", "source_cell": "C2", "target_range": "C3:C3"}],
                },
            )

    def test_full_react_gate_requires_evidence_patch_verify_and_resolution(self):
        self._record_issue_and_enter_patch()
        staged = self.runtime.call(
            "stage_patch",
            {
                "issue_ids": ["I1"],
                "rationale": "Repair the evidence-backed gap only.",
                "edits": [],
                "fills": [{"sheet": "P&L", "source_cell": "C2", "target_range": "C3:C3"}],
            },
        )
        self.runtime.call("apply_patch", {"patch_id": staged["patch_id"]})
        self.assertEqual(self.memory.issues["I1"].status, "PATCHED")
        self.assertFalse(self.memory.ready_to_finish(self.session.is_verified))

        with self.assertRaisesRegex(ValueError, "VERIFY phase"):
            self.runtime.call("verification_report", {})

        self.runtime.call(
            "checkpoint_memory",
            {
                "phase": "VERIFY",
                "new_constraints": [],
                "new_evidence": [],
                "issue_updates": [],
                "completed_checks": [],
                "next_action": "Verify the current workbook revision.",
            },
        )
        report = self.runtime.call("verification_report", {})
        self.assertTrue(report["verified"])
        self.assertFalse(self.memory.ready_to_finish(self.session.is_verified))

        self.runtime.call(
            "checkpoint_memory",
            {
                "phase": "AUDIT",
                "new_constraints": [],
                "new_evidence": [],
                "issue_updates": [],
                "completed_checks": ["Verified revision 1 after final mutation"],
                "next_action": "Launch a fresh independent audit.",
            },
        )
        audit = self.runtime.call("independent_audit", {})
        self.assertEqual(audit["audit"]["verdict"], "CLEAN")
        self.assertEqual(self.memory.issues["I1"].status, "RESOLVED")
        self.runtime.call(
            "checkpoint_memory",
            {
                "phase": "FINISH",
                "new_constraints": [],
                "new_evidence": [],
                "issue_updates": [],
                "completed_checks": ["Independent audit returned CLEAN"],
                "next_action": None,
            },
        )
        self.assertTrue(self.memory.ready_to_finish(self.session.is_verified))

    def test_audit_issue_forces_a_new_diagnose_cycle(self):
        self._record_issue_and_enter_patch()
        staged = self.runtime.call(
            "stage_patch",
            {
                "issue_ids": ["I1"],
                "rationale": "Repair the evidence-backed gap only.",
                "edits": [],
                "fills": [{"sheet": "P&L", "source_cell": "C2", "target_range": "C3:C3"}],
            },
        )
        self.runtime.call("apply_patch", {"patch_id": staged["patch_id"]})
        self.runtime.call(
            "checkpoint_memory",
            {
                "phase": "VERIFY",
                "new_constraints": [],
                "new_evidence": [],
                "issue_updates": [],
                "completed_checks": [],
                "next_action": "Verify current revision.",
            },
        )
        self.runtime.call("verification_report", {})
        self.runtime.call(
            "checkpoint_memory",
            {
                "phase": "AUDIT",
                "new_constraints": [],
                "new_evidence": [],
                "issue_updates": [],
                "completed_checks": [],
                "next_action": "Run independent audit.",
            },
        )
        self.audit_result = {
            "verdict": "ISSUES",
            "summary": "A separate incorrect Revenue formula remains.",
            "evidence": [
                {
                    "id": "E1",
                    "claim": "C4 divides Units by Price instead of multiplying.",
                    "source": "P&L!A4:C4",
                }
            ],
            "issues": [
                {
                    "id": "I1",
                    "description": "Wrong Revenue operator at P&L!C4",
                    "evidence_ids": ["E1"],
                    "proposed_fix": "Use A4*B4.",
                }
            ],
        }
        self.runtime.call("independent_audit", {})
        self.assertIn("A1-I1", self.memory.issues)
        self.assertEqual(self.memory.issues["A1-I1"].status, "OPEN")
        with self.assertRaisesRegex(ValueError, "CLEAN"):
            self.runtime.call(
                "checkpoint_memory",
                {
                    "phase": "FINISH",
                    "new_constraints": [],
                    "new_evidence": [],
                    "issue_updates": [],
                    "completed_checks": [],
                    "next_action": None,
                },
            )
        state = self.runtime.call(
            "checkpoint_memory",
            {
                "phase": "DIAGNOSE",
                "new_constraints": [],
                "new_evidence": [],
                "issue_updates": [],
                "completed_checks": ["Imported independent audit issue A1-I1"],
                "next_action": "Inspect A1-I1 and prepare another repair cycle.",
            },
        )
        self.assertEqual(state["phase"], "DIAGNOSE")

    def test_evidence_and_issue_cannot_silently_change_identity(self):
        self._record_issue_and_enter_patch()
        with self.assertRaisesRegex(ValueError, "immutable"):
            self.runtime.call(
                "checkpoint_memory",
                {
                    "phase": "PATCH",
                    "new_constraints": [],
                    "new_evidence": [
                        {"id": "E1", "claim": "A different claim", "source": "somewhere else"}
                    ],
                    "issue_updates": [],
                    "completed_checks": [],
                    "next_action": "Continue.",
                },
            )
        self.assertEqual(self.memory.evidence["E1"].claim, "C3 is blank between matching translated formulas in C2 and C4.")
        self.assertNotIn("A different claim", [item.claim for item in self.memory.evidence.values()])


class _FakeToolCall:
    type = "function_call"
    name = "submit_audit"
    call_id = "call-audit"

    def __init__(self, result):
        self.arguments = json.dumps(result)

    def model_dump(self, mode="json"):
        return {
            "type": self.type,
            "name": self.name,
            "call_id": self.call_id,
            "arguments": self.arguments,
        }


class _FakeResponse:
    def __init__(self, result):
        self.output = [_FakeToolCall(result)]


class _FakeResponses:
    def __init__(self, result):
        self.result = result
        self.requests = []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        return _FakeResponse(self.result)


class _FakeClient:
    def __init__(self, result):
        self.responses = _FakeResponses(result)


class IndependentAuditorIsolationTests(unittest.TestCase):
    def test_fresh_auditor_request_contains_no_executor_memory(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "input.xlsx"
            output = Path(temp) / "output.xlsx"
            book = Workbook()
            book.active["A1"] = "Revenue"
            book.save(source)
            session = WorkbookSession(source, output)
            result = {
                "verdict": "CLEAN",
                "summary": "Workbook satisfies the narrow task.",
                "evidence": [{"id": "E1", "claim": "Revenue label exists.", "source": "Sheet!A1"}],
                "issues": [],
            }
            client = _FakeClient(result)
            auditor = IndependentAuditor(
                client=client,
                model="gpt-5.6-luna",
                session=session,
                task_contract="Confirm the Revenue label exists.",
                reasoning_effort="medium",
                max_rounds=2,
            )
            self.assertEqual(auditor.run()["verdict"], "CLEAN")
            request_text = json.dumps(client.responses.requests, default=str)
            self.assertIn("Confirm the Revenue label exists.", request_text)
            self.assertNotIn("SECRET_EXECUTOR_HYPOTHESIS", request_text)
            self.assertEqual(client.responses.requests[0]["model"], "gpt-5.6-luna")
            self.assertIsNot(auditor._view, session)
            self.assertTrue(auditor._view._read_only)
            with self.assertRaisesRegex(ValueError, "read-only"):
                auditor._view.stage_patch(
                    "forbidden",
                    [{"sheet": "Sheet", "cell": "A1", "expected_old": "Revenue", "new_value": "x"}],
                    [],
                )


if __name__ == "__main__":
    unittest.main()

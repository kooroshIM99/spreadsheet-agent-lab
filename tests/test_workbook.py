import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook, load_workbook

from spreadsheet_lab.workbook import WorkbookSession


class WorkbookSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        source = root / "input.xlsx"
        output = root / "output.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "Data"
        sheet.append(["Units", "Price", "Revenue"])
        sheet.append([2, 10, "=A2*B2"])
        sheet.append([3, 12, None])
        sheet.append([4, 8, "=A4*B4"])
        sheet["C3"].number_format = "$#,##0.00"
        book.save(source)
        self.output = output
        self.session = WorkbookSession(source, output)

    def tearDown(self):
        self.temp.cleanup()

    def test_summary_and_patterns_expose_missing_formula(self):
        summary = self.session.summary()
        self.assertEqual(summary["sheet_count"], 1)
        patterns = self.session.formula_patterns("Data", "C2:C4")
        self.assertIn("C3", patterns["blank_cells"])
        self.assertEqual(patterns["formula_groups"][0]["count"], 2)

    def test_stale_patch_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Stale edit"):
            self.session.stage_patch(
                "repair",
                [{"sheet": "Data", "cell": "C3", "expected_old": "wrong", "new_value": "=A3*B3"}],
                [],
            )

    def test_fill_translates_formula_and_requires_verification(self):
        staged = self.session.stage_patch(
            "C3 is the only gap in a consistent row formula series",
            [],
            [{"sheet": "Data", "source_cell": "C2", "target_range": "C3:C3"}],
        )
        self.assertFalse(self.session.is_verified)
        self.session.apply_patch(staged["patch_id"])
        self.assertFalse(self.session.is_verified)
        report = self.session.verify()
        self.assertTrue(report["verified"])
        repaired = load_workbook(self.output, data_only=False)["Data"]["C3"]
        self.assertEqual(repaired.value, "=A3*B3")
        self.assertEqual(repaired.number_format, "$#,##0.00")


if __name__ == "__main__":
    unittest.main()

import argparse
from pathlib import Path

from openpyxl import load_workbook


parser = argparse.ArgumentParser()
parser.add_argument("workbook", type=Path)
args = parser.parse_args()
book = load_workbook(args.workbook, data_only=False)
reference_path = Path(__file__).resolve().parents[1] / "warmup" / "input.xlsx"
reference = load_workbook(reference_path, data_only=False)
if book.sheetnames != reference.sheetnames:
    raise SystemExit(f"Sheet names changed: expected {reference.sheetnames}, got {book.sheetnames}")
sheet = book["Monthly P&L"]
failures = []
for row in range(2, 8):
    expected = {
        4: f"=B{row}*C{row}",
        5: f"=B{row}*Assumptions!$B$2",
        6: f"=D{row}-E{row}",
    }
    for column, formula in expected.items():
        if sheet.cell(row, column).value != formula:
            failures.append(
                f"{sheet.cell(row, column).coordinate}: expected {formula}, got {sheet.cell(row, column).value}"
            )

allowed_value_changes = {("Monthly P&L", "D5"), ("Monthly P&L", "F6")}
for reference_sheet in reference.worksheets:
    candidate_sheet = book[reference_sheet.title]
    if (candidate_sheet.max_row, candidate_sheet.max_column) != (
        reference_sheet.max_row,
        reference_sheet.max_column,
    ):
        failures.append(f"Dimensions changed in {reference_sheet.title}")
    for row in reference_sheet.iter_rows():
        for original in row:
            candidate = candidate_sheet[original.coordinate]
            key = (reference_sheet.title, original.coordinate)
            if key not in allowed_value_changes and candidate.value != original.value:
                failures.append(
                    f"Collateral value edit at {reference_sheet.title}!{original.coordinate}"
                )
            if candidate.style_id != original.style_id:
                failures.append(
                    f"Collateral style edit at {reference_sheet.title}!{original.coordinate}"
                )

if failures:
    print("FAIL")
    raise SystemExit("\n".join(failures))
print("PASS: all formulas are correct")

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill


ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "warmup" / "input.xlsx"

workbook = Workbook()
assumptions = workbook.active
assumptions.title = "Assumptions"
assumptions.append(["Parameter", "Value"])
assumptions.append(["Unit Cost", 7.5])

sheet = workbook.create_sheet("Monthly P&L")
sheet.append(["Month", "Units", "Unit Price", "Revenue", "Cost", "Gross Profit"])
months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun"]
for row_index, month in enumerate(months, start=2):
    sheet.cell(row_index, 1, month)
    sheet.cell(row_index, 2, 100 + (row_index - 2) * 10)
    sheet.cell(row_index, 3, 12.0 + (row_index - 2) * 0.5)
    sheet.cell(row_index, 4, f"=B{row_index}*C{row_index}")
    sheet.cell(row_index, 5, f"=B{row_index}*Assumptions!$B$2")
    sheet.cell(row_index, 6, f"=D{row_index}-E{row_index}")

# Two intentional defects: one missing formula and one semantically wrong reference.
sheet["D5"] = None
sheet["F6"] = "=D6+E6"

header_fill = PatternFill("solid", fgColor="1F4E78")
for ws in (assumptions, sheet):
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = Font(color="FFFFFF", bold=True)
    ws.freeze_panes = "A2"
for column in ("C", "D", "E", "F"):
    for cell in sheet[column][1:]:
        cell.number_format = "$#,##0.00"

TARGET.parent.mkdir(parents=True, exist_ok=True)
workbook.save(TARGET)
print(TARGET)


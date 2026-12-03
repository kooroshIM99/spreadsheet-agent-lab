from __future__ import annotations

import json
import re
import shutil
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.formula.translate import Translator
from openpyxl.utils.cell import range_boundaries


CELL_REFERENCE = re.compile(
    r"(?:(?:'([^']+)'|([A-Za-z_][A-Za-z0-9_ .-]*))!)?"
    r"(\$?[A-Z]{1,3}\$?[1-9][0-9]*)"
)
EXCEL_ERRORS = {"#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A"}


def _json_value(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _display(value: Any) -> str:
    if value is None:
        return "<blank>"
    return str(_json_value(value))


@dataclass
class ResolvedEdit:
    sheet: str
    cell: str
    old_value: Any
    new_value: Any
    source_cell: str | None = None

    def public(self) -> dict[str, Any]:
        return {
            "sheet": self.sheet,
            "cell": self.cell,
            "old": _json_value(self.old_value),
            "new": _json_value(self.new_value),
            "source_cell": self.source_cell,
        }


class WorkbookSession:
    """A guarded, auditable editing session over one .xlsx workbook."""

    def __init__(self, input_path: str | Path, output_path: str | Path):
        self._read_only = False
        self.input_path = Path(input_path).resolve()
        self.output_path = Path(output_path).resolve()
        if self.input_path.suffix.lower() != ".xlsx":
            raise ValueError("This baseline accepts .xlsx files only.")
        if not self.input_path.is_file():
            raise FileNotFoundError(self.input_path)
        if self.input_path == self.output_path:
            raise ValueError("Input and output paths must be different.")
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.input_path, self.output_path)
        self.workbook = load_workbook(self.output_path, data_only=False)
        self.cached_workbook = load_workbook(self.output_path, data_only=True)
        self.pending: dict[str, list[ResolvedEdit]] = {}
        self.journal: list[dict[str, Any]] = []
        self.revision = 0
        self.verified_revision = -1

    @classmethod
    def read_only(cls, path: str | Path) -> "WorkbookSession":
        """Load a fresh current-file view with no mutation history or write surface."""
        workbook_path = Path(path).resolve()
        if workbook_path.suffix.lower() != ".xlsx":
            raise ValueError("This baseline accepts .xlsx files only.")
        if not workbook_path.is_file():
            raise FileNotFoundError(workbook_path)
        instance = cls.__new__(cls)
        instance._read_only = True
        instance.input_path = workbook_path
        instance.output_path = workbook_path
        instance.workbook = load_workbook(workbook_path, data_only=False)
        instance.cached_workbook = load_workbook(workbook_path, data_only=True)
        instance.pending = {}
        instance.journal = []
        instance.revision = 0
        instance.verified_revision = -1
        return instance

    @property
    def is_verified(self) -> bool:
        return self.revision > 0 and self.verified_revision == self.revision

    def summary(self) -> dict[str, Any]:
        sheets: list[dict[str, Any]] = []
        for sheet in self.workbook.worksheets:
            formula_count = 0
            nonempty_count = 0
            error_count = 0
            for row in sheet.iter_rows():
                for cell in row:
                    if cell.value is not None:
                        nonempty_count += 1
                    if cell.data_type == "f":
                        formula_count += 1
                    if isinstance(cell.value, str) and cell.value in EXCEL_ERRORS:
                        error_count += 1
            sheets.append(
                {
                    "sheet": sheet.title,
                    "used_range": f"A1:{sheet.cell(sheet.max_row, sheet.max_column).coordinate}",
                    "rows": sheet.max_row,
                    "columns": sheet.max_column,
                    "nonempty_cells": nonempty_count,
                    "formula_cells": formula_count,
                    "literal_error_cells": error_count,
                }
            )
        return {
            "file": self.input_path.name,
            "sheet_count": len(sheets),
            "defined_names": sorted(str(name) for name in self.workbook.defined_names),
            "sheets": sheets,
            "revision": self.revision,
            "verified": self.is_verified,
        }

    def read_range(self, sheet: str, range_ref: str, max_cells: int = 300) -> dict[str, Any]:
        ws = self._sheet(sheet)
        min_col, min_row, max_col, max_row = range_boundaries(range_ref)
        size = (max_col - min_col + 1) * (max_row - min_row + 1)
        if size > max_cells:
            raise ValueError(f"Range has {size} cells; limit is {max_cells}.")
        cached = self.cached_workbook[sheet]
        cells: list[dict[str, Any]] = []
        for row in ws.iter_rows(
            min_row=min_row, max_row=max_row, min_col=min_col, max_col=max_col
        ):
            for cell in row:
                cells.append(
                    {
                        "cell": cell.coordinate,
                        "value": _json_value(cell.value),
                        "cached_value": _json_value(cached[cell.coordinate].value),
                        "kind": "formula" if cell.data_type == "f" else "value",
                        "number_format": cell.number_format,
                    }
                )
        return {"sheet": sheet, "range": range_ref, "cells": cells}

    def formula_patterns(self, sheet: str, range_ref: str, max_cells: int = 500) -> dict[str, Any]:
        ws = self._sheet(sheet)
        min_col, min_row, max_col, max_row = range_boundaries(range_ref)
        size = (max_col - min_col + 1) * (max_row - min_row + 1)
        if size > max_cells:
            raise ValueError(f"Range has {size} cells; limit is {max_cells}.")
        groups: dict[str, list[str]] = {}
        blanks: list[str] = []
        constants: list[str] = []
        for row in ws.iter_rows(
            min_row=min_row, max_row=max_row, min_col=min_col, max_col=max_col
        ):
            for cell in row:
                if cell.data_type == "f":
                    try:
                        # Normalize at a distant anchor so translating formulas from
                        # early rows/columns cannot create artificial #REF! tokens.
                        pattern = Translator(cell.value, origin=cell.coordinate).translate_formula("ZZ10000")
                    except Exception:
                        pattern = str(cell.value)
                    groups.setdefault(pattern, []).append(cell.coordinate)
                elif cell.value is None:
                    blanks.append(cell.coordinate)
                else:
                    constants.append(cell.coordinate)
        return {
            "sheet": sheet,
            "range": range_ref,
            "formula_groups": [
                {"normalized_formula": formula, "count": len(cells), "cells": cells[:40]}
                for formula, cells in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))
            ],
            "blank_cells": blanks[:100],
            "constant_cells": constants[:100],
        }

    def find_cells(
        self,
        query: str,
        sheet: str | None = None,
        search_in: str = "both",
        max_results: int = 80,
    ) -> dict[str, Any]:
        if search_in not in {"values", "formulas", "both"}:
            raise ValueError("search_in must be values, formulas, or both")
        worksheets = [self._sheet(sheet)] if sheet else self.workbook.worksheets
        needle = query.casefold()
        results: list[dict[str, Any]] = []
        for ws in worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    is_formula = cell.data_type == "f"
                    if search_in == "values" and is_formula:
                        continue
                    if search_in == "formulas" and not is_formula:
                        continue
                    if cell.value is not None and needle in str(cell.value).casefold():
                        results.append(
                            {"sheet": ws.title, "cell": cell.coordinate, "value": _json_value(cell.value)}
                        )
                        if len(results) >= max_results:
                            return {"query": query, "results": results, "truncated": True}
        return {"query": query, "results": results, "truncated": False}

    def trace_formula(self, sheet: str, cell: str, max_dependents: int = 80) -> dict[str, Any]:
        ws = self._sheet(sheet)
        formula = ws[cell].value
        if not isinstance(formula, str) or not formula.startswith("="):
            raise ValueError(f"{sheet}!{cell} is not a formula cell")
        precedents: list[dict[str, str]] = []
        for match in CELL_REFERENCE.finditer(formula):
            ref_sheet = match.group(1) or match.group(2) or sheet
            reference = match.group(3).replace("$", "")
            if ref_sheet in self.workbook.sheetnames:
                precedents.append(
                    {
                        "sheet": ref_sheet,
                        "cell": reference,
                        "value": _display(self.workbook[ref_sheet][reference].value),
                    }
                )
        target = cell.replace("$", "").upper()
        dependents: list[dict[str, str]] = []
        for dep_ws in self.workbook.worksheets:
            for row in dep_ws.iter_rows():
                for candidate in row:
                    if candidate.data_type != "f":
                        continue
                    for match in CELL_REFERENCE.finditer(str(candidate.value)):
                        ref_sheet = match.group(1) or match.group(2) or dep_ws.title
                        reference = match.group(3).replace("$", "").upper()
                        if ref_sheet == sheet and reference == target:
                            dependents.append(
                                {"sheet": dep_ws.title, "cell": candidate.coordinate, "formula": candidate.value}
                            )
                            break
                    if len(dependents) >= max_dependents:
                        break
        return {
            "sheet": sheet,
            "cell": cell,
            "formula": formula,
            "precedents": precedents,
            "dependents": dependents,
            "dependents_truncated": len(dependents) >= max_dependents,
        }

    def stage_patch(
        self,
        rationale: str,
        edits: list[dict[str, Any]],
        fills: list[dict[str, str]],
    ) -> dict[str, Any]:
        if self._read_only:
            raise ValueError("This workbook view is read-only")
        if not rationale.strip():
            raise ValueError("A patch rationale is required")
        resolved: list[ResolvedEdit] = []
        seen: set[tuple[str, str]] = set()
        for item in edits:
            ws = self._sheet(item["sheet"])
            cell = ws[item["cell"]]
            expected = item["expected_old"]
            actual = _display(cell.value)
            if expected != actual:
                raise ValueError(
                    f"Stale edit for {ws.title}!{cell.coordinate}: expected {expected!r}, found {actual!r}"
                )
            key = (ws.title, cell.coordinate)
            if key in seen:
                raise ValueError(f"Duplicate target {ws.title}!{cell.coordinate}")
            seen.add(key)
            resolved.append(ResolvedEdit(ws.title, cell.coordinate, cell.value, item["new_value"]))
        for item in fills:
            ws = self._sheet(item["sheet"])
            source = ws[item["source_cell"]]
            if source.data_type != "f":
                raise ValueError(f"Fill source {ws.title}!{source.coordinate} is not a formula")
            min_col, min_row, max_col, max_row = range_boundaries(item["target_range"])
            for row in ws.iter_rows(
                min_row=min_row, max_row=max_row, min_col=min_col, max_col=max_col
            ):
                for target in row:
                    key = (ws.title, target.coordinate)
                    if key in seen:
                        raise ValueError(f"Duplicate target {ws.title}!{target.coordinate}")
                    seen.add(key)
                    translated = Translator(source.value, origin=source.coordinate).translate_formula(
                        target.coordinate
                    )
                    resolved.append(
                        ResolvedEdit(
                            ws.title,
                            target.coordinate,
                            target.value,
                            translated,
                            source.coordinate,
                        )
                    )
        if not resolved:
            raise ValueError("A patch must contain at least one edit or fill")
        if len(resolved) > 2_000:
            raise ValueError("A single patch may change at most 2,000 cells")
        patch_id = uuid.uuid4().hex[:12]
        self.pending[patch_id] = resolved
        return {
            "patch_id": patch_id,
            "rationale": rationale,
            "edit_count": len(resolved),
            "diff": [edit.public() for edit in resolved[:120]],
            "diff_truncated": len(resolved) > 120,
        }

    def apply_patch(self, patch_id: str) -> dict[str, Any]:
        if self._read_only:
            raise ValueError("This workbook view is read-only")
        if patch_id not in self.pending:
            raise ValueError(f"Unknown or already applied patch: {patch_id}")
        resolved = self.pending.pop(patch_id)
        for edit in resolved:
            ws = self.workbook[edit.sheet]
            target = ws[edit.cell]
            if _display(target.value) != _display(edit.old_value):
                raise ValueError(f"Workbook changed after staging at {edit.sheet}!{edit.cell}")
            target.value = edit.new_value
        self.revision += 1
        self.verified_revision = -1
        event = {
            "revision": self.revision,
            "patch_id": patch_id,
            "edits": [edit.public() for edit in resolved],
        }
        self.journal.append(event)
        self._save()
        return {"applied": True, "revision": self.revision, "edit_count": len(resolved)}

    def verify(self) -> dict[str, Any]:
        if self._read_only:
            raise ValueError("This workbook view is read-only")
        self._save()
        reloaded = load_workbook(self.output_path, data_only=False)
        errors: list[str] = []
        suspicious_blanks: list[str] = []
        for ws in reloaded.worksheets:
            for row in ws.iter_rows():
                formula_columns = [cell.column for cell in row if cell.data_type == "f"]
                for cell in row:
                    if isinstance(cell.value, str) and cell.value in EXCEL_ERRORS:
                        errors.append(f"{ws.title}!{cell.coordinate}={cell.value}")
                if len(formula_columns) >= 2:
                    for column in range(min(formula_columns) + 1, max(formula_columns)):
                        candidate = ws.cell(row[0].row, column)
                        if candidate.value is None:
                            suspicious_blanks.append(f"{ws.title}!{candidate.coordinate}")
        changed = [edit for event in self.journal for edit in event["edits"]]
        formula_changes = sum(
            1 for edit in changed if isinstance(edit["new"], str) and edit["new"].startswith("=")
        )
        self.verified_revision = self.revision
        return {
            "file_reopens": True,
            "revision": self.revision,
            "changed_cells": len(changed),
            "formula_changes": formula_changes,
            "literal_formula_errors": errors[:80],
            "suspicious_blanks_between_formulas": suspicious_blanks[:80],
            "verified": self.is_verified,
            "note": "Structural verification is not proof of task correctness; compare claims to the instruction.",
        }

    def _sheet(self, name: str):
        if name not in self.workbook.sheetnames:
            raise ValueError(f"Unknown sheet {name!r}; available: {self.workbook.sheetnames}")
        return self.workbook[name]

    def _save(self) -> None:
        try:
            self.workbook.calculation.fullCalcOnLoad = True
            self.workbook.calculation.forceFullCalc = True
        except AttributeError:
            pass
        self.workbook.save(self.output_path)

    def json_journal(self) -> str:
        return json.dumps(self.journal, ensure_ascii=False, indent=2)

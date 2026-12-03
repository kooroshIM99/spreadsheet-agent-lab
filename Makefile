PYTHON ?= python3

.PHONY: setup test warmup run-warmup grade-warmup

setup:
	$(PYTHON) -m venv .venv
	.venv/bin/python -m pip install --upgrade pip
	.venv/bin/python -m pip install -e '.[dev]'

test:
	$(PYTHON) -m unittest discover -s tests -v

warmup:
	$(PYTHON) scripts/make_warmup.py

run-warmup:
	mkdir -p outputs traces
	$(PYTHON) -m spreadsheet_lab.agent \
		--input warmup/input.xlsx \
		--output outputs/warmup.xlsx \
		--instruction-file warmup/instruction.md \
		--trace traces/warmup.jsonl

grade-warmup:
	$(PYTHON) scripts/grade_warmup.py outputs/warmup.xlsx


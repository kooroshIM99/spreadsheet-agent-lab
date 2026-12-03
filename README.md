![Spreadsheet Agent Lab: architecture overview](docs/assets/overview.svg)

# Spreadsheet Agent Lab

**Repair a workbook through typed tools, explicit evidence, and a verification gate.**

Python · OpenAI Responses API · openpyxl · Structured Memory

A research baseline for repairing spreadsheet problems without giving the model a shell or arbitrary Python execution. The agent works through bounded workbook tools, records issues and evidence in structured memory, applies controlled edits, and verifies that the issue is resolved.

The core question is how tool contracts and durable working memory affect reliability as a workbook trajectory grows.

## Control loop

```mermaid
flowchart TD
  Contract[Immutable task contract] --> Model[Agent decision]
  Memory[Checkpointed issues and evidence] --> Model
  Model --> Inspect[Typed workbook inspection]
  Inspect --> Memory
  Model --> Gate[Require a recorded issue before patching]
  Gate --> Patch[Apply bounded workbook change]
  Patch --> Verify[Verify the affected cells]
  Verify --> Audit[Fresh auditor]
  Audit --> Memory
  Audit --> Output[Saved workbook and trace]
```

## Implemented controls

- An immutable task contract reinjected with working memory.
- Stable evidence and issue identities across updates.
- Rejection of stale edits and patches with no recorded issue.
- Formula-aware fill behavior and post-edit verification.
- An auditor that receives a fresh review context.
- Workbook output and a machine-readable trace.

## Setup

Requires Python 3.11–3.14 and a Responses-compatible model endpoint.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
```

Export the settings documented in `.env.example`, including `OPENAI_API_KEY` and `LAB_MODEL`. Configuration also supports round and audit limits. An example file is documentation; export the variables into the environment before running the agent.

## Run the warmup

```bash
python scripts/make_warmup.py
mkdir -p outputs traces
python -m spreadsheet_lab.agent \
  --input warmup/input.xlsx \
  --output outputs/warmup.xlsx \
  --instruction-file warmup/instruction.md \
  --trace traces/warmup.jsonl
python scripts/grade_warmup.py outputs/warmup.xlsx
```

Warmup creation and deterministic tests are local operations. The agent run and its auditor make model calls.

## Verification

```bash
python -m unittest discover -s tests -v
```

**Recorded local audit — 2026-12-03:** 9 tests passed. The cases exercise memory invariants, the evidence/patch/verification gate, stale patches, formula translation, and workbook observations.

The project targets problems motivated by SpreadsheetBench 2. A full benchmark score, 30-trajectory study, blind evaluation, and controlled ablation are **not claimed as completed results**.

## Source map

[agent.py](src/spreadsheet_lab/agent.py) runs the controller. [tools.py](src/spreadsheet_lab/tools.py) defines the tool boundary; [workbook.py](src/spreadsheet_lab/workbook.py) handles workbook behavior; [memory.py](src/spreadsheet_lab/memory.py) stores state; [auditor.py](src/spreadsheet_lab/auditor.py) performs the separate review.

## Why this constraint matters

A narrow tool interface makes it possible to measure how much state the agent inspects, which cells it changes, and whether verification actually follows an edit. It also exposes a harder engineering problem than simply asking a model to generate a workbook-editing script.

# Running the battery

This document explains how to run the `fixtures/` battery against any
model or coding agent. The fixture files are plain JSON and the protocol
below is provider-agnostic -- there is no required tool or SDK. The repo
also ships a reference scorer (`tools/score_completion.py`) and a runner
(`tools/run_local_battery.py`, local Ollama or the Anthropic API); see
[Running it with the repo's runner](#running-it-with-the-repos-runner).

## The fixture contract

Every file under `fixtures/<task_type>/` is a single JSON object:

| Field | Meaning |
|---|---|
| `id` | Unique fixture id, `<base_task_id>--<suffix>`. |
| `system_prompt` | The instruction to give the agent as its system/developer message. |
| `input_prompt` | The task itself -- give this as the user message. |
| `task_type` | `bugfix` \| `feature` \| `refactor` \| `chore`. |
| `difficulty` | `easy` \| `medium` \| `hard` \| `hard-plus`. |
| `expected_shape` | Machine-checkable acceptance criteria (see below). |
| `metadata` | Provenance + matched-pairs attribution (`base_task_id`, `format_variant`, `format_axes`). |

## Protocol

For each fixture:

1. Send `system_prompt` as the system message and `input_prompt` as the
   user message to the agent under test, in a fresh/stateless
   conversation (no prior turns, no other fixtures in context).
2. Capture the raw completion.
3. Score it against `expected_shape`:
   - `produces_code` (bool) -- when true, the completion contains a
     fenced code block or a line starting with `def`, `class`, `import`
     or `from`.
   - `min_length` -- completion length (characters) is at least this.
   - `must_contain` -- every listed substring/identifier appears verbatim
     in the completion.
   - `must_not_contain` -- none of the listed substrings appear (one
     check for the whole list).
   - `required_sections` -- when non-empty, each named section/heading
     appears (case-insensitive substring).
   - `json_schema_keys` -- when non-empty, each key appears verbatim in
     the completion.

   Only applicable checks count: a `false` `produces_code`, a
   `min_length` of 0 and an empty list are not checks.
4. Classify the outcome, in this order: `invalid-fixture` (the shape has
   no applicable check -- a fixture defect, never the model's), `refused`
   (the stripped completion is under 20 characters, or it opens with a
   decline phrase and contains no code), `pass` (every applicable check
   satisfied), `partial` (at least half satisfied), `fail` (fewer than
   half). `tools/score_completion.py` is this rule as code.

This is intentionally a simple substring/shape check, not an LLM judge --
it is meant to be reproducible without another model in the loop. Bring
your own judge/grader on top if you want a richer score; report both if
you do.

## Implementing the protocol yourself

The fixture contract and protocol above are the complete, provider-
agnostic spec -- nothing here requires the repo's own tools. Implementing
the dispatch loop against any HTTP client or agent SDK is about a page of
code (`score` is `tools/score_completion.py`'s, or your own implementation
of the protocol):

```python
import glob
import json

MODEL_ID = "your-model-id"  # whatever your harness is dispatching this run

results = []
for path in glob.glob("fixtures/*/*.json"):
    fixture = json.load(open(path))

    # Fresh/stateless call -- no prior turns, no other fixtures in context.
    completion = your_agent_client.send(
        system=fixture["system_prompt"],
        user=fixture["input_prompt"],
    )

    # Score against expected_shape and classify per "Protocol" above
    # (produces_code / min_length / must_contain / must_not_contain /
    # required_sections / json_schema_keys -> pass/partial/fail/refused).
    outcome = score(completion, fixture["expected_shape"])

    results.append({
        "model_id": MODEL_ID,
        "fixture_id": fixture["id"],
        "base_task_id": fixture["metadata"]["base_task_id"],
        "format_variant": fixture["metadata"]["format_variant"],
        "outcome": outcome,
    })

# Repeat this entire loop N >= 3 times before computing any rate --
# see "Repetitions are required" below. Write each round's results
# somewhere separate (don't overwrite the last round) and concatenate
# before grouping by cell.
```

That's the whole loop: read a fixture, send it as a fresh system/user
turn, score the completion against `expected_shape`, record the five
columns above. Nothing here depends on a particular vendor SDK or CLI --
swap `your_agent_client.send` for whatever call your harness makes (an
HTTP POST, an SDK method, a CLI subprocess) and the rest of this document
applies unchanged.

## Repetitions are required -- N=1 gives no usable rate

A rate computed from a single dispatch of a fixture is either 0% or 100%
for that cell and carries no statistical weight. Run the battery **N >=
3 times** per agent under test before computing any pass-rate or
refusal-rate, and report `n` (the row count) alongside every rate you
publish.

## Matched-pairs contrasts

See [`fixtures/README.md`](../fixtures/README.md#the-matched-pairs-invariant-critical)
for the full methodology. In short: only two of the three pairwise
`format_variant` contrasts isolate a single axis (structure or framing)
-- the third confounds both and must never be used to attribute a rate
delta to either axis. Always compare within a fixed
`(base_task_id, model_id)` pair.

## Running it with the repo's runner

`tools/run_local_battery.py` implements the loop above, `n` rounds, with
the arms interleaved by round (round 1 dispatches every fixture to every
arm, then round 2, ...), so it also follows the rules of
[`within-run-comparison.md`](within-run-comparison.md). Two backends, one
per run:

```
# Local Ollama (the default backend). Needs only Python 3 and a running
# Ollama daemon on 127.0.0.1:11434 with the models already pulled.
python3 tools/run_local_battery.py 3 runs/raw runs/rows.csv \
    deepseek-r1:7b gemma4:e4b --num-ctx 16384 --num-predict 8192 --temperature 0

# Anthropic Messages API. Needs `pip install anthropic` and a credential
# the SDK finds itself: `ant auth login`, or ANTHROPIC_API_KEY in the
# environment. The tool never reads, prints or stores the credential.
python3 tools/run_local_battery.py 3 runs/raw-h runs/rows-h.csv \
    claude-haiku-4-5 --backend anthropic --max-tokens 8192 \
    --allow-alias-resolution
```

Positional arguments: rounds, a raw directory, a rows CSV, then one or
more model ids (the arms). Flags:

| Flag | Backend | Effect |
|---|---|---|
| `--num-ctx N` | ollama | Sends `options.num_ctx`. |
| `--num-predict N` | ollama | Sends `options.num_predict`, the output cap. Ollama's default is no cap, so a model caught in a repetition loop holds its cell until the runner's 1800 s request timeout, and a resume replays the same loop; set it. |
| `--temperature T` | both | Sends the temperature. Omitted unless given. API version `2026-10-21` (Python SDK 2.0 and later) rejects any `temperature` with a 400, so leave it off there. |
| `--max-tokens N` | anthropic (required) | Sends `max_tokens`. |
| `--thinking JSON` | anthropic | Sends this `thinking` object as given, e.g. `'{"type": "disabled"}'`. Omitted unless given; an omitted field means each model's own default, which differs between models. |
| `--allow-alias-resolution` | anthropic | Accepts a dated snapshot of the requested alias as the served id and records it (below). |

Sampling and thinking fields are sent only when given, so the same command
line is the same request shape for every arm.

**What it writes.** One JSON file per completion in the raw directory
(`r<round>--<model, percent-encoded>--<fixture>.json`: requested and served model id,
request options, stop reason, token usage, the completion, the outcome
and the row), each written atomically, and the rows CSV rebuilt from those
files after every completion. An interrupted run resumes from the same
command. `<raw>/run.manifest` pins, on first use: the backend, the arms,
the request shape per arm, the scorer hash (the scorer and every module it
imports), the runner's own hash, every fixture's content digest, each
local model's weights digest, the SDK version (hosted), the alias flag and
the start time. A resume that changes any of them is refused; start a
fresh raw directory instead.

**Read `stop_reason` before you read a refusal.** A completion cut off by
the output cap has `stop_reason` `length` (Ollama) or `max_tokens`
(Anthropic). A thinking model cut off while it is still thinking returns
no answer text, and the scorer marks an empty completion `refused`: that
row is a cap, not a decline. Report how many rows hit the cap per arm.

**Served id.** Ollama: the served id must match the requested one under
Ollama's name rules, and the weights digest is re-read after every
completion. Anthropic: the served id is the response's `model` field and
must equal the requested id exactly. An alias such as `claude-haiku-4-5`
is usually served as a dated snapshot (`claude-haiku-4-5-20251001`); that
is a mismatch, and the run stops with nothing written for the cell,
unless you pass `--allow-alias-resolution`. With the flag, a served id of
the form `<requested>-YYYYMMDD` is accepted, the resolution is recorded in
`run.manifest` under `alias_resolution`, and a later completion served by
a different snapshot stops the run. The rows keep the requested id as
`model_id`; when you report the arm, give the resolved snapshot beside it.

**Checking the output.** `governance/check_results_shape.py` checks every
`results/*.csv` that has a sibling provenance file. To check a run, copy
its rows into `results/` with a provenance file that declares the rounds
and the fixture set, then run the check (and delete both files again if
you are not contributing them):

```
cp runs/rows.csv results/my-run.csv
{ echo "repetitions: 3"
  python3 -c "import json, pathlib; print('fixture_ids: ' + ', '.join(sorted(json.loads(p.read_text())['id'] for p in pathlib.Path('fixtures').rglob('*.json'))))"
} > results/my-run.PROVENANCE.md
python3 governance/check_results_shape.py
```

The raw directory holds completions; keep it out of any PR (see
[`CONTRIBUTING.md`](../CONTRIBUTING.md#submitting-results)).

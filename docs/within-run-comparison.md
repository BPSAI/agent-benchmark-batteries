# Within-run comparison -- comparing two or more models in one run

This is the Drop 3 method kit. It is about one question: when you put
two or more models side by side on the same battery, what has to be true
for the difference you see to belong to the models and not to the day you
ran them, the harness you ran them through, or the grader that scored
them. The method is model-agnostic. The arms that happened to run in the
worked example (Sonnet 5.5, Sonnet 5, Haiku 4.5 and GPT 6.1 Sol) are
there to show the method at work, and nothing on this page ranks them.

Read [`running-the-battery.md`](running-the-battery.md) first for the base
dispatch protocol and [`drop2-method-power-math.md`](drop2-method-power-math.md)
for the paired, clustered analysis recipe this page reuses.

## Sections

1. [What "within-run" means](#what-within-run-means)
2. [The four things that must be shared](#the-four-things-that-must-be-shared)
3. [The sibling control](#the-sibling-control)
4. [Repetitions](#repetitions)
5. [Reporting intervals, and when to claim direction only](#reporting-intervals-and-when-to-claim-direction-only)
6. [What invalidates a comparison](#what-invalidates-a-comparison)
7. [Cross-run parity](#cross-run-parity)
8. [Worked example: what ran and what it can and cannot support](#worked-example-what-ran-and-what-it-can-and-cannot-support)
9. [Reproduce it against your own agents](#reproduce-it-against-your-own-agents)

## What "within-run" means

A within-run comparison dispatches every arm from one session, against one
battery, through one harness build, and scores every row with one grader.
Arms are interleaved by round: round 1 dispatches every arm, then round 2
dispatches every arm, and so on. The alternative, finishing all rounds of
one arm before starting the next, puts the arms on different clocks, and
any vendor-side change, rate limit, or load shift that lands in between is
now confounded with the model.

A cross-run comparison is not worthless. It is a different instrument with
a wider error you cannot see. If you only have rows from two separate runs,
say so in the same sentence as the number.

## The four things that must be shared

Write each one down in a run manifest before the first dispatch, and
reread it before you publish.

- **Same date.** All arms dispatched in one session. Record the date and
  the start time of each round. "Same week" is not same-date.
- **Same battery.** The same fixture files, byte for byte. Hash the
  fixture set (every file path and its bytes, path-sorted) and record the
  hash. A cut that drops a fixture for one arm only is a different battery.
- **Same harness pin.** The same dispatch code at one commit, with a clean
  working tree at every round. Record the commit and check it before each
  round, and refuse to dispatch if it moved.
- **Same grader.** One scorer, identified by content (a hash of the scorer
  and of its checks), not by a version string. If you rescore, rescore every
  arm from every round, not the arm you were curious about.

Two more things must match even though they are not on the list people
remember. The **request shape** has to be the same wherever the models
support the same shape: output cap, temperature, and the thinking or effort
field. When a model cannot take a shape the others take, write the
difference into the manifest. And record **requested versus served**
model id on every row. A request for an alias can be served by a dated
snapshot, and a run where requested and served disagree is a run where the
arm is not the thing you named.

## The sibling control

A sibling control is an arm you already have a number for, re-dispatched in
the same run as the new arm. Pick a model with a previously published row
on the same battery, add it to the panel, and run it under exactly the
conditions of the new arms.

It buys you one specific thing. When the new arm differs from your old
number for some other model, you cannot tell whether the model changed or
the instrument did. The sibling control separates the two. If the
re-dispatched sibling reproduces its earlier row within sampling noise, the
instrument held and a difference involving the new arm is more likely the
model. If it does not, you have learned that the day, the harness or the
grader moved, and you have learned it before publishing a claim built on
the difference. Either result is worth having, and the control costs one
extra arm.

Two limits. A sibling that matches says the instrument held for that
model, not for every model. And a sibling needs the same n as the arms it
guards, or its agreement is noise matching noise.

## Repetitions

The rule from [`running-the-battery.md`](running-the-battery.md) carries
over without change: run every cell **n >= 3** times before computing a
rate, and report n with every rate. A cell is one
`(model_id, base_task_id, format_variant)` combination. A single dispatch
of a fixture is 0% or 100% for that cell and carries no weight.

Three consequences for a comparison:

- Every arm gets the same round count. If a spending cap halts a round,
  halt it for every arm together, which is what interleaving by round gives
  you for free. A cheap arm that ran five rounds beside an expensive one
  that ran four is a comparison of different sample sizes.
- Rounds are repeats of the same fixtures. They sharpen each fixture's
  estimate. They do not add independent base tasks, so they do not shrink
  the cluster count the interval is built on. See the power section of
  [`drop2-method-power-math.md`](drop2-method-power-math.md).
- Below n = 3 for any cell, publish the rows and no rate. This repo
  ships rows, never pre-aggregated rates.

## Reporting intervals, and when to claim direction only

For a difference between two arms, use the recipe in
[`drop2-method-power-math.md`](drop2-method-power-math.md): collapse rounds
to one pass rate per `(model, fixture)`, pair the two arms per fixture,
average within `base_task_id`, then take the mean and standard error of the
cluster means and a Student-t interval on `k - 1` degrees of freedom. Row-level
intervals overstate your precision, because the three format variants of a
base task are not independent evidence. Report `k` next to every interval.

Then pick the strongest claim the interval supports, and stop there:

| What the numbers show | What you may say |
|---|---|
| n < 3 in any cell | Nothing about a rate. Publish rows. |
| Interval excludes zero | A difference of that size and sign on this fixture set, with the interval and `k`. |
| Interval includes zero, cluster means not all zero | Direction only: which arm was ahead on the paired means, stated with the interval, and the sentence "no difference is established." No ranking. |
| Every cluster mean is zero (a saturated set) | That the battery did not separate these arms. No direction, because there is none to report. A harder battery is the next step. |

Direction-only is a statement about the sign of a mean. It is not a ranking,
it is not "probably better," and it should not appear in a headline. Cuts of
a battery are separate instruments and are never pooled into one number.
Compare within a cut, or say plainly which cuts a figure covers.

## What invalidates a comparison

Any one of these, and the comparison goes back to rows with no claim:

- **Cross-date.** Arms dispatched on different days, or in different
  sessions on the same day. The sibling control tells you how much that
  mattered once. Without one, you do not know.
- **Different cuts.** Arms scored on different fixture subsets, or a cut
  where one arm lost rows (a timeout, a cap, a refusal handled differently)
  and the others did not. Do not compare on the intersection: list the
  dropped fixtures per arm and refuse the comparison until every arm is scored
  on the same fixtures.
- **A different effort or thinking shape.** One arm with the reasoning field
  present and another with it absent is a different condition, whatever you
  call the arms. And omitting the field is not the same as turning it off
  on every model: see [`drop2-run-conditions.md`](drop2-run-conditions.md).
  Record the shape sent and the effective regime per arm.
- **A changed grader.** A scorer edit between arms or between rounds, or a
  rescore of some rows and not others. If the grader changes, rescore
  everything from raw completions, or start over.
- **A moved harness pin or a dirty tree.** The dispatch code is part of the
  instrument.
- **Requested and served model ids that disagree**, or a model id that
  changed mid-run. The one exception is an alias served as its dated
  snapshot on every row, with the resolution accepted and recorded, as
  section 9 describes.
- **Unequal rounds across arms.**

## Cross-run parity

Two separate runs may be compared as if they were one run only when the
comparison is **same-day** and a **parity check** proves the pinned code
paths and the fixtures identical. Without the proof, the comparison is
cross-run and every invalidation rule above applies in full.

**Hash and compare, between the two runs' pins:**

- the dispatch engine (the code that sequences fixtures and rounds)
- the scorer, and the grader checks it applies
- the dispatch code that builds and sends each request
- the row serialization code (what a row records and how)
- the fixtures tree (hash every fixture file's path and bytes, path-sorted)

Hash the run artifacts as well as the source: the check is on what each
run actually used, not on what its manifest says it used.

**What must also match:**

- the fixture ids, as sets, with no fixture present in one run only
- the rounds per fixture
- n per cell, for every cell you will compare
- the effort and thinking shape, recorded the same way on every row
  (shape sent, and the effective regime)

If any hash differs, or any item above differs, the comparison is
cross-run. You can still publish both runs' rows. You cannot publish a
difference between them as a within-run result. Re-dispatch the arms in one
run, or say plainly that the comparison is cross-run and carries the
instrument error you cannot see.

## Worked example: what ran and what it can and cannot support

On 2026-09-29 the maintainers dispatched three arms together, five rounds
per fixture, interleaved by round: Sonnet 5.5, Sonnet 5 and Haiku 4.5.
Sonnet 5 was the sibling control, because it already had a published row on
the same kind of battery. One harness pin and one grader covered all three
arms, and the working tree was checked clean before every round. The two
Sonnet arms' requested and served model ids matched on every row. The Haiku
4.5 arm was requested by its alias and served the alias's dated snapshot on
every row. Under section 2 that is a disagreement, so the Haiku arm stands
only with the alias resolution accepted and recorded, as the runner's
`--allow-alias-resolution` does. With that accepted, this is a within-run
comparison in the sense of this page.

The same day, GPT 6.1 Sol was dispatched on the same cuts, five rounds per
fixture, in a **separate run on a different harness pin**. It is **comparable
under the parity check** above, and only under it: the two pins differ, so
the pin itself proves nothing, and the comparison rests on the hashes. The
dispatch engine, scorer, dispatch code, row serialization and fixtures tree
were identical at both pins (verified by hashing the run artifacts), the
fixture ids were the same 31, the rounds per fixture were the same five, and
n per cell matched. Had any one of those differed, the same pair of runs
would be a cross-run comparison and the first correction would be to
re-dispatch it inside one run with the others.

The production fixture set those runs used is not the 30 fixtures in this
repo and has no matched-pairs variant structure, so none of their rows map
to this repo's shape, and the repo does not invent a mapping.

**A protocol demonstration, and the worked counter-example.**
[`results/drop3-local-protocol-demo.csv`](../results/drop3-local-protocol-demo.csv)
holds 180 rows (60 cells, n = 3, two local arms, this repo's 30 fixtures, no
API spend). It shows the protocol and the five-column shape working end to
end. It is **not** a within-run comparison and no reference comparison is
claimed from it, because it broke the rules on this page in four ways: arm A
ran to completion before arm B started (not interleaved by round, so model
and run order are confounded); the server-side context differed between the
arms (32768 versus 16384 tokens); each arm ran at its own model's default
sampling, and those defaults differ; and the served model id was never
captured, so requested-versus-served was never checked. Every one of the 180
rows is `pass`, so the battery did not separate the arms. That is a finding
about the fixtures' discriminating power under the substring scorer, not about
either model, and it is the saturated-set row of the reporting table: no
interval, no direction. The provenance file beside the CSV lists the same
points. Use it as the example of what to fix before you trust your own run.

## Reproduce it against your own agents

Everything below is provider-agnostic. Replace `dispatch` with whatever
call your agent makes.

1. **Write the manifest first.** Arms (model id as requested, plus the
   request shape you will send), date, harness commit, fixture-set hash,
   grader hash, rounds, and the cap that applies to every arm together.
   Include a sibling-control arm if you have an earlier row to check.
2. **Pin and check.** Refuse to start a round if the harness commit moved
   or the tree is dirty.
3. **Dispatch interleaved.** For each round, for each fixture, for each arm,
   one fresh stateless call. Write each round to its own file.
4. **Score once, with one grader.** Five columns per row
   (`model_id, fixture_id, outcome, format_variant, base_task_id`), plus the
   served model id in a private log you keep for the requested-versus-served
   check.
5. **Check before you compare.** Every arm has the same round count; served
   equals requested on every row; no arm lost rows the others kept.
6. **Count n per cell, then analyze.** The sketch below computes n per cell
   and the paired, clustered difference between two arms.

```python
import csv
import math
from collections import defaultdict
from statistics import mean, stdev

rows = list(csv.DictReader(open("results/your-run.csv")))

# n per (model, base task, variant) cell -- every one must be >= 3.
n = defaultdict(int)
for r in rows:
    n[(r["model_id"], r["base_task_id"], r["format_variant"])] += 1
assert min(n.values()) >= 3, "fewer than 3 rows in some cell: publish rows, not rates"

def fixture_rate(model):
    """Collapse rounds: one pass rate per fixture for this model."""
    acc = defaultdict(list)
    for r in rows:
        if r["model_id"] == model:
            acc[(r["base_task_id"], r["fixture_id"])].append(r["outcome"] == "pass")
    return {k: sum(v) / len(v) for k, v in acc.items()}

def paired_cluster_delta(model_a, model_b, expected):
    """expected: the (base_task_id, fixture_id) keys of the WHOLE battery."""
    a, b = fixture_rate(model_a), fixture_rate(model_b)
    for model, got in ((model_a, a), (model_b, b)):
        if got.keys() != set(expected):  # both arms omitting a fixture is still incomplete
            raise ValueError(f"{model} does not cover the whole battery: "
                             f"missing {sorted(set(expected) - got.keys())}")
    reps = {m: {k: sum(1 for r in rows if r["model_id"] == m and
                      (r["base_task_id"], r["fixture_id"]) == k) for k in expected}
            for m in (model_a, model_b)}
    if len({n for per in reps.values() for n in per.values()}) != 1:
        raise ValueError("unequal repetition counts across fixtures or arms")
    if a.keys() != b.keys():  # never silently intersect: that is a different battery
        raise ValueError(
            f"arms scored on different fixtures; dropped for {model_a}: "
            f"{sorted(b.keys() - a.keys())}, dropped for {model_b}: "
            f"{sorted(a.keys() - b.keys())}. Refusing the comparison.")
    clusters = defaultdict(list)
    for key in a.keys():
        clusters[key[0]].append(a[key] - b[key])
    d = [mean(v) for v in clusters.values()]  # one number per base task
    k = len(d)
    se = stdev(d) / math.sqrt(k) if k > 1 else float("nan")
    return mean(d), se, k  # interval: mean +/- t(0.975, k-1) * se; report k
```

Build `expected` from the fixture files, not from the rows, so a fixture
every arm lost still counts as missing:

```python
import json, pathlib
expected = [(fx["metadata"]["base_task_id"], fx["id"])
            for fx in (json.loads(p.read_text()) for p in pathlib.Path("fixtures").rglob("*.json"))]
```

If every cluster mean is zero, `se` is zero and no interval exists: the
battery did not separate your arms, so say that and get harder fixtures.
Otherwise apply the reporting table above.

**With the repo's runner.** `tools/run_local_battery.py` does steps 3 and
4 and most of 1, 2 and 5 for local Ollama models and for the Anthropic
Messages API. Its flags, outputs and checks are in
[`running-the-battery.md`](running-the-battery.md#running-it-with-the-repos-runner).
For example:

```
python3 tools/run_local_battery.py 3 runs/raw runs/rows.csv \
    deepseek-r1:7b gemma4:e4b --num-ctx 16384 --num-predict 8192 --temperature 0
python3 tools/run_local_battery.py 3 runs/raw-h runs/rows-h.csv \
    claude-haiku-4-5 --backend anthropic --max-tokens 8192 \
    --allow-alias-resolution
```

What it covers: the arms interleaved by round; one stateless call per
fixture per arm per round; one grader for every row; and a run manifest
(`<raw>/run.manifest`) written before the first dispatch, pinning the
arms, the request shape sent to each arm, the scorer hash, the runner's
own hash, each fixture's content digest and each local model's weights
digest, so a resume that changes any of them is refused. It also checks
requested against served id on every row and stops on a mismatch with
nothing written for that cell. For a hosted alias served as a dated
snapshot, `--allow-alias-resolution` accepts the snapshot, records the
resolution in the manifest and refuses a different snapshot later in the
run. Without the flag, that is the requested-versus-served disagreement
of section 2 and the run stops.

What it leaves to you: the git commit and a clean tree (it pins its own
file's hash, not the repo's commit, so record `git rev-parse HEAD` and
`git status --porcelain` yourself); the date and each round's start time
(it records the run's start, each completion's time, and prints each
round's end); the spending cap; the sibling-control arm; and the fixture
hash in the form section 2 describes (it pins a digest of each fixture's
content fields, not one hash of file paths and bytes).

Anything you publish from this should carry the manifest, the row file, and
the n per cell. If you want it in this repo, the contribution rules are in
[`CONTRIBUTING.md`](../CONTRIBUTING.md#submitting-results).

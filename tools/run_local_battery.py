"""Run the fixtures against two or more models, N rounds, write raw + scored rows.

usage: run_local_battery.py ROUNDS RAW_DIR ROWS_CSV MODEL_ID [MODEL_ID ...]
       [--backend ollama]    [--num-ctx N] [--num-predict N] [--temperature T]
       [--backend anthropic] --max-tokens N [--temperature T] [--thinking JSON]
                             [--allow-alias-resolution]

Two backends, one per run. `ollama` (the default) calls a local Ollama daemon
at 127.0.0.1:11434. `anthropic` calls the Anthropic Messages API through the
`anthropic` SDK (`pip install anthropic`), imported only when that backend is
chosen. The SDK resolves the credential itself (its own environment variable
or an `ant auth login` profile); this tool never reads, prints or stores one.

Stateless request per completion (system_prompt as system, input_prompt as
the one user turn). With more than one model the arms are interleaved: every
round dispatches every arm, fixture by fixture, so the arms share the same
clock. Sampling and thinking fields are only sent when given on the command
line; whatever was (or was not) sent is recorded in the run manifest's
request_shape and in each raw file, with the requested and the served id.

RAW_DIR is the source of truth: each completion is written there atomically
(temp then rename) and ROWS_CSV is rebuilt from the raw files after every
completion, so an interruption can neither skip a completion nor leave a row
without its raw file. Raw completions stay in RAW_DIR; ROWS_CSV receives the
five-column rows only.

One RAW_DIR is one run. RAW_DIR/run.manifest (JSON) pins, on first use:
the backend, the model panel, the request shape per arm, the scorer hash (the
scorer and every local module it imports), the runner's own hash, every
fixture's digest, each model's weights digest (Ollama; a hosted model has
none), the client description (SDK version) and the alias flag; it also
records the start time. A later invocation that changes any pinned field is
refused, so a CSV rebuilt from RAW_DIR is always a single interleaved run.
Any edit to this file, even whitespace, changes the runner hash: an existing
RAW_DIR cannot be resumed by an edited runner and needs a fresh directory.

Served id. Ollama: after every completion the weights digest is re-read
before the row is written, so a pull that replaces the weights mid-run stops
the run with no tainted row, and the served id must match the requested one
under Ollama's name rules. Anthropic: the served id is the response's `model`
field and must equal the requested id exactly. A request for an alias that is
served as a dated snapshot (`<requested>-YYYYMMDD`) is a mismatch and is
refused, unless --allow-alias-resolution is given; then the resolution is
recorded in run.manifest under alias_resolution, and a later completion
served by any other snapshot stops the run. Two arms that name the same
model are refused.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import sys
import time
import types
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

from score_completion import score

ROOT = Path(__file__).resolve().parent.parent
HOST = "http://127.0.0.1:11434"
COLUMNS = ["model_id", "fixture_id", "outcome", "format_variant", "base_task_id"]
RUN_MANIFEST = "run.manifest"
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\Z")
TOOLS = Path(__file__).resolve().parent
# The scorer and every local module it imports: a change to any of them is a
# different grader. A test parses score_completion.py's imports to keep this
# list complete.
SCORER_FILES = ("score_completion.py", "shape_rules.py")


def _files_sha256(names) -> str:
    h = hashlib.sha256()
    for name in sorted(names):
        h.update(name.encode() + b"\0" + (TOOLS / name).read_bytes() + b"\0")
    return h.hexdigest()


SCORER_SHA256 = _files_sha256(SCORER_FILES)
RUNNER_SHA256 = _files_sha256(("run_local_battery.py",))
DEFAULT_REGISTRY = "registry.ollama.ai/"


def _post(path: str, payload: dict) -> dict:
    req = urllib.request.Request(
        HOST + path, json.dumps(payload).encode(), {"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=1800) as resp:
        return json.load(resp)


class OllamaClient:
    backend = "ollama"
    allow_alias_resolution = False

    def describe(self) -> dict:
        return {"backend": self.backend}

    def request_shape(self, model: str, options: dict) -> dict:
        return {"model": model, "options": options} if options else {"model": model}

    def served_matches(self, requested: str, served: str) -> bool:
        return _same_model(requested, served)

    def chat(self, model: str, system: str, user: str, options: dict) -> dict:
        body = {
            "model": model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if options:
            body["options"] = options
        reply = _post("/api/chat", body)
        return {
            "content": reply["message"]["content"],
            "served_model": reply.get("model", ""),
            "stop_reason": reply.get("done_reason"),
            "usage": {
                "input_tokens": reply.get("prompt_eval_count"),
                "output_tokens": reply.get("eval_count"),
            },
        }

    def digest(self, model: str) -> str:
        """The local weights' digest for this tag, from /api/tags."""
        req = urllib.request.Request(HOST + "/api/tags")
        with urllib.request.urlopen(req, timeout=60) as resp:
            tags = json.load(resp).get("models", [])
        want = _normalize_name(model)
        for t in tags:
            if want in (_normalize_name(t.get("name", "")), _normalize_name(t.get("model", ""))):
                return t.get("digest", "")
        sys.exit(f"refusing: {model!r} is not in the local model list")

    def show(self, model: str) -> dict:
        info = _post("/api/show", {"model": model})
        return {
            "parameters": info.get("parameters", ""),
            "details": info.get("details", {}),
        }


HOSTED_DIGEST = "n/a: hosted model, no weights digest; the served id is checked instead"


class AnthropicClient:
    """The Anthropic Messages API through the `anthropic` SDK. The SDK is
    imported on first use, so the Ollama path and CI need no SDK, and the
    zero-argument client resolves the credential by the SDK's own rules."""

    backend = "anthropic"

    def __init__(self, sdk_client=None, allow_alias_resolution: bool = False):
        self._client = sdk_client
        self._sdk_version = "injected" if sdk_client is not None else None
        self.allow_alias_resolution = allow_alias_resolution

    def _sdk(self):
        if self._client is None:
            try:
                import anthropic
            except ImportError:
                sys.exit("refusing: --backend anthropic needs the SDK: pip install anthropic")
            self._client = anthropic.Anthropic()
            self._sdk_version = getattr(anthropic, "__version__", "unknown")
        return self._client

    def describe(self) -> dict:
        self._sdk()
        return {"backend": self.backend, "sdk_version": self._sdk_version}

    def request_shape(self, model: str, options: dict) -> dict:
        return {"model": model, **options}

    def served_matches(self, requested: str, served: str) -> bool:
        if served == requested:
            return True
        return self.allow_alias_resolution and bool(
            re.fullmatch(re.escape(requested) + r"-\d{8}", served)
        )

    def chat(self, model: str, system: str, user: str, options: dict) -> dict:
        resp = self._sdk().messages.create(
            model=model,
            system=system,
            messages=[{"role": "user", "content": user}],
            **options,
        )
        usage = getattr(resp, "usage", None)
        return {
            "content": "".join(
                b.text for b in resp.content if getattr(b, "type", "") == "text"
            ),
            "served_model": resp.model,
            "stop_reason": getattr(resp, "stop_reason", None),
            "usage": {
                "input_tokens": getattr(usage, "input_tokens", None),
                "output_tokens": getattr(usage, "output_tokens", None),
            },
        }

    def digest(self, model: str) -> str:
        return HOSTED_DIGEST

    def show(self, model: str) -> dict:
        return {"backend": self.backend, "sdk_version": self._sdk_version}


def _slug(model: str) -> str:
    """Injective filename encoding of the exact model id (percent-encoding)."""
    return urllib.parse.quote(model, safe="")


def _raw_path(raw_dir: Path, rnd: int, model: str, fid: str) -> Path:
    return raw_dir / f"r{rnd}--{_slug(model)}--{fid}.json"


def _fixture_sha256(fx: dict) -> str:
    keys = ("id", "system_prompt", "input_prompt", "expected_shape", "metadata")
    return hashlib.sha256(
        json.dumps({k: fx[k] for k in keys}, sort_keys=True).encode()
    ).hexdigest()


def _manifest(fx: dict, options: dict) -> dict:
    return {
        "fixture_sha256": _fixture_sha256(fx),
        "options": options,
        "scorer_sha256": SCORER_SHA256,
    }


def _check_existing(path: Path, model: str, manifest: dict) -> None:
    """Refuse to resume into a raw file made by a different id or a different run setup."""
    stored = json.loads(path.read_text())
    if stored.get("requested_model") != model:
        sys.exit(
            f"refusing: {path.name} holds requested_model "
            f"{stored.get('requested_model')!r}, not {model!r}"
        )
    old = stored.get("manifest", {})
    for field in ("fixture_sha256", "options", "scorer_sha256"):
        if old.get(field) != manifest[field]:
            sys.exit(
                f"refusing to resume: manifest field {field!r} differs from the stored "
                f"one in {path.name}"
            )


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def _normalize_name(name: str) -> str:
    """Ollama's own name rules: the default registry and `library/` namespace
    are implied, names compare case-insensitively, and a missing tag is
    `:latest`."""
    n = name.strip().lower()
    if n.startswith(DEFAULT_REGISTRY):
        n = n[len(DEFAULT_REGISTRY):]
    if n.startswith("library/"):
        n = n[len("library/"):]
    last = n.rsplit("/", 1)[-1]
    return n if ":" in last else n + ":latest"


def _same_model(requested: str, served: str) -> bool:
    """Ollama echoes the requested id, so this mainly catches a proxy that
    rewrites it. The weights digest, re-read every round, is what pins the
    weights."""
    return _normalize_name(requested) == _normalize_name(served)


def _raw_files(raw_dir: Path) -> list[Path]:
    return list(raw_dir.glob("*.json"))


def _check_run(raw_dir: Path, run_manifest: dict) -> None:
    """One RAW_DIR is one run: the backend, alias flag, client, panel, options,
    scorer and runner hashes, fixture digests and model weights digests are
    pinned on first use. Arms added later were never interleaved with the
    first ones, and a tag whose weights changed is a different arm."""
    path = raw_dir / RUN_MANIFEST
    if not path.exists():
        if _raw_files(raw_dir):
            sys.exit(
                f"refusing: {raw_dir} holds raw files but no {RUN_MANIFEST}; "
                "start a fresh RAW_DIR"
            )
        _write_atomic(path, json.dumps(run_manifest, indent=1, sort_keys=True))
        return
    stored = json.loads(path.read_text())
    for field in (
        "backend",
        "allow_alias_resolution",
        "client",
        "models",
        "options",
        "scorer_sha256",
        "runner_sha256",
        "fixture_digests",
        "model_digests",
    ):
        if stored.get(field) != run_manifest[field] and field == "fixture_digests":
            old, new = stored.get(field) or {}, run_manifest[field]
            changed = sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))
            sys.exit(
                f"refusing to resume: run fixture_digests differ from {path.name} "
                f"for {changed}; start a fresh RAW_DIR"
            )
        if stored.get(field) != run_manifest[field]:
            what = "digest" if field == "model_digests" else field
            sys.exit(
                f"refusing to resume: run {what} differs from {path.name} "
                f"({stored.get(field)!r} != {run_manifest[field]!r}); "
                "start a fresh RAW_DIR"
            )


def _pin_alias(raw_dir: Path, model: str, served: str) -> None:
    """Record an alias's served snapshot in run.manifest on first sight, and
    refuse any later completion served by a different one."""
    path = raw_dir / RUN_MANIFEST
    stored = json.loads(path.read_text())
    pins = stored.setdefault("alias_resolution", {})
    if model not in pins:
        pins[model] = served
        _write_atomic(path, json.dumps(stored, indent=1, sort_keys=True))
    elif pins[model] != served:
        sys.exit(
            f"refusing: alias {model!r} resolved to {pins[model]!r} earlier in this run "
            f"and to {served!r} now; nothing written for this cell; start a fresh RAW_DIR"
        )


def rebuild_csv(raw_dir: Path, rows_csv: Path, models) -> None:
    """Rewrite rows_csv from every raw file in raw_dir (sorted, atomic).
    A raw file whose arm is outside the run's panel is refused, not mixed in."""
    raws = [json.loads(p.read_text()) for p in _raw_files(raw_dir)]
    foreign = sorted({r["requested_model"] for r in raws} - set(models))
    if foreign:
        sys.exit(f"refusing: {raw_dir} holds raw files for arms outside this run: {foreign}")
    raws.sort(key=lambda r: (r["requested_model"], r["round"], r["row"][1]))
    tmp = rows_csv.with_name(rows_csv.name + ".tmp")
    with tmp.open("w", newline="") as out:
        w = csv.writer(out, lineterminator="\n")
        w.writerow(COLUMNS)
        w.writerows(r["row"] for r in raws)
    os.replace(tmp, rows_csv)


def _guard_unbacked_csv(raw_dir: Path, rows_csv: Path) -> None:
    """Refuse when any existing CSV row has no raw file behind it (a rebuild would drop it)."""
    if not rows_csv.exists():
        return
    backed = Counter(
        tuple(json.loads(p.read_text())["row"][:2]) for p in _raw_files(raw_dir)
    )
    have = Counter(
        (r["model_id"], r["fixture_id"]) for r in csv.DictReader(rows_csv.open())
    )
    missing = sorted(k for k, n in have.items() if n > backed[k])
    if missing:
        sys.exit(
            f"refusing: {rows_csv} has rows with no raw file in {raw_dir}: {missing[:10]}"
        )


def run(
    models, rounds, raw_dir: Path, rows_csv: Path, client, fixtures, options
) -> None:
    for fx in fixtures:
        if not SAFE_ID.match(fx["id"]):
            raise ValueError(f"unsafe fixture id {fx['id']!r}")
    normalized = [_normalize_name(m) for m in models]
    if len(set(normalized)) != len(normalized):
        sys.exit(f"refusing: two arms name the same model: {list(models)!r}")
    raw_dir.mkdir(parents=True, exist_ok=True)
    _guard_unbacked_csv(raw_dir, rows_csv)
    digests = {m: client.digest(m) for m in models}
    backend = getattr(client, "backend", "ollama")
    allow_alias = bool(getattr(client, "allow_alias_resolution", False))
    describe = getattr(client, "describe", lambda: {"backend": backend})
    shape = getattr(
        client, "request_shape", lambda m, o: {"model": m, "options": o} if o else {"model": m}
    )
    matches = getattr(client, "served_matches", _same_model)
    _check_run(
        raw_dir,
        {
            "backend": backend,
            "allow_alias_resolution": allow_alias,
            "alias_resolution": {},
            "client": describe(),
            "request_shape": {m: shape(m, options) for m in models},
            "models": list(models),
            "options": options,
            "scorer_sha256": SCORER_SHA256,
            "runner_sha256": RUNNER_SHA256,
            "fixture_digests": {fx["id"]: _fixture_sha256(fx) for fx in fixtures},
            "model_digests": digests,
            "started_at_utc": _now(),
        },
    )
    shows = {m: client.show(m) for m in models}
    start = time.time()
    for rnd in range(1, rounds + 1):
        for fx in fixtures:
            for model in models:
                path = _raw_path(raw_dir, rnd, model, fx["id"])
                manifest = _manifest(fx, options)
                if path.exists():
                    _check_existing(path, model, manifest)
                    continue
                reply = client.chat(
                    model, fx["system_prompt"], fx["input_prompt"], options
                )
                # Re-read the weights digest after every completion and before
                # its row is written: a pull that replaced the weights during
                # or before this call stops the run with no tainted row.
                if client.digest(model) != digests[model]:
                    sys.exit(
                        f"refusing: model weights digest for {model!r} changed "
                        "during the run; nothing written for this cell; start a "
                        "fresh RAW_DIR"
                    )
                served = reply["served_model"]
                if not matches(model, served):
                    hint = (
                        "; if that is a dated snapshot of the alias you asked for, "
                        "pass --allow-alias-resolution to record the resolution"
                        if backend != "ollama" and not allow_alias
                        else ""
                    )
                    sys.exit(
                        f"refusing: requested {model!r} but the server answered as "
                        f"{served!r}; nothing written for this cell{hint}"
                    )
                if allow_alias and served != model:
                    _pin_alias(raw_dir, model, served)
                outcome = score(reply["content"], fx["expected_shape"])
                meta = fx["metadata"]
                _write_atomic(
                    path,
                    json.dumps(
                        {
                            "round": rnd,
                            "requested_model": model,
                            "manifest": manifest,
                            "served_model": served,
                            "stop_reason": reply.get("stop_reason"),
                            "usage": reply.get("usage"),
                            "model_digest": digests[model],
                            "completed_at_utc": _now(),
                            "options": options,
                            "show": shows[model],
                            "completion": reply["content"],
                            "outcome": outcome,
                            "row": [
                                model,
                                fx["id"],
                                outcome,
                                meta["format_variant"],
                                meta["base_task_id"],
                            ],
                        }
                    ),
                )
                rebuild_csv(raw_dir, rows_csv, models)
        print(f"round {rnd} done at {time.time() - start:.0f}s", flush=True)
    rebuild_csv(raw_dir, rows_csv, models)
    print(f"total wall {time.time() - start:.0f}s", flush=True)


USAGE = __doc__.split("\n\n", 2)[1]
OLLAMA_ONLY = {"--num-ctx", "--num-predict"}
HOSTED_ONLY = {"--max-tokens", "--thinking", "--allow-alias-resolution"}


def _parse(argv: list[str]):
    a = types.SimpleNamespace(backend="ollama", options={}, allow_alias_resolution=False)
    pos, seen, it = [], set(), iter(argv)
    for arg in it:
        if arg.startswith("--"):
            seen.add(arg)
        if arg == "--num-ctx":
            a.options["num_ctx"] = int(next(it))
        elif arg == "--num-predict":
            a.options["num_predict"] = int(next(it))
        elif arg == "--temperature":
            a.options["temperature"] = float(next(it))
        elif arg == "--max-tokens":
            a.options["max_tokens"] = int(next(it))
        elif arg == "--thinking":
            a.options["thinking"] = json.loads(next(it))
        elif arg == "--allow-alias-resolution":
            a.allow_alias_resolution = True
        elif arg == "--backend":
            a.backend = next(it)
        elif arg.startswith("--"):
            sys.exit(f"unknown flag {arg!r}\n{USAGE}")
        else:
            pos.append(arg)
    if a.backend not in ("ollama", "anthropic"):
        sys.exit(f"unknown backend {a.backend!r}: ollama or anthropic")
    if len(pos) < 4:
        sys.exit(USAGE)
    wrong = sorted(seen & (HOSTED_ONLY if a.backend == "ollama" else OLLAMA_ONLY))
    if wrong:
        sys.exit(f"{', '.join(wrong)} not valid with --backend {a.backend}")
    if a.backend == "anthropic" and "max_tokens" not in a.options:
        sys.exit("--backend anthropic needs --max-tokens N")
    a.rounds, a.raw_dir, a.rows_csv, a.models = int(pos[0]), Path(pos[1]), Path(pos[2]), pos[3:]
    return a


if __name__ == "__main__":
    args = _parse(sys.argv[1:])
    fxs = [
        json.loads(p.read_text()) for p in sorted((ROOT / "fixtures").rglob("*.json"))
    ]
    client = (
        AnthropicClient(allow_alias_resolution=args.allow_alias_resolution)
        if args.backend == "anthropic"
        else OllamaClient()
    )
    run(args.models, args.rounds, args.raw_dir, args.rows_csv, client, fxs, args.options)

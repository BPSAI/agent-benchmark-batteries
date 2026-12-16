"""Red-first tests for the hosted (Anthropic Messages API) backend of
tools/run_local_battery.py. Every test uses a fake SDK client: no network, no
credential, and the `anthropic` package is never imported."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import run_local_battery as rlb

SHAPE = {
    "produces_code": False,
    "min_length": 1,
    "must_contain": [],
    "must_not_contain": [],
    "required_sections": [],
    "json_schema_keys": [],
}
SENTINEL = "TEST-CREDENTIAL-SENTINEL-must-never-appear-0123456789"


def fixture(fid, base="b1", variant="short"):
    return {
        "id": fid,
        "system_prompt": "s",
        "input_prompt": "u",
        "expected_shape": SHAPE,
        "metadata": {"base_task_id": base, "format_variant": variant},
    }


class FakeMessages:
    def __init__(self, served):
        self.served, self.requests = served, []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        model = kwargs["model"]
        return SimpleNamespace(
            model=self.served.get(model, model),
            stop_reason="end_turn",
            content=[
                SimpleNamespace(type="thinking", thinking=""),
                SimpleNamespace(type="text", text="some completion text"),
            ],
            usage=SimpleNamespace(input_tokens=11, output_tokens=7),
        )


class FakeSDK:
    def __init__(self, served=None):
        self.messages = FakeMessages(served or {})


class HostedBackendTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.raw, self.csv = self.tmp / "raw", self.tmp / "rows.csv"
        self.fx = [
            fixture("b1--short"),
            fixture("b1--embed-neutral", variant="embedded-neutral"),
        ]

    def client(self, served=None, allow_alias=False):
        self.sdk = FakeSDK(served)
        return rlb.AnthropicClient(sdk_client=self.sdk, allow_alias_resolution=allow_alias)

    def run_it(self, client, models=("claude-x",), rounds=1, options=None):
        rlb.run(models, rounds, self.raw, self.csv, client, self.fx,
                options if options is not None else {"max_tokens": 64})

    def manifest(self):
        return json.loads((self.raw / rlb.RUN_MANIFEST).read_text())

    def raws(self):
        return [json.loads(p.read_text()) for p in sorted(self.raw.glob("*.json"))]

    # --- request shape and interleaving ---

    def test_one_messages_request_per_fixture_arm_round_interleaved(self):
        client = self.client()
        self.run_it(client, models=("claude-a", "claude-b"), rounds=2)
        self.assertEqual(
            [r["model"] for r in self.sdk.messages.requests], ["claude-a", "claude-b"] * 4
        )

    def test_request_is_stateless_system_plus_one_user_turn(self):
        client = self.client()
        self.run_it(client)
        req = self.sdk.messages.requests[0]
        self.assertEqual(req["system"], "s")
        self.assertEqual(req["messages"], [{"role": "user", "content": "u"}])
        self.assertEqual(req["max_tokens"], 64)

    def test_sampling_and_thinking_are_sent_only_when_given(self):
        client = self.client()
        self.run_it(client)
        req = self.sdk.messages.requests[0]
        self.assertNotIn("temperature", req)
        self.assertNotIn("thinking", req)

    def test_given_temperature_and_thinking_are_sent_as_given(self):
        client = self.client()
        shape = {"max_tokens": 64, "temperature": 0.0, "thinking": {"type": "disabled"}}
        self.run_it(client, options=shape)
        req = self.sdk.messages.requests[0]
        self.assertEqual(req["temperature"], 0.0)
        self.assertEqual(req["thinking"], {"type": "disabled"})

    def test_text_blocks_only_become_the_completion(self):
        self.run_it(self.client())
        self.assertEqual(self.raws()[0]["completion"], "some completion text")

    # --- manifest ---

    def test_manifest_records_backend_and_request_shape_per_arm(self):
        shape = {"max_tokens": 64, "thinking": {"type": "disabled"}}
        self.run_it(self.client(), models=("claude-a", "claude-b"), options=shape)
        m = self.manifest()
        self.assertEqual(m["backend"], "anthropic")
        self.assertEqual(
            m["request_shape"],
            {
                "claude-a": {"model": "claude-a", "max_tokens": 64, "thinking": {"type": "disabled"}},
                "claude-b": {"model": "claude-b", "max_tokens": 64, "thinking": {"type": "disabled"}},
            },
        )
        for field in ("scorer_sha256", "runner_sha256", "fixture_digests", "started_at_utc"):
            self.assertIn(field, m)
        self.assertIs(m["allow_alias_resolution"], False)

    def test_raw_file_records_requested_served_stop_reason_and_usage(self):
        self.run_it(self.client())
        raw = self.raws()[0]
        self.assertEqual(raw["requested_model"], "claude-x")
        self.assertEqual(raw["served_model"], "claude-x")
        self.assertEqual(raw["stop_reason"], "end_turn")
        self.assertEqual(raw["usage"], {"input_tokens": 11, "output_tokens": 7})

    def test_resume_refuses_a_changed_request_shape(self):
        self.run_it(self.client(), options={"max_tokens": 64})
        with self.assertRaises(SystemExit) as cm:
            self.run_it(self.client(), options={"max_tokens": 65})
        self.assertIn("options", str(cm.exception))

    def test_resume_refuses_a_switched_backend(self):
        self.run_it(self.client())
        with mock.patch.object(rlb.AnthropicClient, "backend", "other"):
            with self.assertRaises(SystemExit) as cm:
                self.run_it(self.client())
        self.assertIn("backend", str(cm.exception))

    # --- served id ---

    def test_served_id_is_taken_from_the_response_model_field(self):
        self.run_it(self.client(served={"claude-x": "claude-x"}))
        self.assertEqual(self.raws()[0]["served_model"], "claude-x")

    def test_alias_served_as_dated_snapshot_is_refused_without_the_flag(self):
        with self.assertRaises(SystemExit) as cm:
            self.run_it(self.client(served={"claude-x": "claude-x-20251001"}))
        self.assertIn("claude-x-20251001", str(cm.exception))
        self.assertIn("--allow-alias-resolution", str(cm.exception))
        self.assertEqual(self.raws(), [])

    def test_a_different_model_is_refused_even_with_the_flag(self):
        with self.assertRaises(SystemExit) as cm:
            self.run_it(self.client(served={"claude-x": "claude-y-20251001"}, allow_alias=True))
        self.assertIn("claude-y-20251001", str(cm.exception))
        self.assertEqual(self.raws(), [])

    def test_case_or_registry_rules_do_not_apply_to_hosted_ids(self):
        with self.assertRaises(SystemExit):
            self.run_it(self.client(served={"claude-x": "Claude-X"}))

    def test_alias_flag_accepts_a_dated_snapshot_and_records_the_resolution(self):
        self.run_it(
            self.client(served={"claude-x": "claude-x-20251001"}, allow_alias=True), rounds=2
        )
        m = self.manifest()
        self.assertIs(m["allow_alias_resolution"], True)
        self.assertEqual(m["alias_resolution"], {"claude-x": "claude-x-20251001"})
        self.assertEqual({r["served_model"] for r in self.raws()}, {"claude-x-20251001"})
        self.assertEqual(len(self.raws()), 4)

    def test_alias_resolving_to_a_different_snapshot_mid_run_is_refused(self):
        self.run_it(self.client(served={"claude-x": "claude-x-20251001"}, allow_alias=True))
        with self.assertRaises(SystemExit) as cm:
            self.run_it(
                self.client(served={"claude-x": "claude-x-20260101"}, allow_alias=True), rounds=2
            )
        self.assertIn("claude-x-20260101", str(cm.exception))

    def test_resume_refuses_a_changed_alias_flag(self):
        self.run_it(self.client(served={"claude-x": "claude-x"}, allow_alias=False))
        with self.assertRaises(SystemExit) as cm:
            self.run_it(self.client(served={"claude-x": "claude-x"}, allow_alias=True))
        self.assertIn("allow_alias_resolution", str(cm.exception))

    # --- credentials ---

    def test_no_credential_value_appears_in_any_output_file(self):
        env = {"ANTHROPIC_API_KEY": SENTINEL, "ANTHROPIC_AUTH_TOKEN": SENTINEL}
        with mock.patch.dict(os.environ, env):
            self.run_it(self.client(served={"claude-x": "claude-x-20251001"}, allow_alias=True))
        files = list(self.tmp.rglob("*"))
        self.assertTrue(any(f.name == rlb.RUN_MANIFEST for f in files))
        for f in files:
            if f.is_file():
                self.assertNotIn(SENTINEL, f.read_text(), f.name)
                self.assertNotIn("sk-ant-", f.read_text(), f.name)

    def test_the_tool_never_reads_a_credential_variable_itself(self):
        source = (Path(rlb.__file__)).read_text()
        for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "api_key", "auth_token"):
            self.assertNotIn(name, source.split('"""', 2)[2], name)

    def test_importing_the_runner_does_not_import_the_sdk(self):
        tools = Path(rlb.__file__).parent
        code = "import sys, run_local_battery; print('anthropic' in sys.modules)"
        out = subprocess.run(
            [sys.executable, "-c", code], cwd=tools, capture_output=True, text=True, check=True
        )
        self.assertEqual(out.stdout.strip(), "False")

    def test_ollama_client_keeps_ollama_name_rules(self):
        c = rlb.OllamaClient()
        self.assertTrue(c.served_matches("gemma4:31b", "library/gemma4:31b"))
        self.assertFalse(c.served_matches("gemma4:31b", "gemma4:26b"))


class ParseTests(unittest.TestCase):
    def test_anthropic_backend_flags(self):
        a = rlb._parse(
            ["3", "raw", "rows.csv", "claude-haiku-4-5", "--backend", "anthropic",
             "--max-tokens", "8192", "--thinking", '{"type": "disabled"}',
             "--allow-alias-resolution"]
        )
        self.assertEqual(a.backend, "anthropic")
        self.assertEqual(a.models, ["claude-haiku-4-5"])
        self.assertEqual(a.options, {"max_tokens": 8192, "thinking": {"type": "disabled"}})
        self.assertTrue(a.allow_alias_resolution)

    def test_anthropic_backend_needs_max_tokens(self):
        with self.assertRaises(SystemExit):
            rlb._parse(["3", "raw", "rows.csv", "claude-x", "--backend", "anthropic"])

    def test_ollama_only_and_hosted_only_flags_are_not_mixed(self):
        with self.assertRaises(SystemExit):
            rlb._parse(["3", "raw", "rows.csv", "c", "--backend", "anthropic",
                        "--max-tokens", "1", "--num-ctx", "2"])
        with self.assertRaises(SystemExit):
            rlb._parse(["3", "raw", "rows.csv", "m", "--max-tokens", "1"])
        with self.assertRaises(SystemExit):
            rlb._parse(["3", "raw", "rows.csv", "m", "--allow-alias-resolution"])

    def test_ollama_num_predict_caps_output(self):
        """A looping local model must not hold a cell until the HTTP timeout."""
        a = rlb._parse(["3", "raw", "rows.csv", "m1", "--num-predict", "8192"])
        self.assertEqual(a.options, {"num_predict": 8192})
        with self.assertRaises(SystemExit):
            rlb._parse(["3", "raw", "rows.csv", "c", "--backend", "anthropic",
                        "--max-tokens", "1", "--num-predict", "2"])

    def test_ollama_default_is_unchanged(self):
        a = rlb._parse(["3", "raw", "rows.csv", "m1", "m2", "--num-ctx", "16384",
                        "--temperature", "0"])
        self.assertEqual(a.backend, "ollama")
        self.assertEqual(a.options, {"num_ctx": 16384, "temperature": 0.0})
        self.assertEqual(a.rounds, 3)
        self.assertEqual(a.models, ["m1", "m2"])


if __name__ == "__main__":
    unittest.main()

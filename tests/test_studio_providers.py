"""Provider-agnostic configuration and adapter tests (no live provider call)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio_providers import ProviderConfig, ProviderConfigError  # noqa: E402
from studio_providers import llm_client as adapter  # noqa: E402


class ProviderConfigTests(unittest.TestCase):
    def test_gemini_is_default_and_matches_the_documented_surface(self) -> None:
        config = ProviderConfig()
        self.assertEqual(config.provider, "gemini")
        self.assertEqual(config.api_key_env, "GEMINI_API_KEY")
        self.assertEqual(config.model, "gemini-3.5-flash-lite")
        self.assertEqual(config.runner_module_name, "GenAILLMClient")
        self.assertIsNone(config.effective_base_url)

    def test_known_providers_have_defaults(self) -> None:
        expectations = {
            "openai": ("OPENAI_API_KEY", "StudioProviderLLMClient", "https://api.openai.com/v1"),
            "generic-openai": ("STUDIO_MODEL_API_KEY", "StudioProviderLLMClient", "https://api.openai.com/v1"),
            "anthropic": ("ANTHROPIC_API_KEY", "StudioProviderLLMClient", "https://api.anthropic.com/v1"),
            "custom": ("STUDIO_MODEL_API_KEY", "StudioProviderLLMClient", "http://127.0.0.1:8080/v1"),
        }
        for provider, (key_env, adapter_class, base_url) in expectations.items():
            with self.subTest(provider=provider):
                config = ProviderConfig(provider=provider)
                self.assertEqual(config.api_key_env, key_env)
                self.assertEqual(config.runner_module_name, adapter_class)
                self.assertEqual(config.effective_base_url, base_url)

    def test_unknown_provider_and_bad_values_are_rejected(self) -> None:
        with self.assertRaises(ProviderConfigError):
            ProviderConfig(provider="gemini-pro")
        with self.assertRaises(ProviderConfigError):
            ProviderConfig(model="bad model name")
        with self.assertRaises(ProviderConfigError):
            ProviderConfig(api_key_env="lower_case")
        with self.assertRaises(ProviderConfigError):
            ProviderConfig(base_url="ftp://example.com")
        with self.assertRaises(ProviderConfigError):
            ProviderConfig(provider="openai", base_url="http://127.0.0.1:11434/v1")
        with self.assertRaises(ProviderConfigError):
            ProviderConfig(provider="openai", base_url="https://user:pass@example.com/v1")

    def test_loopback_is_explicitly_allowed_for_custom(self) -> None:
        for url in ("http://127.0.0.1:8080/v1", "http://localhost:11434/v1", "http://[::1]:8000/v1"):
            with self.subTest(url=url):
                self.assertEqual(ProviderConfig(provider="custom", base_url=url).effective_base_url, url.rstrip("/"))

    def test_cleartext_remote_urls_are_rejected(self) -> None:
        for provider in ("openai", "custom"):
            with self.subTest(provider=provider), self.assertRaises(ProviderConfigError):
                ProviderConfig(provider=provider, base_url="http://example.com/v1")

    def test_base_url_cannot_have_a_query_fragment_or_invalid_port(self) -> None:
        for url in ("https://example.com/v1?x=1", "https://example.com/v1#fragment", "https://example.com:99999/v1"):
            with self.subTest(url=url), self.assertRaises(ProviderConfigError):
                ProviderConfig(provider="openai", base_url=url)

    def test_config_never_holds_secret_material(self) -> None:
        config = ProviderConfig(provider="openai")
        rendered = json.dumps(config.to_dict())
        self.assertIn("OPENAI_API_KEY", rendered)
        self.assertNotIn("sk-", rendered)
        self.assertFalse(config.to_dict()["secretIncluded"])

    def test_environment_overrides_name_the_provider_but_not_a_key(self) -> None:
        config = ProviderConfig(provider="anthropic")
        overrides = config.environment_overrides()
        self.assertEqual(overrides["STUDIO_PROVIDER"], "anthropic")
        self.assertEqual(overrides["STUDIO_PROVIDER_KIND"], "anthropic")
        self.assertEqual(overrides["STUDIO_MODEL_API_KEY_ENV"], "ANTHROPIC_API_KEY")
        self.assertNotIn("STUDIO_MODEL_API_KEY", overrides)
        self.assertEqual(config.environment_overrides("resolved").get("STUDIO_MODEL_API_KEY"), "resolved")

    def test_overrides_switch_provider_defaults(self) -> None:
        gemini = ProviderConfig()
        switched = gemini.with_overrides(provider="openai")
        self.assertEqual(switched.model, "gpt-4o-mini")
        self.assertEqual(switched.api_key_env, "OPENAI_API_KEY")
        same = gemini.with_overrides(model="gemini-2.5-flash")
        self.assertEqual(same.provider, "gemini")
        self.assertEqual(same.api_key_env, "GEMINI_API_KEY")


class _FakeOpenAIHandler(BaseHTTPRequestHandler):
    requests: list[dict] = []

    def do_POST(self) -> None:  # noqa: N802 - stdlib hook name
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length) or b"{}")
        _FakeOpenAIHandler.requests.append(
            {
                "path": self.path,
                "authorization": self.headers.get("Authorization"),
                "body": body,
            }
        )
        response = json.dumps({"choices": [{"message": {"content": "candidate answer"}}]}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib signature
        return


class AdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        _FakeOpenAIHandler.requests = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeOpenAIHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_openai_compatible_client_posts_chat_completions(self) -> None:
        client = adapter.StudioProviderLLMClient(
            api_key="test-key", model_weights=(("demo-model", 1.0),), base_url=self.base_url
        )
        answer = client.generate("hello", system_instruction="be brief")
        self.assertEqual(answer, "candidate answer")
        request = _FakeOpenAIHandler.requests[-1]
        self.assertEqual(request["path"], "/v1/chat/completions")
        self.assertEqual(request["authorization"], "Bearer test-key")
        self.assertEqual(request["body"]["model"], "demo-model")
        self.assertEqual(request["body"]["messages"][0], {"role": "system", "content": "be brief"})
        self.assertEqual(request["body"]["messages"][1], {"role": "user", "content": "hello"})

    def test_async_generate_uses_the_same_surface(self) -> None:
        import asyncio

        client = adapter.StudioProviderLLMClient(
            api_key="test-key", model_weights=(("demo-model", 1.0),), base_url=self.base_url
        )
        self.assertEqual(asyncio.run(client.generate_async("hi")), "candidate answer")

    def test_state_round_trip(self) -> None:
        client = adapter.StudioProviderLLMClient(api_key="k", model_weights=(("m", 1.0),), base_url=self.base_url)
        self.assertEqual(client.get_state(), {})
        client.set_state({"cursor": 3})
        self.assertEqual(client.get_state(), {"cursor": 3})

    def test_gemini_without_key_fails_without_leaking(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError) as caught:
                adapter.GenAILLMClient(model_weights=(("gemini-3.5-flash-lite", 1.0),)).generate("x")
        self.assertIn("GEMINI_API_KEY", str(caught.exception))

    def test_adapter_reads_selected_key_name_only(self) -> None:
        with mock.patch.dict(
            os.environ,
            {"OPENAI_API_KEY": "selected-value", "STUDIO_MODEL_API_KEY_ENV": "OPENAI_API_KEY"},
            clear=True,
        ):
            client = adapter.StudioProviderLLMClient(model_weights=(("m", 1.0),), base_url=self.base_url)
        client.generate("hi")
        self.assertEqual(_FakeOpenAIHandler.requests[-1]["authorization"], "Bearer selected-value")


class RunTaskProviderIntegrationTests(unittest.TestCase):
    def test_dry_run_accepts_a_non_gemini_provider_and_installs_adapter(self) -> None:
        import run_task

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            task = root / "task"
            repo = root / "upstream"
            shutil.copytree(ROOT / "tasks" / "interval_scheduling_qaoa", task)
            src = repo / "src"
            components = src / "components"
            components.mkdir(parents=True)
            (src / "run.py").write_text("# fixture\n", encoding="utf-8")
            (components / "llm_client.py").write_text(
                "model_weights = (('gemini-1.5-flash', 1.0),)\n", encoding="utf-8"
            )
            (src / "alpha_evolve.py").write_text(
                "from components import configuration\n"
                "from components import evolution_database\n"
                "from components import evaluator_client\n"
                "from components import prompting\n"
                "_DATABASES = {\n"
                "    configuration.DatabaseType.GREEDY: evolution_database.GreedyDatabase,\n"
                "    configuration.DatabaseType.GREEDY_AND_ISLANDS: (\n"
                "        evolution_database.GreedyAndIslandsDatabase\n"
                "    ),\n"
                "}\n"
                "_EVALUATORS = {}\n"
                "def run(config):\n"
                "    return _EVALUATORS[config.modules.evaluator]()\n"
                "def step_loop(prompt_sampler, problem_description, root_individual, previous_individuals):\n"
                "    prompt = prompt_sampler.sample_prompt(\n"
                "        problem_description,\n"
                "        root_individual,\n"
                "        previous_individuals,\n"
                "    )\n"
                "    return prompt\n",
                encoding="utf-8",
            )
            (components / "evaluator_client.py").write_text(
                "import json\n"
                "from components import exceptions\n"
                "class BaseEvaluator:\n"
                "  pass\n"
                "class DockerEvaluator(BaseEvaluator):\n"
                "  _RESULT_SEPARATOR = '---'\n"
                "  def _parse_result(self, output: str) -> Any:\n"
                '    """Parses the result from container stdout."""\n'
                "    if self._RESULT_SEPARATOR not in output:\n"
                "      raise RuntimeError(f'Result separator not found in output: {output}')\n"
                "\n"
                "    result_json = output.split(self._RESULT_SEPARATOR)[-1].strip()\n"
                "    return json.loads(result_json)\n",
                encoding="utf-8",
            )
            output = io.StringIO()
            argv = [
                str(ROOT / "run_task.py"),
                str(task),
                "--repo",
                str(repo),
                "--dry-run",
                "--provider",
                "openai",
                "--model",
                "gpt-4o-mini",
            ]
            with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(output):
                self.assertIsNone(run_task.main())
            text = output.getvalue()
            self.assertIn("Model: gpt-4o-mini; Provider: openai (openai_compatible)", text)
            self.assertIn("Adapter: components/llm_client.py -> StudioProviderLLMClient", text)
            self.assertIn("no Docker container or model call was started", text)
            self.assertNotIn("GEMINI_API_KEY is absent", text)

    def test_live_run_requires_the_selected_providers_variable(self) -> None:
        import run_task

        with self.assertRaisesRegex(SystemExit, "OPENAI_API_KEY is absent"):
            run_task.validate_run_authorization(
                dry_run=False,
                eval_only=False,
                allow_paid_model_calls=True,
                api_key=None,
                api_key_env="OPENAI_API_KEY",
                provider="openai",
            )
        with self.assertRaisesRegex(SystemExit, "GEMINI_API_KEY"):
            run_task.validate_run_authorization(
                dry_run=False,
                eval_only=False,
                allow_paid_model_calls=True,
                api_key=None,
            )

    def test_adapter_banner_records_only_names(self) -> None:
        import run_task

        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "llm_client.py"
            target.write_text("original\n", encoding="utf-8")
            run_task.install_provider_adapter(target, ProviderConfig(provider="anthropic"))
            text = target.read_text(encoding="utf-8")
            self.assertIn("provider: anthropic", text)
            self.assertIn("apiKeyEnv: ANTHROPIC_API_KEY", text)
            self.assertIn("class StudioAnthropicLLMClient", text)
            self.assertNotIn("sk-ant-", text)


if __name__ == "__main__":
    unittest.main()

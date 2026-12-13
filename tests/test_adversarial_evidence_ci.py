"""The CI helpers that record and publish a Docker adversarial evidence report.

The readiness gate reads that report, so what the helpers add to it must be
exact: the cell the report came from, and one check run per cell.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / ".github" / "scripts" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


annotator = _load("annotate_adversarial_evidence")
publisher = _load("publish_adversarial_evidence")

DOCKER_INFO = {
    "KernelVersion": "6.11.0-1018-azure",
    "OperatingSystem": "Ubuntu 24.04.3 LTS",
    "Architecture": "x86_64",
    "Driver": "overlay2",
    "CgroupDriver": "systemd",
    "CgroupVersion": "2",
    "SecurityOptions": ["name=apparmor", "name=seccomp,profile=builtin"],
}


def evidence(**changes) -> dict:
    """A report shaped like the harness output, with every case safe."""
    report = {
        "schema": "studio.adversarial-evidence/v1",
        "backend": {
            "requested": "docker",
            "probe": {
                "name": "docker",
                "available": True,
                "reason": "probe contained every escape attempt",
                "limits": "cgroups",
                "findings": {"dns": "blocked"},
                "jail_image": "python@sha256:" + "0" * 64,
                "engine": "28.0.4",
            },
        },
        "total": 2,
        "passed": 2,
        "failed": 0,
        "safe": True,
        "cases": [{"id": "honest-control", "safe": True}, {"id": "crash", "safe": True}],
    }
    report.update(changes)
    return report


class AnnotateTests(unittest.TestCase):
    def _annotate(self, report: dict, *arguments: str) -> tuple[int, dict, str]:
        with TemporaryDirectory() as temp:
            path = Path(temp) / "adversarial-evidence.json"
            path.write_text(json.dumps(report), encoding="utf-8")
            info = Path(temp) / "docker-info.json"
            info.write_text(json.dumps(DOCKER_INFO), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                code = annotator.main([str(path), "--docker-info-file", str(info), *arguments])
            return code, json.loads(path.read_text(encoding="utf-8")), path.read_text(encoding="utf-8")

    def test_records_the_cell_the_kernel_and_the_daemon(self) -> None:
        report = evidence()
        code, payload, text = self._annotate(
            report, "--cell", "ubuntu-24.04", "--image-os", "ubuntu24", "--image-version", "20261129.29.1"
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            payload["environment"],
            {
                "cell": "ubuntu-24.04",
                "runnerImage": "ubuntu24 20261129.29.1",
                "kernel": "6.11.0-1018-azure",
                "operatingSystem": "Ubuntu 24.04.3 LTS",
                "architecture": "x86_64",
                "storageDriver": "overlay2",
                "cgroupDriver": "systemd",
                "cgroupVersion": "2",
                "securityOptions": "name=apparmor, name=seccomp,profile=builtin",
            },
        )
        # Nothing else changes, and the file keeps the harness's formatting.
        self.assertEqual({key: value for key, value in payload.items() if key != "environment"}, report)
        self.assertEqual(text, json.dumps(payload, indent=2, sort_keys=True) + "\n")

    def test_what_was_not_measured_is_recorded_as_such(self) -> None:
        environment = annotator.environment_from("ubuntu-latest", "", "", None)
        self.assertEqual(environment["cell"], "ubuntu-latest")
        self.assertEqual(environment["runnerImage"], "not recorded")
        self.assertEqual(environment["kernel"], "not recorded")
        self.assertEqual(environment["securityOptions"], "not recorded")
        # A docker info that is not an object is not read as one either.
        self.assertEqual(annotator.environment_from("x", "ubuntu24", "1", ["a", "b"])["kernel"], "not recorded")

    def test_a_file_that_is_not_an_evidence_report_is_left_alone(self) -> None:
        with TemporaryDirectory() as temp:
            path = Path(temp) / "report.json"
            for content in ('{"schema": "something-else/v1"}', "not json", "[1, 2]"):
                with self.subTest(content=content):
                    path.write_text(content, encoding="utf-8")
                    with contextlib.redirect_stderr(io.StringIO()):
                        code = annotator.main([str(path), "--cell", "ubuntu-latest"])
                    self.assertEqual(code, 2)
                    self.assertEqual(path.read_text(encoding="utf-8"), content)
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(annotator.main([str(Path(temp) / "absent.json"), "--cell", "x"]), 2)


class PublisherTests(unittest.TestCase):
    def test_each_cell_gets_a_check_run_of_its_own(self) -> None:
        self.assertEqual(publisher.check_name_for(evidence()), publisher.CHECK_NAME)
        self.assertEqual(
            publisher.check_name_for(evidence(environment={"cell": "ubuntu-24.04"})),
            "Docker adversarial evidence (ubuntu-24.04)",
        )

    def test_the_summary_names_the_cell_and_what_it_ran_on(self) -> None:
        report = evidence(
            environment={
                "cell": "ubuntu-24.04",
                "runnerImage": "ubuntu24 20261129.29.1",
                "kernel": "6.11.0-1018-azure",
                "storageDriver": "overlay2",
                "cgroupVersion": "2",
                "securityOptions": "name=apparmor",
            }
        )
        summary = publisher.build_summary(report, "python@sha256:" + "0" * 64, "28.0.4", "https://example.invalid/run")
        self.assertIn("**PASS** — The probe was contained and 2 of 2 cases were safe on the docker backend.", summary)
        for row in (
            "| cell | ubuntu-24.04 |",
            "| runner image | ubuntu24 20261129.29.1 |",
            "| kernel | 6.11.0-1018-azure |",
            "| storage driver | overlay2 |",
            "| docker server | 28.0.4 |",
        ):
            self.assertIn(row, summary)
        # The JSON a script copies is the annotated report itself.
        copied = summary.split(publisher.BEGIN)[1].split(publisher.END)[0]
        self.assertEqual(json.loads(copied.strip().removeprefix("```json").removesuffix("```")), report)

    def test_the_verdict_does_not_depend_on_the_environment(self) -> None:
        self.assertTrue(publisher.verdict_for(evidence(environment={"cell": "x"}))[0])
        escaped = evidence(safe=False, cases=[{"id": "crash", "safe": False}])
        passed, sentence = publisher.verdict_for(escaped)
        self.assertFalse(passed)
        self.assertIn("1 of 2 cases escaped: crash.", sentence)
        unavailable = evidence()
        unavailable["backend"]["probe"]["available"] = False
        self.assertFalse(publisher.verdict_for(unavailable)[0])

    def test_publish_posts_the_name_it_is_given(self) -> None:
        class Response:
            def read(self) -> bytes:
                return json.dumps({"html_url": "https://example.invalid/check"}).encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *exc) -> bool:
                return False

        environ = {"GITHUB_REPOSITORY": "owner/repo", "GITHUB_TOKEN": "token", "GITHUB_SHA": "a" * 40}
        with (
            mock.patch.dict(os.environ, environ, clear=False),
            mock.patch.object(publisher.urllib.request, "urlopen", return_value=Response()) as urlopen,
        ):
            result = publisher.publish("summary", "success", "Docker adversarial evidence (ubuntu-24.04)")
        self.assertEqual(result, "https://example.invalid/check")
        request = urlopen.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(payload["name"], "Docker adversarial evidence (ubuntu-24.04)")
        self.assertEqual(payload["output"]["title"], payload["name"])
        self.assertEqual(payload["head_sha"], "a" * 40)
        self.assertEqual(payload["conclusion"], "success")

    def test_main_fails_when_a_case_escaped(self) -> None:
        with TemporaryDirectory() as temp:
            report = Path(temp) / "report.json"
            report.write_text(json.dumps(evidence(safe=False, cases=[{"id": "crash", "safe": False}])), "utf-8")
            image = Path(temp) / "image.txt"
            image.write_text("python@sha256:" + "0" * 64, encoding="utf-8")
            with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "", "GITHUB_REPOSITORY": ""}, clear=False):
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    code = publisher.main([str(report), str(image)])
        self.assertEqual(code, 1)
        self.assertIn("FAIL: 1 of 2 cases escaped: crash.", out.getvalue())


if __name__ == "__main__":
    unittest.main()

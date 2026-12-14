"""``pyproject.toml`` describes the project, and the console script resolves."""

from __future__ import annotations

import importlib
import sys
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import studio  # noqa: E402

#: Directories whose Python files are not part of the distribution.
NOT_DISTRIBUTED = {
    ".github",
    ".venv",
    "__pycache__",
    "build",
    "local_studio",
    "node_modules",
    "services",
    "tasks",
    "templates",
    "tests",
    "tools",
}


def _requirement_lines(path: Path) -> list[str]:
    """The requirement lines of a pip requirements file, without its comments."""
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


class PackagingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    def test_version_has_one_source(self) -> None:
        self.assertEqual(self.data["project"]["dynamic"], ["version"])
        self.assertEqual(self.data["tool"]["setuptools"]["dynamic"]["version"], {"attr": "studio.VERSION"})
        self.assertEqual(studio.VERSION, "0.2.0")

    def test_python_floor_matches_the_code(self) -> None:
        floor = ".".join(str(part) for part in studio.MIN_PYTHON)
        self.assertEqual(self.data["project"]["requires-python"], f">={floor}")

    def test_console_script_is_importable_and_callable(self) -> None:
        scripts = self.data["project"]["scripts"]
        self.assertEqual(scripts, {"alphaevolve-studio": "studio:main"})
        module_name, _, attribute = scripts["alphaevolve-studio"].partition(":")
        module = importlib.import_module(module_name)
        self.assertTrue(callable(getattr(module, attribute)))

    def test_yaml_is_the_only_required_dependency(self) -> None:
        dependencies = self.data["project"]["dependencies"]
        self.assertEqual(len(dependencies), 1)
        self.assertTrue(dependencies[0].startswith("PyYAML"), dependencies[0])

    def test_dev_requirements_match_the_dev_extra(self) -> None:
        extra = self.data["project"]["optional-dependencies"]["dev"]
        self.assertEqual(
            _requirement_lines(ROOT / "requirements-dev.txt"),
            extra,
            "requirements-dev.txt and the [dev] extra of pyproject.toml must list the same tools",
        )

    def test_every_top_level_module_and_package_is_listed(self) -> None:
        setuptools = self.data["tool"]["setuptools"]
        listed = set(setuptools["py-modules"]) | set(setuptools["packages"])
        modules = {path.stem for path in ROOT.glob("*.py")}
        packages = {
            ".".join(path.parent.relative_to(ROOT).parts)
            for path in ROOT.rglob("__init__.py")
            if not (set(path.relative_to(ROOT).parts) & NOT_DISTRIBUTED)
        }
        self.assertEqual(modules | packages, listed)
        for name in sorted(listed):
            with self.subTest(name=name):
                relative = name.replace(".", "/")
                self.assertTrue(
                    (ROOT / f"{relative}.py").is_file() or (ROOT / relative / "__init__.py").is_file(),
                    f"{name} is listed but does not exist",
                )


if __name__ == "__main__":
    unittest.main()

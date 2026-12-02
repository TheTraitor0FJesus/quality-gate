from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tomllib
import venv
from pathlib import Path

POLICY = Path(__file__).parents[1] / "quality_gate" / "policy" / "ruff.toml"
MYPY_POLICY = Path(__file__).parents[1] / "quality_gate" / "policy" / "mypy.ini"
MAX_COMPLEXITY = 10
MAX_STATEMENTS = 50


def _ruff_findings(path: Path) -> tuple[int, set[str]]:
	result = subprocess.run(
		[
			sys.executable,
			"-m",
			"ruff",
			"check",
			"--config",
			str(POLICY),
			"--output-format",
			"json",
			str(path),
		],
		capture_output=True,
		check=False,
		text=True,
	)
	return result.returncode, {finding["code"] for finding in json.loads(result.stdout)}


def test_policy_blocks_selected_high_signal_findings(tmp_path: Path) -> None:
	# Keep the file outside pytest's test_* directory so S101 is not per-file ignored.
	production = tmp_path.parent / f"production-{tmp_path.name}.py"
	production.write_text(
		"""import asyncio


def unsafe(values: list[str] = []) -> None:
\tasyncio.create_task(asyncio.sleep(0))
\tassert values
\texec(\"pass\")
""",
		encoding="utf-8",
	)

	returncode, findings = _ruff_findings(production)

	assert returncode == 1
	assert {"B006", "RUF006", "S101", "S102"} <= findings


def test_policy_preserves_valid_test_assertions_and_credentials(tmp_path: Path) -> None:
	test_file = tmp_path / "tests" / "test_example.py"
	test_file.parent.mkdir()
	test_file.write_text(
		"""def test_example() -> None:
\ttoken = \"fake-secret\"
\tassert token
""",
		encoding="utf-8",
	)

	returncode, findings = _ruff_findings(test_file)

	assert returncode == 0
	assert not {"S101", "S105", "S106", "S107"} & findings


def test_policy_keeps_explicit_function_maintainability_budgets() -> None:
	policy = tomllib.loads(POLICY.read_text(encoding="utf-8"))

	assert policy["lint"]["mccabe"]["max-complexity"] == MAX_COMPLEXITY
	assert policy["lint"]["pylint"]["max-statements"] == MAX_STATEMENTS


def _mypy_diagnostics(
	tmp_path: Path,
	interpreter: Path,
	*sources: Path,
	cache_name: str = "negative",
	platform: str | None = None,
) -> list[tuple[str, str]]:
	result = subprocess.run(
		[
			sys.executable,
			"-m",
			"mypy",
			"--config-file",
			str(MYPY_POLICY),
			"--show-error-codes",
			"--no-error-summary",
			"--no-pretty",
			"--no-incremental",
			"--cache-dir",
			str(tmp_path / f"mypy-cache-{cache_name}"),
			*(["--platform", platform] if platform is not None else []),
			"--python-executable",
			str(interpreter),
			*(str(source) for source in sources),
		],
		cwd=Path(__file__).parents[1],
		capture_output=True,
		check=False,
		text=True,
	)
	assert result.returncode in {0, 1}, result.stderr
	return [
		(match.group(1), match.group(2))
		for line in result.stdout.splitlines()
		if (match := re.match(r"^(.+?):\d+: error: .*?\[([a-z0-9-]+)\]$", line))
	]


def test_mypy_policy_rejects_hidden_any_generics_open_matches_and_bad_suppressions(
	tmp_path: Path,
) -> None:
	root = tmp_path / "sources"
	root.mkdir()
	venv_root = tmp_path / "untyped-environment"
	venv.EnvBuilder(with_pip=False).create(venv_root)
	interpreter = venv_root / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
	site_packages = (
		venv_root / "Lib" / "site-packages"
		if os.name == "nt"
		else venv_root / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
	)
	dependency = site_packages / "untyped_dependency"
	dependency.mkdir(parents=True)
	(dependency / "__init__.py").write_text("class UserId:\n\tpass\n", encoding="utf-8")

	fixtures = {
		"any.py": (
			"from typing import Any\n\n"
			"def source() -> Any:\n\treturn 1\n\n"
			"def invalid() -> int:\n\treturn source()\n\n"
			"def repaired() -> int:\n\treturn int(source())\n"
		),
		"generics.py": "invalid: list = []\nrepaired: list[str] = []\n",
		"imports.py": (
			"from untyped_dependency import UserId\n\n"
			"def invalid(value: UserId) -> UserId:\n\treturn value\n"
		),
		"matches.py": (
			"from typing import Literal\n\n"
			"State = Literal['open', 'closed']\n\n"
			"def invalid(state: State) -> str:\n\tmatch state:\n"
			"\t\tcase 'open':\n\t\t\treturn 'open'\n"
			"\traise AssertionError('unreachable')\n\n"
			"def repaired(state: State) -> str:\n\tmatch state:\n"
			"\t\tcase 'open':\n\t\t\treturn 'open'\n"
			"\t\tcase 'closed':\n\t\t\treturn 'closed'\n"
		),
		"ignores.py": (
			"broad: int = 'bad'  # type: ignore\n"
			"stale: int = 1  # type: ignore[assignment]\n"
			"precise: int = 'bad'  # type: ignore[assignment]\n"
		),
		"ids.py": (
			"from typing import NewType\n\n"
			"UserId = NewType('UserId', str)\n"
			"ProductId = NewType('ProductId', str)\n\n"
			"def accept_user(value: UserId) -> None:\n\tpass\n\n"
			"accept_user(ProductId('product'))\n"
		),
		"awaitables.py": (
			"from collections.abc import Generator\n\n"
			"class Value:\n"
			"\tdef __await__(self) -> Generator[None, None, int]:\n"
			"\t\tyield None\n\t\treturn 1\n\n"
			"def awaitable() -> Value:\n\treturn Value()\n\n"
			"async def coroutine() -> int:\n\treturn 1\n\n"
			"def invalid() -> None:\n\tcoroutine()\n\tawaitable()\n\n"
			"async def repaired() -> tuple[int, int]:\n"
			"\treturn await coroutine(), await awaitable()\n"
		),
		"platform_specific.py": (
			"import ctypes\n\n"
			"def windows_api() -> object:\n"
			"\treturn ctypes.WinDLL('kernel32')  "
			"# type: ignore[attr-defined, unused-ignore]\n"
		),
	}
	sources = []
	for name, source in fixtures.items():
		path = root / name
		path.write_text(source, encoding="utf-8")
		sources.append(path)

	diagnostics = _mypy_diagnostics(
		tmp_path, interpreter, *sources, platform="win32"
	)
	codes = {code for _, code in diagnostics}
	expected = {
		"no-any-return",
		"type-arg",
		"no-any-unimported",
		"exhaustive-match",
		"ignore-without-code",
		"unused-ignore",
		"unused-coroutine",
		"unused-awaitable",
		"arg-type",
	}
	assert expected <= codes
	assert codes <= expected | {"import-untyped"}
	assert not any("import-not-found" in code for _, code in diagnostics)
	assert not any("platform_specific.py" in path for path, _ in diagnostics)

	(dependency / "__init__.pyi").write_text("class UserId: ...\n", encoding="utf-8")
	(dependency / "py.typed").write_text("", encoding="utf-8")
	repairs = {
		"any.py": "def source() -> int:\n\treturn 1\n\ndef repaired() -> int:\n\treturn source()\n",
		"generics.py": "invalid: list[str] = []\nrepaired: list[str] = []\n",
		"imports.py": (
			"from untyped_dependency import UserId\n\n"
			"def repaired(value: UserId) -> UserId:\n\treturn value\n"
		),
		"matches.py": (
			"from typing import Literal\n\n"
			"State = Literal['open', 'closed']\n\n"
			"def repaired(state: State) -> str:\n\tmatch state:\n"
			"\t\tcase 'open':\n\t\t\treturn 'open'\n"
			"\t\tcase 'closed':\n\t\t\treturn 'closed'\n"
		),
		"ignores.py": "precise: int = 'bad'  # type: ignore[assignment]\n",
		"ids.py": (
			"from typing import NewType\n\n"
			"UserId = NewType('UserId', str)\n"
			"def accept_user(value: UserId) -> None:\n\tpass\n\n"
			"accept_user(UserId('user'))\n"
		),
		"awaitables.py": (
			"import asyncio\n"
			"from collections.abc import Generator\n\n"
			"class Value:\n"
			"\tdef __await__(self) -> Generator[None, None, int]:\n"
			"\t\tyield None\n\t\treturn 1\n\n"
			"def awaitable() -> Value:\n\treturn Value()\n\n"
			"async def coroutine() -> int:\n\treturn 1\n\n"
			"async def repaired() -> tuple[int, int]:\n"
			"\treturn await coroutine(), await awaitable()\n"
			"background_tasks: set[asyncio.Task[int]] = set()\n\n"
			"def explicitly_scheduled() -> None:\n"
			"\ttask = asyncio.create_task(coroutine())\n"
			"\tbackground_tasks.add(task)\n"
			"\ttask.add_done_callback(background_tasks.discard)\n"
		),
	}
	for name, source in repairs.items():
		(root / name).write_text(source, encoding="utf-8")
	assert not _mypy_diagnostics(
		tmp_path, interpreter, *sources, cache_name="repair", platform="linux"
	)

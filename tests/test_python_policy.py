from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tomllib
import venv
from pathlib import Path

import pytest

POLICY = Path(__file__).parents[1] / "quality_gate" / "policy" / "ruff.toml"
MYPY_POLICY = Path(__file__).parents[1] / "quality_gate" / "policy" / "mypy.ini"
MAX_COMPLEXITY = 10
MAX_STATEMENTS = 50
DISPOSITIONS = Path(__file__).parents[1] / "docs" / "ruff-rule-dispositions.md"


def _ruff_findings(path: Path, *, select: str | None = None) -> tuple[int, set[str]]:
	command = [
		sys.executable,
		"-m",
		"ruff",
		"check",
		"--config",
		str(POLICY),
		"--output-format",
		"json",
	]
	if select is not None:
		command.extend(["--select", select])
	command.append(str(path))
	result = subprocess.run(
		command,
		capture_output=True,
		check=False,
		text=True,
		encoding="utf-8",
	)
	return result.returncode, {finding["code"] for finding in json.loads(result.stdout)}

def _assert_rule_repair(
	tmp_path: Path, rule: str, invalid_source: str, repaired_source: str
) -> None:
	production = tmp_path.parent / f"{rule.lower()}-{tmp_path.name}.py"
	production.write_text(invalid_source, encoding="utf-8")
	returncode, findings = _ruff_findings(production, select=rule)
	assert (returncode, findings) == (1, {rule})

	production.write_text(repaired_source, encoding="utf-8")
	returncode, findings = _ruff_findings(production, select=rule)
	assert (returncode, findings) == (0, set())


def _stable_ruff_rules() -> set[str]:
	result = subprocess.run(
		[
			sys.executable,
			"-m",
			"ruff",
			"rule",
			"--all",
			"--output-format",
			"json",
		],
		capture_output=True,
		check=False,
		text=True,
		encoding="utf-8",
	)
	assert result.returncode == 0, result.stderr
	return {
		rule["code"] for rule in json.loads(result.stdout) if "Stable" in rule.get("status", {})
	}


def _disposition_inventory() -> dict[str, str]:
	inventory: dict[str, str] = {}
	for line in DISPOSITIONS.read_text(encoding="utf-8").splitlines():
		if not line.startswith("| Enabled |") and not line.startswith("| Excluded |"):
			continue
		columns = line.strip("|").split("|")
		for code in re.findall(r"`([A-Z]+\d{3,})`", columns[3]):
			assert code not in inventory
			inventory[code] = columns[0].strip()
	return inventory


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


def test_policy_blocks_requested_python_quality_findings(tmp_path: Path) -> None:
	production = tmp_path.parent / f"requested-rules-{tmp_path.name}.py"
	production.write_text(
		"""import datetime
import logging
import subprocess
import time

import pytest


logger = logging.getLogger(__name__)


def broad_expectation() -> None:
	with pytest.raises(ValueError):
		raise ValueError("bad input")


def prepare() -> None:
	raise ValueError("setup failed")


def multiple_expectation_statements() -> None:
	with pytest.raises(ValueError):
		prepare()
		raise ValueError("bad input")


def malformed_logs() -> None:
	logger.error("%s", "first", "second")
	logger.error("%s %s", "first")
	logger.exception("outside an exception handler")


async def blocking_async_function() -> None:
	time.sleep(1)


def useless_exception_expression() -> None:
	Exception("not raised")


def subprocess_without_policy() -> None:
	subprocess.run(["program"])


def naive_clock() -> datetime.datetime:
	return datetime.datetime.now()


def blind_handler() -> None:
	try:
		raise OSError("failure")
	except Exception:
		return


value = 1  # noqa: F821
other = 2  # noqa
""",
		encoding="utf-8",
	)

	returncode, findings = _ruff_findings(production)

	assert returncode == 1
	assert {
		"PT011",
		"PT012",
		"PLE1205",
		"PLE1206",
		"LOG004",
		"PGH004",
		"RUF100",
		"ASYNC251",
		"PLW0133",
		"PLW1510",
		"DTZ005",
		"BLE001",
	} <= findings


@pytest.mark.parametrize(
	("rule", "invalid_source", "repaired_source"),
	[
		pytest.param(
			"PT011",
			'''import pytest

def test_failure() -> None:
	with pytest.raises(ValueError):
		raise ValueError("bad input")
''',
			'''import pytest

def test_failure() -> None:
	with pytest.raises(ValueError, match="bad input"):
		raise ValueError("bad input")
''',
			id="specific-exception-expectation",
		),
		pytest.param(
			"PT012",
			'''import pytest

def prepare() -> None:
	raise ValueError("setup failed")

def operation() -> None:
	raise ValueError("operation failed")

def test_operation() -> None:
	with pytest.raises(ValueError, match="operation failed"):
		prepare()
		operation()
''',
			'''import pytest

def prepare() -> None:
	raise ValueError("setup failed")

def operation() -> None:
	raise ValueError("operation failed")

def test_operation() -> None:
	prepare()
	with pytest.raises(ValueError, match="operation failed"):
		operation()
''',
			id="setup-is-outside-raises-context",
		),
		pytest.param(
			"PLE1205",
			'''import logging

logger = logging.getLogger(__name__)

def log_message() -> None:
	logger.error("%s", "first", "second")
''',
			'''import logging

logger = logging.getLogger(__name__)

def log_message() -> None:
	logger.error("%s", "first")
''',
			id="too-many-logging-arguments",
		),
		pytest.param(
			"PLE1206",
			'''import logging

logger = logging.getLogger(__name__)

def log_message() -> None:
	logger.error("%s %s", "first")
''',
			'''import logging

logger = logging.getLogger(__name__)

def log_message() -> None:
	logger.error("%s %s", "first", "second")
''',
			id="too-few-logging-arguments",
		),
		pytest.param(
			"LOG004",
			'''import logging

logger = logging.getLogger(__name__)

def log_exception() -> None:
	logger.exception("operation failed")
''',
			'''import logging

logger = logging.getLogger(__name__)

def log_exception() -> None:
	try:
		raise ValueError("operation failed")
	except ValueError:
		logger.exception("operation failed")
''',
			id="exception-log-needs-handler",
		),
		pytest.param(
			"PGH004",
			'''value = missing  # noqa
''',
			'''value = missing  # noqa: F821
''',
			id="code-free-suppression",
		),
		pytest.param(
			"ASYNC251",
			'''import time

async def wait() -> None:
	time.sleep(1)
''',
			'''import asyncio

async def wait() -> None:
	await asyncio.sleep(1)
''',
			id="blocking-call-in-async-function",
		),
		pytest.param(
			"PLW0133",
			'''def fail() -> None:
	ValueError("not raised")
''',
			'''def fail() -> None:
	raise ValueError("not raised")
''',
			id="unused-exception-expression",
		),
		pytest.param(
			"PLW1510",
			'''import subprocess

def run() -> None:
	subprocess.run(["program"])
''',
			'''import subprocess

def run() -> None:
	subprocess.run(["program"], check=False)
''',
			id="subprocess-error-policy",
		),
		pytest.param(
			"DTZ005",
			'''import datetime

def now() -> datetime.datetime:
	return datetime.datetime.now()
''',
			'''import datetime

def now() -> datetime.datetime:
	return datetime.datetime.now(datetime.UTC)
''',
			id="timezone-aware-current-time",
		),
		pytest.param(
			"BLE001",
			'''def fail() -> None:
	try:
		raise ValueError("failure")
	except Exception:
		return
''',
			'''def fail() -> None:
	try:
		raise ValueError("failure")
	except ValueError:
		pass
''',
			id="narrow-exception-catch",
		),
	],
)
def test_selected_rules_have_isolated_negative_and_repair_fixtures(
	tmp_path: Path, rule: str, invalid_source: str, repaired_source: str
) -> None:
	_assert_rule_repair(tmp_path, rule, invalid_source, repaired_source)


def test_valid_parameterized_logs_and_logger_adapter_handler_are_accepted(
	tmp_path: Path,
) -> None:
	production = tmp_path.parent / f"valid-logging-{tmp_path.name}.py"
	production.write_text(
		'''import logging

logger = logging.getLogger(__name__)
adapter = logging.LoggerAdapter(logger, {})

def valid_logs() -> None:
	logger.info("value: %s", "first")
	try:
		raise ValueError("operation failed")
	except ValueError:
		adapter.exception("operation failed: %s", "value")
''',
		encoding="utf-8",
	)

	returncode, findings = _ruff_findings(production)

	assert returncode == 0
	assert not {"PLE1205", "PLE1206", "LOG004", "BLE001"} & findings


def test_policy_reports_unused_part_of_noqa_list(tmp_path: Path) -> None:
	production = tmp_path.parent / f"partial-noqa-{tmp_path.name}.py"
	production.write_text(
		"import json  # noqa: F401, F821\nvalue = missing\n", encoding="utf-8"
	)

	returncode, findings = _ruff_findings(production, select="F401,F821,RUF100")

	assert returncode == 1
	assert {"F821", "RUF100"} <= findings
	assert "F401" not in findings

	production.write_text("import json  # noqa: F401\nvalue = missing\n", encoding="utf-8")
	returncode, findings = _ruff_findings(production, select="F401,F821,RUF100")
	assert (returncode, findings) == (1, {"F821"})


def test_policy_accepts_used_rule_specific_noqa(tmp_path: Path) -> None:
	production = tmp_path.parent / f"used-noqa-{tmp_path.name}.py"
	production.write_text(
		"import pickle\n\npickle.loads(b'payload')  # noqa: S301\n",
		encoding="utf-8",
	)

	returncode, findings = _ruff_findings(production)

	assert returncode == 0
	assert not {"S301", "RUF100", "PGH004"} & findings


def test_rule_dispositions_cover_every_stable_pinned_ruff_rule() -> None:
	stable_rules = _stable_ruff_rules()
	inventory = _disposition_inventory()
	policy = tomllib.loads(POLICY.read_text(encoding="utf-8"))["lint"]
	assert policy["preview"] is False
	selectors = policy["select"]
	ignored = policy.get("ignore", []) + policy.get("extend-ignore", [])
	assert len(selectors) == len(set(selectors))
	assert set(selectors) <= stable_rules
	selected_by_policy = {
		code
		for code in stable_rules
		if any(code.startswith(selector) for selector in selectors)
		and not any(code.startswith(selector) for selector in ignored)
	}
	selected_in_inventory = {
		code for code, disposition in inventory.items() if disposition == "Enabled"
	}

	assert set(inventory) == stable_rules
	assert selected_in_inventory == selected_by_policy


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

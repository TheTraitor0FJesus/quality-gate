"""Exercise full-suite scheduling through real, isolated pytest processes."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from ruamel.yaml import YAML

REPOSITORY = Path(__file__).resolve().parents[1]


def test_trace_keeps_full_suite_sequential(pytestconfig: pytest.Config) -> None:
	from conftest import _configure_parallel_suite

	pytest.importorskip("xdist")
	options = SimpleNamespace(
		collectonly=False, usepdb=False, trace=True, numprocesses=None, dist="no"
	)
	config = SimpleNamespace(
		pluginmanager=pytestconfig.pluginmanager,
		getoption=lambda name, default=None: getattr(options, name, default),
		option=options,
		args=["tests"],
		inipath=REPOSITORY / "pyproject.toml",
		invocation_params=SimpleNamespace(dir=REPOSITORY),
	)

	_configure_parallel_suite(cast(pytest.Config, config))

	assert options.numprocesses is None
	assert options.dist == "no"


@pytest.fixture
def project() -> Iterator[Path]:
	temp_root = REPOSITORY / "temp"
	temp_root.mkdir(exist_ok=True)
	with tempfile.TemporaryDirectory(prefix="xp", dir=temp_root) as directory:
		yield Path(directory)


@pytest.mark.parametrize(
	("selection", "options", "expected", "cpu_count"),
	[
		("tests", [], {"gw0", "gw1"}, 2),
		("tests", [], {"gw0"}, 1),
		("tests", ["-n", "0"], {"master"}, None),
		("tests", ["-n", "1"], {"gw0"}, None),
		("tests/test_one.py", [], {"master"}, None),
		("tests", ["-p", "no:xdist"], {"master"}, None),
		("tests", ["--collect-only"], set(), None),
		("tests", ["--pdb"], {"master"}, None),
	],
)
def test_full_suite_parallelism_respects_explicit_and_focused_selections(
	project: Path, selection: str, options: list[str], expected: set[str], cpu_count: int | None
) -> None:
	if "gw0" in expected or "-n" in options:
		pytest.importorskip(
			"xdist", reason="install the test-parallel extra to verify xdist scheduling"
		)
	(project / "temp").mkdir()
	tests = project / "tests"
	tests.mkdir()
	(project / ".git").mkdir()
	(project / "pyproject.toml").write_text(
		'[tool.pytest.ini_options]\ntestpaths=["tests"]\n[tool.quality_gate_tests]\nworkers=2\n',
		encoding="utf-8",
	)
	shutil.copyfile(Path(__file__).with_name("conftest.py"), tests / "conftest.py")
	if cpu_count is not None:
		with (tests / "conftest.py").open("a", encoding="utf-8") as stream:
			stream.write(f"\nos.cpu_count = lambda: {cpu_count}\n")
	for index, name in enumerate(("one", "two")):
		(tests / f"test_{name}.py").write_text(
			"from pathlib import Path\n"
			"def test_probe(pytestconfig):\n"
			'    worker = getattr(pytestconfig, "workerinput", {}).get("workerid", "master")\n'
			f'    Path("observed-{index}.txt").write_text(worker)\n',
			encoding="utf-8",
		)
	environment = dict(os.environ, PYTHONPATH=str(REPOSITORY))
	environment.pop("PYTEST_ADDOPTS", None)
	environment.pop("PYTEST_PLUGINS", None)
	result = subprocess.run(
		[
			sys.executable,
			"-m",
			"pytest",
			"-p",
			"no:cacheprovider",
			"-q",
			"--basetemp",
			str(project / "temp/pytest"),
			*options,
			selection,
		],
		cwd=project,
		env=environment,
		check=False,
		capture_output=True,
		text=True,
		timeout=30,
	)
	assert result.returncode == 0, result.stdout + result.stderr
	observed = {path.read_text(encoding="utf-8") for path in project.glob("observed-*.txt")}
	assert observed == expected, result.stdout + result.stderr


def test_provider_full_pytest_ci_installs_the_parallel_extra() -> None:
	workflow = YAML(typ="safe").load(
		(REPOSITORY / ".github/workflows/quality.yml").read_text(encoding="utf-8")
	)
	steps = workflow["jobs"]["pytest"]["steps"]
	prepare_index = next(
		index for index, step in enumerate(steps) if step.get("id") == "policy_release"
	)
	pytest_index = next(
		index
		for index, step in enumerate(steps)
		if step.get("name") == "Run independent full pytest"
	)
	assert prepare_index < pytest_index
	assert workflow["jobs"]["pytest"]["env"]["QUALITY_GATE_TEST_PARALLEL"] == (
		"${{ github.repository == 'TheTraitor0FJesus/quality-gate' && '1' || '0' }}"
	)
	action = (REPOSITORY / ".github/actions/prepare/action.yml").read_text(encoding="utf-8")
	assert (
		'PYTHONPATH="$GITHUB_WORKSPACE/.quality-gate-ci" python -P -m quality_gate setup' in action
	)

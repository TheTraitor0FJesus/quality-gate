"""The public staged seam keeps scope waivers exact and exclusions unverified."""

from __future__ import annotations

import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

# Importing this function registers the fixture for tests in this module.
from test_native_gate_pytest import native_hook_root as native_hook_root
from test_native_gate_queue import (
	_GATE_TIMEOUT_SECONDS,
	_load_native_bridge,
	_prepare_native_fixture,
)

from quality_gate.hooks import commit_gate_timeout_seconds

UNCHECKED_EXIT = 2


def test_scope_waiver_cannot_hide_another_file_and_exclusions_are_visible(
	native_hook_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	bridge, _ = _load_native_bridge()
	repository, staged_path, _cache, _timeout = _prepare_native_fixture(
		native_hook_root, Path(__file__).resolve().parents[1], bridge, monkeypatch
	)
	version = f"{sys.version_info.major}.{sys.version_info.minor}"
	text = (
		staged_path.read_text(encoding="utf-8")
		.replace('domains = ["repository"]', 'domains = ["repository", "python"]')
		.replace(f"gate_timeout_seconds = {_GATE_TIMEOUT_SECONDS}", "gate_timeout_seconds = 120")
	)
	text += f'''\n[[python]]
name = "app"
path = "app"
python_version = "{version}"
dependency_inputs = []
test_paths = []
tests_applicable = false
tests_reason = "Scope contract fixture."
'''
	(repository / "app").mkdir()
	for name in ("app/main.py", "unknown_one.py", "unknown_two.py"):
		(repository / name).write_text("VALUE = 1\n", encoding="utf-8")

	def check(prefix: str) -> subprocess.CompletedProcess[str]:
		(repository / "quality-gate.toml").write_text(prefix + text, encoding="utf-8")
		subprocess.run(["git", "add", "--", "."], cwd=repository, check=True, capture_output=True)
		manifest = bridge._staged_manifest(repository)
		bridge.__dict__["COMMIT_GATE_TIMEOUT_SECONDS"] = commit_gate_timeout_seconds(manifest)
		result: subprocess.CompletedProcess[str] = bridge.run_released_command(
			repository,
			["--root", str(repository), "check", "--verbose"],
			manifest=manifest,
			capture_output=True,
		)
		return result

	today = date.today()
	waived = check(f'''[[waivers]]
kind = "standard"
check_id = "repository.python_analysis_scope"
target = "unknown_one.py::missing_owner"
reason = "One exact test exception."
approved_by = "human-reviewer"
reviewed_on = "{today}"
expires_on = "{today + timedelta(days=1)}"

''')
	assert waived.returncode == UNCHECKED_EXIT, waived.stdout + waived.stderr
	assert "repository.python_analysis_scope: failed" in waived.stdout
	assert "unknown_two.py" in waived.stdout
	assert "unknown_one.py" not in waived.stdout

	excluded = check("""[[python_scope_exclusions]]
name = "generated"
paths = ["unknown_*.py"]
reason = "Generated acceptance fixture."

""")
	assert excluded.returncode == UNCHECKED_EXIT, excluded.stdout + excluded.stderr
	assert "repository.python_analysis_scope: passed" in excluded.stdout
	assert "repository.python_analysis_exclusions: not_applicable" in excluded.stdout
	assert "Generated acceptance fixture." in excluded.stdout
	assert "not verified" in excluded.stdout
	assert "runtime" in excluded.stdout and "unchecked" in excluded.stdout

	conflicting = check("""[[python_scope_exclusions]]
name = "first"
paths = ["unknown_*.py"]
reason = "Generated acceptance fixture."
[[python_scope_exclusions]]
name = "second"
paths = ["unknown_one.py"]
reason = "A conflicting acceptance fixture."

""")
	assert conflicting.returncode == UNCHECKED_EXIT, conflicting.stdout + conflicting.stderr
	assert "repository.python_analysis_scope: failed" in conflicting.stdout
	assert "unknown_one.py: ambiguous_exclusion" in conflicting.stdout

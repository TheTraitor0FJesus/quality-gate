"""Bounded diagnostics for release verification failures."""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from test_runtime_cli import _environment, _manifest, _policy_release, _prepare_runtime

from quality_gate.environments.distribution import PolicyCache
from quality_gate.release_audit import enable_mypy_traceback_diagnostics, runtime_tooling_script
from quality_gate.release_diagnostics import (
	MAX_AUDIT_FAILURE_DIAGNOSTIC_BYTES,
	audit_failure_diagnostic,
	write_audit_diagnostic,
)


@pytest.mark.parametrize(
	"outcome", ["success", "wrong-version", "command-error", "unavailable", "changed"]
)
def test_runtime_tooling_probe_uses_selected_interpreter_and_rejects_failures(
	tmp_path: Path, outcome: str
) -> None:
	_manifest(tmp_path)
	source = tmp_path / "policy"
	_policy_release(source)
	cache = tmp_path / "cache"
	with (source / "release.toml").open("a", encoding="utf-8") as inventory:
		for name, pin in (("coverage", "7.17.5"), ("pytest", "9.1.1")):
			artifact = source / name
			artifact.write_bytes(name.encode())
			digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
			inventory.write(
				f'[[release.tools]]\nname = "{name}"\nversion = "{pin}"\n'
				f'path = "{name}"\nsha256 = "{digest}"\n'
			)
	PolicyCache(cache).sync(source)
	script = runtime_tooling_script()
	if outcome != "unavailable":
		runtime = _prepare_runtime(tmp_path, cache)
	if outcome == "changed":
		# Change the selected installation exactly as the probe takes its shared lease.
		script = (
			f"""
import sys
from pathlib import Path
def change_runtime(event, args):
    if event == 'fcntl.flock':
        Path({str(runtime / "unexpected")!r}).touch()
sys.addaudithook(change_runtime)
"""
			+ script
		)
	version = "7.17.4" if outcome == "wrong-version" else "7.17.5"
	(tmp_path / "coverage.py").write_text(
		f"print('Coverage.py, version {version}')\n"
		f"raise SystemExit({2 if outcome == 'command-error' else 0})\n",
		encoding="utf-8",
	)
	(tmp_path / "pytest.py").write_text("print('pytest 9.1.1')\n", encoding="utf-8")
	result = subprocess.run(
		[sys.executable, "-c", script, str(tmp_path), "v2.0.0", str(cache)],
		env=_environment(),
		cwd=tmp_path,
		capture_output=True,
		text=True,
		check=False,
		timeout=30,
	)
	assert result.returncode == (0 if outcome == "success" else 1), result.stderr
	if outcome == "success":
		assert str(runtime / "bin/python") in result.stdout
		assert "exit=0 Coverage.py, version 7.17.5" in result.stdout
		assert "exit=0 pytest 9.1.1" in result.stdout
	else:
		message = {
			"wrong-version": "coverage version differs from release inventory",
			"command-error": "returned non-zero exit status 2",
			"unavailable": "prepared component runtime is unavailable",
			"changed": "prepared component runtime is unavailable",
		}[outcome]
		assert message in result.stderr
		if outcome == "changed":
			assert (runtime / "unexpected").exists()
			assert "runtime tooling:" not in result.stdout


def test_audit_failure_diagnostic_contains_only_bounded_verdict_metadata(
	tmp_path: Path,
) -> None:
	private_detail = "unpublished audit report marker"
	verdict = SimpleNamespace(
		exit_code=1,
		results=(
			SimpleNamespace(
				check_id="audit.history",
				status=SimpleNamespace(value="failed"),
				findings=(SimpleNamespace(message=private_detail),),
				omitted_findings=0,
				summary=private_detail,
			),
			SimpleNamespace(
				check_id="audit.structure",
				status=SimpleNamespace(value="passed"),
				findings=(),
				omitted_findings=0,
				summary=private_detail,
			),
			SimpleNamespace(
				check_id="secrets.audit",
				status=SimpleNamespace(value="failed"),
				findings=(
					SimpleNamespace(message=(f"quality_gate/leaked.py:9: error: {private_detail}")),
				),
				omitted_findings=0,
				summary=private_detail,
			),
		),
	)
	evidence = tmp_path / "audit-diagnostic.json"

	write_audit_diagnostic(evidence, verdict=verdict)
	diagnostic = audit_failure_diagnostic(evidence)

	assert "Quality Gate audit: exit code 1" in diagnostic
	assert "audit.history: failed (findings=1)" in diagnostic
	assert "audit.structure: passed" in diagnostic
	assert private_detail not in diagnostic
	assert "locations=quality_gate/leaked.py:9" not in diagnostic
	assert len(diagnostic.encode("utf-8")) <= MAX_AUDIT_FAILURE_DIAGNOSTIC_BYTES


def test_audit_failure_diagnostic_reports_only_mypy_location(tmp_path: Path) -> None:
	private_detail = "private credential marker that must not escape"
	verdict = SimpleNamespace(
		exit_code=1,
		results=(
			SimpleNamespace(
				check_id="python.component_1.mypy",
				status=SimpleNamespace(value="failed"),
				findings=(
					SimpleNamespace(
						message=(
							r"C:\workspace\quality_gate\editing\edit_check.py:17:4: error: "
							+ f"{private_detail} [assignment]"
						)
					),
					SimpleNamespace(
						message=(
							f"quality_gate/../leaked.py:99: error: {private_detail} [assignment]"
						)
					),
					SimpleNamespace(
						path="quality_gate/release_diagnostics.py",
						line=23,
						message=private_detail,
					),
				),
				omitted_findings=0,
				summary=private_detail,
			),
			SimpleNamespace(
				check_id="python.component_1.ruff",
				status=SimpleNamespace(value="failed"),
				findings=(
					SimpleNamespace(
						message=(
							"F821 Undefined name marker\n  --> "
							"quality_gate/release_diagnostics.py:29:8"
						)
					),
				),
				omitted_findings=0,
				summary=private_detail,
			),
			SimpleNamespace(
				check_id="python.component_2.mypy",
				status=SimpleNamespace(value="failed"),
				findings=(
					SimpleNamespace(
						message=(
							"Traceback (most recent call last):\n"
							'\x1b[36m  File "C:\\tools\\mypy\\build.py", '
							"line 404, in build\x1b[0m\n"
							f"AssertionError: {private_detail}"
						)
					),
				),
				omitted_findings=0,
				summary=private_detail,
			),
		),
	)
	evidence = tmp_path / "audit-diagnostic.json"

	write_audit_diagnostic(evidence, verdict=verdict)
	diagnostic = audit_failure_diagnostic(evidence)

	assert "python.component_1.mypy: failed (findings=3)" in diagnostic
	assert "locations=quality_gate/editing/edit_check.py:17" in diagnostic
	assert "quality_gate/release_diagnostics.py:23" in diagnostic
	assert "python.component_1.ruff: failed (findings=1)" in diagnostic
	assert "locations=quality_gate/release_diagnostics.py:29" in diagnostic
	assert "codes=assignment" in diagnostic
	assert "codes=F821" in diagnostic
	assert "markers=error-marker,source-file" in diagnostic
	assert "category=source-error" in diagnostic
	assert "python.component_2.mypy: failed (findings=1)" in diagnostic
	assert "frames=build.py:build:404" in diagnostic
	assert "exception=AssertionError" in diagnostic
	assert "category=tool-crash" in diagnostic
	assert "quality_gate/../leaked.py" not in diagnostic
	assert private_detail not in diagnostic


def test_mypy_traceback_hint_does_not_misclassify_error_as_tool_crash(
	tmp_path: Path,
) -> None:
	evidence = tmp_path / "audit-diagnostic.json"
	verdict = SimpleNamespace(
		exit_code=1,
		results=(
			SimpleNamespace(
				check_id="python.component_1.mypy",
				status=SimpleNamespace(value="failed"),
				findings=(
					SimpleNamespace(
						message=(
							"mypy: error: unexpected output; "
							"use --show-traceback to print a traceback"
						),
					),
				),
				omitted_findings=0,
			),
		),
	)

	write_audit_diagnostic(evidence, verdict=verdict)
	diagnostic = audit_failure_diagnostic(evidence)

	assert "category=tool-crash" not in diagnostic
	assert "category=other-error" in diagnostic
	assert "markers=error-marker,traceback-hint" in diagnostic


def test_mypy_source_error_in_native_cache_is_not_a_cache_failure(tmp_path: Path) -> None:
	evidence = tmp_path / "audit-diagnostic.json"
	verdict = SimpleNamespace(
		exit_code=1,
		results=(
			SimpleNamespace(
				check_id="python.component_1.mypy",
				status=SimpleNamespace(value="failed"),
				findings=(
					SimpleNamespace(
						message=(
							"python.exe -m mypy --cache-dir C:\\qg\\mypy_cache "
							"quality_gate/process/native_cache.py\n\n"
							"quality_gate/process/native_cache.py:17: error: "
							"Incompatible types in assignment [assignment]"
						),
					),
				),
				omitted_findings=0,
			),
		),
	)

	write_audit_diagnostic(evidence, verdict=verdict)
	diagnostic = audit_failure_diagnostic(evidence)

	assert "category=source-error" in diagnostic
	assert "category=cache-error" not in diagnostic
	assert "C:\\qg\\mypy_cache" not in diagnostic


def test_mypy_internal_error_with_source_path_is_classified_as_tool_crash(
	tmp_path: Path,
) -> None:
	evidence = tmp_path / "audit-diagnostic.json"
	verdict = SimpleNamespace(
		exit_code=1,
		results=(
			SimpleNamespace(
				check_id="python.component_1.mypy",
				status=SimpleNamespace(value="failed"),
				findings=(
					SimpleNamespace(
						message=(
							"python.exe -m mypy quality_gate/foo.py\n\n"
							"Traceback (most recent call last):\n"
							'  File "C:\\source\\quality_gate\\foo.py", '
							"line 17, in check\nRuntimeError: INTERNAL ERROR"
						),
					),
				),
				omitted_findings=0,
			),
		),
	)

	write_audit_diagnostic(evidence, verdict=verdict)
	diagnostic = audit_failure_diagnostic(evidence)

	assert "category=tool-crash" in diagnostic
	assert "category=source-error" not in diagnostic


def test_mypy_diagnostic_reports_truncated_unparsed_traceback_safely(
	tmp_path: Path,
) -> None:
	evidence = tmp_path / "audit-diagnostic.json"
	verdict = SimpleNamespace(
		exit_code=1,
		results=(
			SimpleNamespace(
				check_id="python.component_1.mypy",
				status=SimpleNamespace(value="failed"),
				findings=(
					SimpleNamespace(
						message=(
							"Traceback (most recent call last):\n"
							'  File "C:\\tools\\mypy\\build.py", line 404, in <listcomp>\n'
							"[output truncated]"
						),
					),
				),
				omitted_findings=0,
			),
		),
	)

	write_audit_diagnostic(evidence, verdict=verdict)
	diagnostic = audit_failure_diagnostic(evidence)

	assert "markers=output-truncated,traceback-header,traceback-unparsed-frame" in diagnostic
	assert "C:\\tools" not in diagnostic


def test_release_audit_requests_traceback_for_mypy_only() -> None:
	commands = (
		("python.component_1.mypy", ["python", "-m", "mypy"], 60),
		("python.component_1.ruff", ["python", "-m", "ruff"], 60),
	)
	runner = ModuleType("runner")
	runner.__dict__["_component_commands"] = lambda: list(commands)

	enable_mypy_traceback_diagnostics(runner)
	actual = runner.__dict__["_component_commands"]()

	assert actual == [
		("python.component_1.mypy", ["python", "-m", "mypy", "--show-traceback"], 60),
		("python.component_1.ruff", ["python", "-m", "ruff"], 60),
	]


def test_audit_failure_diagnostic_reports_safe_exception_metadata(tmp_path: Path) -> None:
	evidence = tmp_path / "audit-diagnostic.json"
	private_detail = "scanner output must not escape"

	write_audit_diagnostic(
		evidence,
		exception_type="QualityGateError",
		report_rendered=False,
	)
	diagnostic = audit_failure_diagnostic(evidence)

	assert "Quality Gate audit exited before a verdict (QualityGateError)" in diagnostic
	assert "Audit report rendered: no" in diagnostic
	assert private_detail not in diagnostic


def test_audit_failure_diagnostic_reports_safe_exception_frames(tmp_path: Path) -> None:
	evidence = tmp_path / "audit-diagnostic.json"
	frames = (
		("runner_audit.py", "_check_history", 431),
		("runner_snapshot.py", "bootstrap_audit", 193),
	)

	write_audit_diagnostic(
		evidence,
		exception_type="ValueError",
		exception_frames=frames,
		report_rendered=False,
	)
	diagnostic = audit_failure_diagnostic(evidence)

	assert "runner_audit.py:_check_history:431" in diagnostic
	assert "runner_snapshot.py:bootstrap_audit:193" in diagnostic
	assert "Audit report rendered: no" in diagnostic


def test_audit_failure_diagnostic_truncates_large_verdicts(tmp_path: Path) -> None:
	verdict = SimpleNamespace(
		exit_code=1,
		results=tuple(
			SimpleNamespace(
				check_id=f"audit.{index:03d}-" + "x" * 48,
				status=SimpleNamespace(value="failed"),
				findings=(),
				omitted_findings=0,
				summary="detail omitted",
			)
			for index in range(300)
		),
	)
	evidence = tmp_path / "audit-diagnostic.json"

	write_audit_diagnostic(evidence, verdict=verdict)
	diagnostic = audit_failure_diagnostic(evidence)

	assert len(diagnostic.encode("utf-8")) <= MAX_AUDIT_FAILURE_DIAGNOSTIC_BYTES
	assert "audit diagnostic truncated" in diagnostic


@pytest.mark.parametrize("root", ["quality_gate", "tests", "scripts"])
def test_ruff_diagnostics_retain_repository_locations(root: str) -> None:
	from quality_gate.release_static_diagnostics import (
		static_check_diagnostic_line,
		static_check_record,
	)

	check_id = "python.component_1.ruff"
	record = static_check_record(
		check_id, [{"message": (f"PLW1510 private detail\n  --> {root}/test_probe.py:94:11\n")}]
	)
	line = static_check_diagnostic_line(check_id, record, "failed")
	assert f"locations={root}/test_probe.py:94" in line
	assert "codes=PLW1510" in line
	assert "private detail" not in line

"""Dependency timing scopes retain repository-relative inputs."""

from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from runner_operation_fixtures import (
	isolate_runner_unit_tests_from_host_gate_slots,
	use_long_windows_staging_limit_for_gate_temp_workspace,
)
from test_runner import FIXTURES

from quality_gate import runner
from quality_gate.launcher import PreparedEnvironment


def test_deptry_timing_scope_uses_repository_relative_dependency_paths(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	component = runner.PythonComponent(
		path=tmp_path / "quality_gate",
		tests=None,
		requirements=None,
		typecheck=True,
		dependency_inputs=(tmp_path / "pyproject.toml", tmp_path / "requirements.in"),
	)
	observed: dict[str, str] = {}

	def capture(
		check_id: str,
		scope: str,
		_check: object,
		*,
		process_required: bool = False,
	) -> runner.CheckResult:
		observed["check_id"] = check_id
		observed["scope"] = scope
		assert process_required
		return runner.CheckResult(
			check_id,
			runner.Status.NOT_APPLICABLE,
			"captured telemetry scope",
			recovery_action="none required for this fixture",
		)

	monkeypatch.setattr(runner, "observe_check", capture)
	result = runner._dependency_hygiene_result(
		tmp_path,
		runner.load_manifest(FIXTURES / "valid"),
		component,
		cast(PreparedEnvironment, SimpleNamespace()),
		1,
		None,
		tmp_path / "deptry.json",
		time.monotonic() + 30,
	)

	assert result.check_id == "python.component_1.deptry"
	assert observed == {
		"check_id": "python.component_1.deptry",
		"scope": "quality_gate; dependencies=pyproject.toml,requirements.in",
	}


def test_unmeasured_deptry_scope_uses_repository_relative_dependency_paths() -> None:
	root = FIXTURES / "valid"
	results = runner._OperationResults(root)
	manifest = runner.load_manifest(root)
	component = replace(manifest.python[0], dependency_inputs=("pyproject.toml",))
	results.manifest = replace(manifest, python=(component,))

	assert results.scope_for("python.component_1.deptry") == ("app; dependencies=pyproject.toml")


__all__ = [
	"use_long_windows_staging_limit_for_gate_temp_workspace",
	"isolate_runner_unit_tests_from_host_gate_slots",
]

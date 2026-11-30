"""Managed edit coverage and freshness use the full Python owner contract."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from test_edit_types import (
	CANDIDATE_RELEASE,
	_prepare_candidate_runtime,
	_run_candidate_types,
)

pytest_plugins = ("test_edit_types",)


def test_candidate_typing_checks_external_tests_and_auxiliary_globs(
	argus_project: Path,
	candidate_typing_cache: Path,
	candidate_engine_wheel: Path,
	typing_environment: Path,
) -> None:
	manifest = argus_project / "quality-gate.toml"
	manifest.write_text(
		manifest.read_text(encoding="utf-8")
		.replace("test_paths = []", 'test_paths = ["external_tests"]', 1)
		.replace("tests_applicable = false", "tests_applicable = true", 1)
		.replace('tests_reason = "Disposable ARGUS layout acceptance fixture."\n', "", 1)
		.replace(
			'source_roots = ["scripts", "apscheduler"]',
			'source_roots = ["scripts", "apscheduler"]\nanalysis_paths = ["tools/**/*.py"]',
		),
		encoding="utf-8",
	)
	for directory in ("external_tests", "tools"):
		(argus_project / directory).mkdir()
	bad = "def result() -> tuple[int, str]:\n\treturn (1, 2)\n"
	good = 'def result() -> tuple[int, str]:\n\treturn (1, "ok")\n'
	paths = ("external_tests/test_result.py", "tools/helper.py", "bot/stubs/probe.pyi")
	for path in paths:
		(argus_project / path).write_text(bad, encoding="utf-8")
	(argus_project / "scripts/rendering.py").write_text(
		"def render(value: int) -> str:\n\treturn str(value)\n", encoding="utf-8"
	)
	runtime = _prepare_candidate_runtime(argus_project, candidate_typing_cache, typing_environment)
	try:
		code, result = _run_candidate_types(
			argus_project, candidate_typing_cache, candidate_engine_wheel, paths[0]
		)
		assert (code, result["status"]) == (1, "failed"), result
		component = result["components"][0]
		assert {item["path"] for item in component["diagnostics"]} == set(paths)
		assert all(item["code"] == "return-value" for item in component["diagnostics"])
		before = result["freshness_sha256"]
		for path in paths:
			(argus_project / path).write_text(good, encoding="utf-8")
		code, repaired = _run_candidate_types(
			argus_project, candidate_typing_cache, candidate_engine_wheel, paths[1]
		)
		assert (code, repaired["status"]) == (0, "passed"), repaired
		assert repaired["freshness_sha256"] != before
		assert repaired["selections"][0]["policy_release"] == CANDIDATE_RELEASE
	finally:
		shutil.rmtree(runtime)

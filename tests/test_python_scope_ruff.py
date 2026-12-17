"""The public managed Ruff seam shares owner and exclusion semantics."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from edit_check_support78 import edit_cache as edit_cache
from edit_check_support78 import invoke, managed, request

from quality_gate.core.contracts import load_manifest
from quality_gate.environments.runtime import RuntimeManager


def test_managed_ruff_owns_external_tests_and_auxiliary_files(
	edit_cache: Path, tmp_path: Path
) -> None:
	managed(tmp_path, edit_cache, setup=False)
	for directory in ("external_tests", "tools"):
		(tmp_path / directory).mkdir()
	paths = ("external_tests/conftest.py", "tools/helper.py", "generated.py")
	for path in paths:
		(tmp_path / path).write_bytes(b"import os\nVALUE=1\n")
	manifest_path = tmp_path / "quality-gate.toml"
	manifest_path.write_text(
		"[[python_scope_exclusions]]\n"
		'name = "generated"\n'
		'paths = ["generated.py"]\n'
		'reason = "Generated fixture."\n'
		+ manifest_path.read_text(encoding="utf-8")
		.replace("test_paths = []", 'test_paths = ["external_tests"]')
		.replace("tests_applicable = false", "tests_applicable = true")
		.replace('tests_reason = "Disposable lint-only fixture."\n', "")
		+ 'analysis_paths = ["tools/**/*.py"]\n',
		encoding="utf-8",
	)
	manifest = load_manifest(tmp_path)
	RuntimeManager(edit_cache).ensure(
		tmp_path,
		manifest,
		manifest.python[0],
		python_executable=Path(sys.executable),
		install=lambda *_: None,
	)

	def check() -> tuple[int, dict[str, Any]]:
		payload = request(tmp_path, edit_cache, *paths)
		payload["phase"] = "validate"
		return invoke(payload)

	code, negative = check()
	assert (code, negative["status"]) == (1, "failed"), negative
	records = {item["path"]: item for item in negative["files"]}
	for path in paths[:2]:
		assert records[path]["coverage"] == "managed", negative
		assert records[path]["component"] == "app"
		assert any(item["rule"] == "F401" for item in records[path]["findings"])
	assert records[paths[2]]["coverage"] == "excluded"
	assert records[paths[2]]["status"] == "not_applicable"
	assert records[paths[2]]["findings"] == []
	assert len(negative["selections"]) == 1
	for path in paths[:2]:
		(tmp_path / path).write_bytes(b"VALUE = 1\n")
	code, repaired = check()
	assert (code, repaired["status"]) == (0, "passed"), repaired
	assert (tmp_path / paths[2]).read_bytes() == b"import os\nVALUE=1\n"
	manifest_path.write_text(
		manifest_path.read_text(encoding="utf-8").replace("tools/**/*.py", "tools/*.py"),
		encoding="utf-8",
	)
	code, changed = check()
	assert (code, changed["status"]) == (0, "passed"), changed
	before = repaired["selections"][0]
	after = changed["selections"][0]
	assert after["python"] == before["python"]
	assert after["runtime_fingerprint"] != before["runtime_fingerprint"]


def test_managed_ruff_reports_noqa_only_with_complete_file_evidence(
	edit_cache: Path, tmp_path: Path
) -> None:
	managed(tmp_path, edit_cache, setup=False)
	(tmp_path / "src/selected.py").write_bytes(b"import os  # noqa: F401, F821\n\nVALUE = 1\n")
	(tmp_path / "src/unselected.py").write_bytes(b"VALUE = 1  # noqa: F821\n")
	manifest = load_manifest(tmp_path)
	RuntimeManager(edit_cache).ensure(
		tmp_path,
		manifest,
		manifest.python[0],
		python_executable=Path(sys.executable),
		install=lambda *_: None,
	)

	def check(*paths: str) -> tuple[int, dict[str, Any]]:
		payload = request(tmp_path, edit_cache, *paths)
		payload["phase"] = "validate"
		return invoke(payload)

	code, partial = check("src/selected.py")
	assert (code, partial["status"]) == (1, "failed"), partial
	selected = partial["files"][0]
	assert selected["path"] == "src/selected.py"
	assert {item["rule"] for item in selected["findings"]} == {"RUF100"}
	assert all(item["rule"] != "F401" for item in selected["findings"])
	assert all(item["path"] != "src/unselected.py" for item in partial["files"])

	(tmp_path / "src/selected.py").write_bytes(b"import os  # noqa: F401\n\nVALUE = 1\n")
	code, repaired = check("src/selected.py")
	assert (code, repaired["status"]) == (0, "passed"), repaired
	assert repaired["files"][0]["findings"] == []

	code, complete = check("src/selected.py", "src/unselected.py")
	assert (code, complete["status"]) == (1, "failed"), complete
	records = {item["path"]: item for item in complete["files"]}
	assert records["src/selected.py"]["findings"] == []
	assert {item["rule"] for item in records["src/unselected.py"]["findings"]} == {"RUF100"}

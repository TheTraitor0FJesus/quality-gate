"""Release workspace path contract tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import quality_gate.release as release
import quality_gate.release_audit as release_audit
from quality_gate.release import WINDOWS_MAX_WORKSPACE_PATH_CHARS, ReleaseControllerError

MAX_WINDOWS_WORKSPACE_CHARS = 180
MAX_CACHE_KEY_CHARS = 11
SHA256_HEX_CHARS = 64


def test_windows_release_workspace_path_accepts_the_limit(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	assert WINDOWS_MAX_WORKSPACE_PATH_CHARS == MAX_WINDOWS_WORKSPACE_CHARS
	final_path = Path("C:\\" + "x" * (WINDOWS_MAX_WORKSPACE_PATH_CHARS - len("C:\\")))
	monkeypatch.setattr(release, "_windows_final_path", lambda _: final_path)

	assert len(str(release._checked_windows_workspace_path(tmp_path))) == (
		WINDOWS_MAX_WORKSPACE_PATH_CHARS
	)


def test_windows_release_workspace_path_reports_actual_overflow(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	actual_length = WINDOWS_MAX_WORKSPACE_PATH_CHARS + 7
	final_path = Path("C:\\" + "x" * (actual_length - len("C:\\")))
	monkeypatch.setattr(release, "_windows_final_path", lambda _: final_path)

	with pytest.raises(ReleaseControllerError) as error:
		release._checked_windows_workspace_path(tmp_path)

	assert f"actual final path is {actual_length} characters" in str(error.value)
	assert f"limit is {WINDOWS_MAX_WORKSPACE_PATH_CHARS}" in str(error.value)
	assert "shorten the parent by at least 7 characters" in str(error.value)
	assert "shorten/move the worktree directory" in str(error.value)
	assert "changing only the Git branch name does not shorten the directory" in str(error.value)


def test_release_audit_cache_uses_a_short_external_directory(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	cache_parent = tmp_path / "cache"
	cache_parent.mkdir()
	source = tmp_path / "source"
	source.mkdir()
	monkeypatch.setattr(release_audit, "_validate_windows_runtime_path_budget", lambda *_: None)
	cache_key = "LOCALAPPDATA" if os.name == "nt" else "XDG_CACHE_HOME"

	with release_audit.release_cache_environment(source, {}, cache_parent=cache_parent) as (
		cache_root,
		environment,
	):
		assert cache_root.parent == cache_parent.resolve()
		assert cache_root.name.startswith("qg-")
		assert len(cache_root.name) <= MAX_CACHE_KEY_CHARS
		assert environment[cache_key] == str(cache_root)
		if os.name == "nt":
			paths = release_audit._runtime_tool_paths(
				Path(__file__).parents[1], Path("C:/qg-12345678")
			)
			assert all(
				len(str(path)) <= release_audit.WINDOWS_RUNTIME_PATH_LIMIT_CHARS for path in paths
			)


def test_runtime_path_preflight_does_not_read_missing_dependency_input(tmp_path: Path) -> None:
	(tmp_path / "quality-gate.toml").write_bytes(
		(Path(__file__).parents[1] / "quality-gate.toml").read_bytes()
	)
	assert not (tmp_path / "pyproject.toml").exists()
	paths = release_audit._runtime_tool_paths(tmp_path, tmp_path / "cache")
	assert paths
	assert all(
		len(path.parts[-3].removeprefix("env-")) == SHA256_HEX_CHARS
		for path in paths
		if path.name == "python.exe"
	)


@pytest.mark.skipif(os.name != "nt", reason="Windows runtime paths use the MAX_PATH budget")
def test_release_audit_rejects_runtime_path_over_budget_before_preparation(
	tmp_path: Path,
) -> None:
	source = tmp_path / "source"
	source.mkdir()
	for name in ("quality-gate.toml", "pyproject.toml"):
		(source / name).write_bytes((Path(__file__).parents[1] / name).read_bytes())
	base_length = len(str(tmp_path)) + 1
	cache_parent = tmp_path / ("p" * max(1, 150 - base_length))
	cache_parent.mkdir()

	with pytest.raises(release_audit.ReleaseCacheError, match="runtime cache path is too long"):
		with release_audit.release_cache_environment(source, {}, cache_parent=cache_parent):
			pytest.fail("runtime preparation was reached with an unsafe cache path")

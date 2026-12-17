from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path


def _settings_root(
	environment: Mapping[str, str] | None = None, profile: Path | None = None
) -> Path:
	selected_environment = os.environ if environment is None else environment
	configured_root = selected_environment.get("CODEX_HOME")
	if configured_root:
		return Path(configured_root)
	return (Path.home() if profile is None else profile) / ".codex"


def _hook_paths(
	environment: Mapping[str, str] | None = None, profile: Path | None = None
) -> tuple[Path, Path, Path]:
	hooks = _settings_root(environment, profile) / "MY-SETTINGS" / "hooks"
	return hooks, hooks / "setup_native_hooks.py", hooks.parent / "HOOKS.md"


def test_native_hook_paths_follow_explicit_settings_root(tmp_path: Path) -> None:
	selected_root = tmp_path / "selected"
	profile = tmp_path / "profile"
	assert _hook_paths({"CODEX_HOME": str(selected_root)}, profile) == (
		selected_root / "MY-SETTINGS" / "hooks",
		selected_root / "MY-SETTINGS" / "hooks" / "setup_native_hooks.py",
		selected_root / "MY-SETTINGS" / "HOOKS.md",
	)


def test_native_hook_paths_use_profile_root_when_unset(tmp_path: Path) -> None:
	profile = tmp_path / "profile"
	assert _hook_paths({}, profile)[0] == profile / ".codex" / "MY-SETTINGS" / "hooks"


def test_missing_explicit_native_root_does_not_select_profile_files(tmp_path: Path) -> None:
	selected_root = tmp_path / "missing"
	profile = tmp_path / "profile"
	(profile / ".codex" / "MY-SETTINGS" / "hooks").mkdir(parents=True)
	(profile / ".codex" / "MY-SETTINGS" / "hooks" / "pre-push").write_text(
		"decoy\n", encoding="utf-8"
	)
	selected_hooks = _hook_paths({"CODEX_HOME": str(selected_root)}, profile)[0]

	assert selected_hooks == selected_root / "MY-SETTINGS" / "hooks"
	assert not (selected_hooks / "pre-push").exists()

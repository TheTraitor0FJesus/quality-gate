"""Release workspace path contract tests."""

from __future__ import annotations

from pathlib import Path

import quality_gate.release_audit as release_audit

MAX_CACHE_KEY_CHARS = 11


def test_release_audit_cache_uses_a_short_external_directory(tmp_path: Path) -> None:
	cache_parent = tmp_path / "cache"
	cache_parent.mkdir()
	source = tmp_path / "source"
	source.mkdir()
	cache_key = "XDG_CACHE_HOME"

	with release_audit.release_cache_environment(source, {}, cache_parent=cache_parent) as (
		cache_root,
		environment,
	):
		assert cache_root.parent == cache_parent.resolve()
		assert cache_root.name.startswith("qg-")
		assert len(cache_root.name) <= MAX_CACHE_KEY_CHARS
		assert environment[cache_key] == str(cache_root)

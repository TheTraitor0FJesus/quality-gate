"""Races after release preparation has validated its input."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from release_prepare_fixture import consumer as consumer
from test_release_prepare import _INVALID, _run, _start_operation


@pytest.mark.parametrize("operation", ["patch", "--resume", "--undo"])
def test_writer_to_displaced_original_can_recover_its_edit(
	consumer: Path,
	monkeypatch: pytest.MonkeyPatch,
	operation: str,
	capsys: pytest.CaptureFixture[str],
) -> None:
	version = consumer / ".release/version.toml"
	_start_operation(consumer, monkeypatch, operation, version)
	link = os.link
	alias = consumer / "writer"
	link(version, alias)
	writer = alias.open("ab") if os.name != "nt" else None

	def install(
		source: str,
		target: str,
		*,
		src_dir_fd: int | None = None,
		dst_dir_fd: int | None = None,
		follow_symlinks: bool = True,
	) -> None:
		if Path(target).name == version.name:
			if writer is not None:
				writer.write(b"# user edit")
				writer.flush()
			else:
				with alias.open("ab") as stream:
					stream.write(b"# user edit")
			alias.unlink()
		link(
			source,
			target,
			src_dir_fd=src_dir_fd,
			dst_dir_fd=dst_dir_fd,
			follow_symlinks=follow_symlinks,
		)

	monkeypatch.setattr(os, "link", install)
	try:
		assert _run(monkeypatch, consumer, operation) == _INVALID
	finally:
		if writer is not None:
			writer.close()
	assert "concurrent edit" in capsys.readouterr().out
	assert any(
		path.read_bytes().endswith(b"# user edit")
		for path in (consumer / "temp").glob("release-original-*")
	)
	assert (consumer / "temp/release-prepare.json").is_file()


@pytest.mark.parametrize("operation", ["patch", "--resume", "--undo"])
def test_replaced_journal_prevents_success(
	consumer: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
	version = consumer / ".release/version.toml"
	_start_operation(consumer, monkeypatch, operation, version)
	journal = consumer / "temp/release-prepare.json"
	link = os.link

	def install(
		source: str,
		target: str,
		*,
		src_dir_fd: int | None = None,
		dst_dir_fd: int | None = None,
		follow_symlinks: bool = True,
	) -> None:
		if Path(target).name == version.name:
			journal.rename(consumer / "retained")
			journal.write_bytes(b"foreign")
		link(
			source,
			target,
			src_dir_fd=src_dir_fd,
			dst_dir_fd=dst_dir_fd,
			follow_symlinks=follow_symlinks,
		)

	monkeypatch.setattr(os, "link", install)
	assert _run(monkeypatch, consumer, operation) == _INVALID
	assert journal.read_bytes() == b"foreign"
	assert (consumer / "retained").is_file()


@pytest.mark.skipif(os.name == "nt", reason="Windows holds the directory against rename")
def test_state_moved_before_journal_install_keeps_plan_with_lock(
	consumer: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
	from quality_gate import release_prepare

	state = consumer / "temp"
	held = consumer / "held-state"
	version = consumer / ".release/version.toml"
	before = version.read_bytes()
	plan = release_prepare._plan

	def move(root: Path, increment: str) -> dict[str, object]:
		result = plan(root, increment)
		state.rename(held)
		state.mkdir()
		return result

	monkeypatch.setattr(release_prepare, "_plan", move)
	assert _run(monkeypatch, consumer, "patch") == _INVALID
	assert "directory moved" in capsys.readouterr().out
	assert (held / "release-prepare.json").is_file()
	assert not list(state.iterdir())
	assert version.read_bytes() == before

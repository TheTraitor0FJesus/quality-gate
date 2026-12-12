"""Local recoverable preparation; no Git index, network or publication mutations."""

from __future__ import annotations

import base64
import json
import os
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import cast

from .path_safety import is_link_or_reparse
from .publication import PublicationError, _version
from .publication_config import validate_config
from .publication_evidence import record, records
from .publication_flow_support import _authority, _toml
from .release_edit import projection_edit, registration_edit
from .release_write import held_directory, read_at, remove_owned, retain_original, write_at
from .release_write import replace as _replace

_LIMIT = 1024 * 1024
_MAX_FILES = 64
_RECOVERY = (
	"inspect temp/release-prepare.json; use release prepare --resume or --undo "
	"after resolving concurrent edits"
)


def _git(root: Path, *arguments: str) -> str:
	try:
		result = subprocess.run(
			["git", "-C", str(root), *arguments], capture_output=True, timeout=30, check=False
		)
	except subprocess.TimeoutExpired as error:
		raise PublicationError(
			"local Git metadata lookup timed out; retry after resolving the blocked Git process"
		) from error
	if result.returncode:
		raise PublicationError(
			"cannot resolve committed version metadata; use a repository with an existing HEAD"
		)
	return result.stdout.decode("utf-8").strip()


def _path(root: Path, relative: str, *, missing: bool = False) -> Path:
	parts = relative.split("/")
	if (
		not relative
		or parts[0].casefold() == ".git"
		or any(p in {"", ".", ".."} or ":" in p or "\\" in p for p in parts)
	):
		raise PublicationError("unsafe preparation path")
	path = root
	for part in parts:
		path /= part
		try:
			info = path.lstat()
		except FileNotFoundError:
			if missing:
				continue
			raise PublicationError(f"missing preparation file: {relative}") from None
		if is_link_or_reparse(info):
			raise PublicationError(f"unsafe symlink/reparse preparation path: {relative}")
	if not path.resolve().is_relative_to(root):
		raise PublicationError("preparation path escapes the repository")
	return path


def _read(root: Path, relative: str, *, limit: int = _LIMIT) -> bytes:
	path = _path(root, relative)
	if not path.is_file() or path.stat().st_size > limit:
		raise PublicationError(f"preparation requires a bounded regular file: {relative}")
	return path.read_bytes()


def _edit_target(relative: str) -> None:
	if relative.casefold() in {
		".release/notes.md",
		".release/publisher.toml",
		".release/preparation.toml",
		"quality-gate.toml",
	} or relative.split("/")[0].casefold() in {".git", "temp"}:
		raise PublicationError(f"protected preparation path: {relative}")


def _checked_head(root: Path, old: str) -> str:
	head = _git(root, "rev-parse", "HEAD")
	if _authority(_git(root, "show", "HEAD:.release/version.toml")) != old:
		raise PublicationError(
			"a version preparation is already pending; resume or undo that candidate first"
		)
	try:
		remote = subprocess.run(
			["git", "-C", str(root), "symbolic-ref", "refs/remotes/origin/HEAD"],
			capture_output=True,
			text=True,
			timeout=30,
			check=False,
		)
	except subprocess.TimeoutExpired as error:
		raise PublicationError("local default-branch lookup timed out") from error
	if remote.returncode == 0:
		base = _git(root, "merge-base", "HEAD", remote.stdout.strip())
		if _authority(_git(root, "show", f"{base}:.release/version.toml")) != old:
			raise PublicationError(
				"this branch already contains a pending version bump relative to its default base"
			)
	return head


def _registrations(content: str) -> list[dict[str, object]]:
	preparation = _toml(content)
	if preparation.get("schema") != 1 or set(preparation) != {"schema", "registrations"}:
		raise PublicationError("unsupported preparation configuration")
	items = records(preparation["registrations"], "registrations")
	for registration in items:
		if set(registration) != {"path", "key", "kind"}:
			raise PublicationError("invalid preparation registration")
	return items


def _plan(
	root: Path, increment: str, retained: dict[str, bytes] | None = None
) -> dict[str, object]:
	originals: dict[str, bytes] = {}
	edits: dict[str, bytes] = {}
	identities: dict[str, str] = {}

	def read(relative: str) -> str:
		identity = relative.casefold()
		if identity in identities and identities[identity] != relative:
			raise PublicationError("ambiguous preparation paths differ only in case")
		identities[identity] = relative
		if relative not in originals:
			originals[relative] = (
				retained[relative] if retained is not None else _read(root, relative)
			)
		return edits.get(relative, originals[relative]).decode("utf-8")

	old = _authority(read(".release/version.toml"))
	major, minor, patch = _version(old)
	new = {
		"patch": f"{major}.{minor}.{patch + 1}",
		"minor": f"{major}.{minor + 1}.0",
		"major": f"{major + 1}.0.0",
	}[increment]
	_version(new)
	head = _checked_head(root, old)
	config = _toml(read(".release/publisher.toml"))
	validate_config(config)
	projections: list[dict[str, object]] = [
		{"path": ".release/version.toml", "format": "toml", "key": "version"},
		*records(config.get("projections", []), "projections"),
	]
	seen: set[tuple[str, str]] = set()
	for projection in projections:
		relative = str(projection["path"])
		_edit_target(relative)
		identity = (relative, str(projection["key"]))
		if identity in seen:
			raise PublicationError("duplicate version projection")
		seen.add(identity)
		edits[relative] = projection_edit(read(relative), projection, old, new).encode("utf-8")
	preparation_path = _path(root, ".release/preparation.toml", missing=True)
	if preparation_path.exists():
		for registration in _registrations(read(".release/preparation.toml")):
			relative = str(registration["path"])
			_edit_target(relative)
			edits[relative] = registration_edit(
				read(relative), str(registration["key"]), str(registration["kind"]), old, new
			).encode("utf-8")
	if len(originals) > _MAX_FILES or sum(map(len, originals.values())) > 16 * _LIMIT:
		raise PublicationError("preparation edit plan exceeds 64 files or 16 MiB")
	return {
		"schema": 1,
		"increment": increment,
		"head": head,
		"old": old,
		"new": new,
		"files": [
			{
				"path": relative,
				"before": base64.b64encode(content).decode("ascii"),
				"after": base64.b64encode(edits.get(relative, content)).decode("ascii"),
				"mode": _path(root, relative).stat().st_mode,
			}
			for relative, content in originals.items()
		],
	}


def _validated_files(root: Path, plan: dict[str, object]) -> list[dict[str, object]]:
	if plan.get("schema") != 1 or _git(root, "rev-parse", "HEAD") != plan.get("head"):
		raise PublicationError("preparation HEAD changed; reconcile the retained journal manually")
	files = records(plan.get("files"), "preparation files")
	if len(files) > _MAX_FILES:
		raise PublicationError("preparation journal exceeds 64 files")
	paths = [str(item.get("path")) for item in files]
	if len(paths) != len(set(paths)):
		raise PublicationError("duplicate journal paths")
	retained = {
		str(item["path"]): base64.b64decode(str(item["before"]), validate=True) for item in files
	}
	if _plan(root, str(plan.get("increment")), retained) != plan:
		raise PublicationError(
			"retained journal differs from the deterministic preparation plan; "
			"reconcile it manually"
		)
	return files


def _install(
	root: Path, files: list[dict[str, object]], parent: int | None, *, undo: bool
) -> list[str]:
	changed: list[str] = []
	originals: list[tuple[Path, bytes, os.stat_result, str]] = []
	for item in files:
		relative = str(item["path"])
		before = base64.b64decode(str(item["before"]), validate=True)
		after = base64.b64decode(str(item["after"]), validate=True)
		path = _path(root, relative)
		identity = path.lstat()
		current = _read(root, relative)
		if current not in {before, after}:
			raise PublicationError(f"concurrent edit in {relative}")
		target = before if undo else after
		if before != after:
			changed.append(relative)
		if current != target:
			backup = retain_original(path, root / "temp", parent, identity)
			originals.append((backup, current, identity, relative))
			_replace(path, target, cast(int, item["mode"]), (current, identity))
	for backup, current, identity, relative in originals:
		data, info = read_at(backup, parent, _LIMIT)
		if not os.path.samestat(info, identity) or data != current:
			raise PublicationError(f"concurrent edit in {relative}; recover from {backup}")
	return changed


def _apply(root: Path, plan: dict[str, object], parent: int | None, *, undo: bool) -> list[str]:
	files = _validated_files(root, plan)
	for item in files:
		relative = str(item["path"])
		before = base64.b64decode(str(item["before"]), validate=True)
		after = base64.b64decode(str(item["after"]), validate=True)
		if _read(root, relative) not in {before, after}:
			raise PublicationError(
				f"concurrent edit in {relative}; preserve it and reconcile the journal manually"
			)
	changed = _install(root, files, parent, undo=undo)
	for item in files:
		if _read(root, str(item["path"])) != base64.b64decode(
			str(item["before" if undo else "after"]), validate=True
		):
			raise PublicationError("preparation readback conflicts with the complete edit plan")
	return changed


def prepare_local(
	root: Path | None, increment: str | None, *, resume: bool = False, undo: bool = False
) -> dict[str, object]:
	"""Plan every edit before writing, retaining its journal until explicit undo."""
	actual = Path(_git(root or Path.cwd(), "rev-parse", "--show-toplevel")).resolve()
	state = _path(actual, "temp", missing=True)
	state.mkdir(exist_ok=True)
	with held_directory(state) as parent:
		try:
			return _prepare_locked(actual, parent, increment, resume, undo)
		except (OSError, ValueError, SyntaxError, KeyError) as error:
			raise PublicationError(f"preparation incomplete: {error}; {_RECOVERY}") from error


@contextmanager
def _lock(actual: Path, parent: int | None) -> Iterator[None]:
	lock = _path(actual, "temp/release-prepare.lock", missing=True)
	try:
		pid = str(os.getpid()).encode()
		fd = os.open(
			str(lock) if parent is None else lock.name,
			os.O_CREAT | os.O_EXCL | os.O_WRONLY,
			0o600,
			dir_fd=parent,
		)
		with os.fdopen(fd, "wb") as stream:
			stream.write(pid)
			lock_identity = os.fstat(fd)
	except FileExistsError as error:
		raise PublicationError(
			"another preparation is active or interrupted; "
			"confirm its process exited before removing temp/release-prepare.lock"
		) from error
	try:
		yield
	finally:
		remove_owned(lock, parent, pid, lock_identity)


def _check_state(state: Path, parent: int | None) -> None:
	if parent is not None and not os.path.samestat(state.lstat(), os.fstat(parent)):
		raise PublicationError(
			"preparation directory moved; locate the original temp directory "
			"and journal before recovery"
		)


def _verify_journal(
	journal: Path, parent: int | None, retained: bytes, identity: os.stat_result
) -> None:
	data, info = read_at(journal, parent, 48 * _LIMIT)
	if not os.path.samestat(info, identity) or data != retained:
		raise PublicationError("preparation journal replaced; recover the original journal")


def _prepare_locked(
	actual: Path, parent: int | None, increment: str | None, resume: bool, undo: bool
) -> dict[str, object]:
	state = actual / "temp"
	journal = state / "release-prepare.json"
	with _lock(actual, parent):
		_check_state(state, parent)
		if resume or undo:
			retained, identity = read_at(journal, parent, 48 * _LIMIT)
			plan = record(json.loads(retained), "preparation journal")
		else:
			if journal.exists():
				raise PublicationError("a preparation journal already exists; " + _RECOVERY)
			if increment is None:
				raise PublicationError("choose patch, minor or major")
			plan = _plan(actual, increment)
			retained = json.dumps(plan, ensure_ascii=False).encode("utf-8")
			write_at(journal, parent, retained, 0o600)
			data, identity = read_at(journal, parent, 48 * _LIMIT)
			if data != retained:
				raise PublicationError("preparation journal changed before applying the plan")
		_check_state(state, parent)
		paths = _apply(actual, plan, parent, undo=undo)
		_check_state(state, parent)
		_verify_journal(journal, parent, retained, identity)
		if undo:
			remove_owned(journal, parent, retained, identity)
	_check_state(state, parent)
	if not undo:
		_verify_journal(journal, parent, retained, identity)
	return {
		"old": plan["new" if undo else "old"],
		"new": plan["old" if undo else "new"],
		"paths": paths,
	}

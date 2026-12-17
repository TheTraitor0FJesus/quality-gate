"""Plan a non-destructive rollout merge after normalizing managed settings."""

from __future__ import annotations

import base64
import hashlib
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from .publishing.publication import PublicationError
from .publishing.publication_github import BoundedCommand
from .release_rollout import GitHub, RolloutError, UpdateFunction, _mapping_file, _tree_entries


class _Overlay:
	"""Read-only virtual blobs for validating a complete merge before GitHub writes."""

	def __init__(self, client: GitHub) -> None:
		self.client = client
		self.blobs: dict[str, str] = {}

	def add(self, content: str) -> str:
		data = content.encode("utf-8")
		sha = hashlib.sha1(
			b"blob " + str(len(data)).encode() + b"\0" + data, usedforsecurity=False
		).hexdigest()
		self.blobs[sha] = content
		return sha

	def get(self, path: str) -> object:
		sha = path.removeprefix("/git/blobs/")
		if sha in self.blobs:
			return {
				"encoding": "base64",
				"content": base64.b64encode(self.blobs[sha].encode()).decode(),
			}
		return self.client.get(path)

	def post(self, path: str, payload: Mapping[str, object]) -> dict[str, object]:
		raise RolloutError("merge validation must not mutate GitHub")

	def patch(self, path: str, payload: Mapping[str, object]) -> dict[str, object]:
		raise RolloutError("merge validation must not mutate GitHub")


def _merge_value(ancestor: object, base: object, head: object) -> object:
	if base == head or head == ancestor:
		return base
	if base == ancestor:
		return head
	raise RolloutError("conflicting user changes")


def _merge_text(path: str, ancestor: str, base: str, head: str) -> str:
	# Git merges data only; it never checks out or executes consumer code.
	parent = Path.cwd() / "temp"
	parent.mkdir(exist_ok=True)
	with tempfile.TemporaryDirectory(prefix="rollout-merge-", dir=parent) as directory:
		files = [Path(directory) / name for name in ("base", "ancestor", "head")]
		for file, content in zip(files, (base, ancestor, head), strict=True):
			file.write_bytes(content.encode("utf-8"))
		try:
			result = BoundedCommand(30)(
				["git", "merge-file", "-p", *map(str, files)], limit=16 * 1024 * 1024
			)
		except PublicationError as error:
			raise RolloutError(
				f"{path}: cannot safely merge user changes; rollout branch preserved"
			) from error
		return result.decode("utf-8")


def _merge_blob(virtual: _Overlay, path: str, old: str, base: str, head: str) -> str:
	try:
		return cast(str, _merge_value(old, base, head))
	except RolloutError:
		contents = [_mapping_file(virtual, {path: sha}, path) for sha in (old, base, head)]
		try:
			content = cast(str, _merge_value(*contents))
		except RolloutError:
			content = _merge_text(path, *contents)
		return virtual.add(content)


def _merge_entry(
	path: str,
	old: tuple[str, str, str] | None,
	base: tuple[str, str, str] | None,
	head: tuple[str, str, str] | None,
	virtual: _Overlay,
) -> tuple[str, str, str] | None:
	try:
		entry = cast(tuple[str, str, str] | None, _merge_value(old, base, head))
	except RolloutError as error:
		if old is None or base is None or head is None:
			raise RolloutError(
				f"{path}: conflicting deletion or addition; rollout branch preserved"
			) from error
		if any(
			item[1] != "blob" or item[0] not in ("100644", "100755") for item in (old, base, head)
		):
			raise RolloutError(
				f"{path}: conflicting deletion, addition or file type; rollout branch preserved"
			) from error
		try:
			mode = cast(str, _merge_value(old[0], base[0], head[0]))
		except RolloutError as conflict:
			raise RolloutError(
				f"{path}: conflicting file modes; rollout branch preserved"
			) from conflict
		entry = mode, "blob", _merge_blob(virtual, path, old[2], base[2], head[2])
	return entry


def _normalized_tree(
	virtual: _Overlay,
	tree: dict[str, tuple[str, str, str]],
	update: UpdateFunction,
) -> dict[str, tuple[str, str, str]]:
	blobs = {path: entry[2] for path, entry in tree.items() if entry[1] == "blob"}
	result = dict(tree)
	for path, content in update(virtual, blobs).items():
		mode, kind, _ = tree[path]
		if mode not in ("100644", "100755") or kind != "blob":
			raise RolloutError(f"managed file is not a regular file: {path}")
		result[path] = mode, kind, virtual.add(content)
	return result


def _historical_tree(
	virtual: _Overlay,
	tree: dict[str, tuple[str, str, str]],
	update: UpdateFunction,
) -> dict[str, tuple[str, str, str]]:
	try:
		return _normalized_tree(virtual, tree, update)
	except RolloutError:
		# History is immutable. Unsupported history remains a conservative raw merge input.
		return tree


def _merged_tree(
	client: GitHub,
	ancestor_sha: str,
	base_sha: str,
	head_sha: str,
	update: UpdateFunction,
	*,
	historical_update: UpdateFunction | None = None,
) -> list[dict[str, object]]:
	virtual = _Overlay(client)
	trees = [_tree_entries(client, sha) for sha in (ancestor_sha, base_sha, head_sha)]
	original_base = dict(trees[1])
	trees[0] = _historical_tree(virtual, trees[0], historical_update or update)
	for index in (1, 2):
		trees[index] = _normalized_tree(virtual, trees[index], update)
	merged: dict[str, tuple[str, str, str]] = {}
	for path in sorted(set().union(*trees)):
		old, base, head = (tree.get(path) for tree in trees)
		entry = _merge_entry(path, old, base, head, virtual)
		if entry is not None:
			merged[path] = entry
	blobs = {path: entry[2] for path, entry in merged.items() if entry[1] == "blob"}
	if update(virtual, blobs):
		raise RolloutError("merged rollout does not preserve the target migration")
	entries: list[dict[str, object]] = []
	for path in sorted(set(original_base) | set(merged)):
		entry = merged.get(path)
		if entry == original_base.get(path):
			continue
		mode, kind, sha = entry or original_base[path]
		item: dict[str, object] = {"path": path, "mode": mode, "type": kind}
		if entry and sha in virtual.blobs:
			item["content"] = virtual.blobs[sha]
		else:
			item["sha"] = sha if entry else None
		entries.append(item)
	return entries

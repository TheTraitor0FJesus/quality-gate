"""One bounded Python ownership contract for staged and working-tree analysis."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import PurePosixPath

from .contract_models import Manifest, PythonComponent
from .contract_supplemental import (
	MAX_SUPPLEMENTAL_TARGET_BYTES,
	MAX_SUPPLEMENTAL_TARGET_MATCHES,
	MAX_SUPPLEMENTAL_TOTAL_BYTES,
	MAX_SUPPLEMENTAL_TOTAL_MATCHES,
	ValidationError,
)


def matches(path: str, pattern: str) -> bool:
	"""Match a repository-relative glob from the root, including zero ** segments."""
	parts, selectors = path.split("/"), pattern.split("/")
	states = {(0, 0)}
	seen = set()
	while states:
		i, j = states.pop()
		if (i, j) in seen:
			continue
		seen.add((i, j))
		if j == len(selectors):
			if i == len(parts):
				return True
		elif selectors[j] == "**":
			states.add((i, j + 1))
			if i < len(parts):
				states.add((i + 1, j))
		elif i < len(parts) and PurePosixPath(parts[i]).match(selectors[j]):
			states.add((i + 1, j + 1))
	return False


def owns(component: PythonComponent, path: str) -> bool:
	return any(
		path == root or path.startswith(root + "/")
		for root in (component.path, *component.test_paths, *component.source_roots)
	) or any(
		matches(path, pattern) or path.startswith(pattern + "/")
		for pattern in component.analysis_paths
	)


def import_roots(component: PythonComponent) -> tuple[str, ...]:
	"""Use the same import layout for full and managed component analysis."""
	roots = list(component.source_roots)
	for path in (*component.test_paths, *component.analysis_paths):
		prefix = []
		for part in path.split("/"):
			if any(character in part for character in "*?["):
				break
			prefix.append(part)
		root = PurePosixPath(*prefix)
		if root.suffix in {".py", ".pyi"}:
			root = root.parent
		if root.as_posix() != "." and root.as_posix() != component.path:
			roots.append(root.as_posix())
	return tuple(dict.fromkeys(roots))


@dataclass(frozen=True, slots=True)
class ScopeIssue:
	path: str
	kind: str


@dataclass(frozen=True, slots=True)
class PythonScope:
	owners: tuple[tuple[str, int], ...]
	excluded: tuple[tuple[str, str], ...]
	issues: tuple[ScopeIssue, ...]

	def targets(self, component_index: int) -> tuple[str, ...]:
		return tuple(path for path, owner in self.owners if owner == component_index)


def resolve_scope(
	manifest: Manifest, paths: Iterable[str], *, validate_patterns: bool = True
) -> PythonScope:
	"""Resolve an existing bounded inventory; never discover or read another candidate."""
	files = sorted({path for path in paths if PurePosixPath(path).suffix in {".py", ".pyi"}})
	if not manifest.python:
		return PythonScope((), (), ())
	if validate_patterns:
		_validate_declarations(manifest, files)
	owners = []
	excluded = []
	issues = []
	for path in files:
		exceptions = [
			item
			for item in manifest.python_scope_exclusions
			if any(
				matches(path, pattern) or path.startswith(pattern + "/") for pattern in item.paths
			)
		]
		if len(exceptions) > 1:
			issues.append(ScopeIssue(path, "ambiguous_exclusion"))
		elif exceptions:
			excluded.append((path, exceptions[0].name))
		else:
			candidates = [
				index for index, component in enumerate(manifest.python) if owns(component, path)
			]
			if len(candidates) == 1:
				owners.append((path, candidates[0]))
			else:
				issues.append(
					ScopeIssue(path, "missing_owner" if not candidates else "ambiguous_owner")
				)
	return PythonScope(tuple(owners), tuple(excluded), tuple(issues))


def _validate_declarations(manifest: Manifest, files: list[str]) -> None:
	declarations = [
		(f"python[{index}].analysis_paths", component.analysis_paths)
		for index, component in enumerate(manifest.python)
	] + [
		(f"python_scope_exclusions[{index}].paths", item.paths)
		for index, item in enumerate(manifest.python_scope_exclusions)
	]
	total_count = total_bytes = 0
	for field, patterns in declarations:
		for pattern in patterns:
			selected = [
				path for path in files if matches(path, pattern) or path.startswith(pattern + "/")
			]
			count, size = len(selected), sum(len(path.encode("utf-8")) for path in selected)
			if not count:
				raise ValidationError(field, "must select at least one Python file")
			total_count += count
			total_bytes += size
			if (
				count > MAX_SUPPLEMENTAL_TARGET_MATCHES
				or size > MAX_SUPPLEMENTAL_TARGET_BYTES
				or total_count > MAX_SUPPLEMENTAL_TOTAL_MATCHES
				or total_bytes > MAX_SUPPLEMENTAL_TOTAL_BYTES
			):
				raise ValidationError(
					field, "Python selection exceeds the supplemental target budget"
				)

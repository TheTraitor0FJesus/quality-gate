"""Capture the managed owner selection with the existing bounded typing inventory."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core.contracts import Manifest, PythonComponent, ValidationError
from ..core.edit_protocol import EditError
from ..core.python_scope import owns, resolve_scope
from ..environments.edit_inputs import SourceFile
from ..environments.edit_type_inputs import _safe_directory, inventory


def managed_inventory(
	root: Path, manifest: Manifest, component: PythonComponent, deadline: float
) -> tuple[list[SourceFile], list[dict[str, Any]]]:
	_safe_directory(root, component.path, missing_reason="configuration")
	for path in component.source_roots:
		_safe_directory(root, path, missing_reason="dependencies")
	for path in component.test_paths:
		_safe_directory(root, path, missing_reason="configuration")
	roots = [component.path, *component.test_paths, *component.source_roots]
	patterns = [pattern for item in manifest.python for pattern in item.analysis_paths]
	patterns.extend(pattern for item in manifest.python_scope_exclusions for pattern in item.paths)
	for pattern in patterns:
		prefix = []
		for part in pattern.split("/"):
			if any(char in part for char in "*?["):
				break
			prefix.append(part)
		roots.append("/".join(prefix))

	def descend(path: str) -> bool:
		return any(
			not base or path == base or path.startswith(base + "/") or base.startswith(path + "/")
			for base in roots
		)

	sources, directories = inventory(
		root, ".", managed=True, deadline=deadline, candidate=True, descend=descend
	)
	# The root directory can contain unrelated files; ownership is still resolved
	# for every selected file against all components and exclusions.
	try:
		scope = resolve_scope(
			manifest,
			(source.path for source in sources),
		)
	except ValidationError as error:
		raise EditError("configuration") from error
	if any(
		owns(component, item.path) or item.kind == "ambiguous_exclusion" for item in scope.issues
	):
		raise EditError("configuration")
	selected = set(scope.targets(manifest.python.index(component)))
	return [source for source in sources if source.path in selected], directories

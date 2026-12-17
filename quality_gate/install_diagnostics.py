"""Run with the selected engine so historical runtime identities remain authoritative."""

from __future__ import annotations

import sys
from pathlib import Path

if __package__ in {None, ""}:
	__package__ = "quality_gate"

from .core.contracts import Manifest, PythonComponent, ValidationError, load_manifest
from .environments.runtime import (
	RuntimeIdentity,
	RuntimeManager,
	RuntimeUnavailable,
	runtime_identity,
)
from .process.snapshot import candidate_snapshot


def _inputs(required: RuntimeIdentity, actual: RuntimeIdentity) -> str:
	fields = []
	if required.python_version != actual.python_version:
		fields.append("python_version")
	if required.dependency_inputs != actual.dependency_inputs:
		fields.extend(
			str(entry.get("path", "project sources"))
			for entry in (*required.dependency_inputs, *actual.dependency_inputs)
			if entry not in required.dependency_inputs or entry not in actual.dependency_inputs
		)
	return ", ".join(dict.fromkeys(fields)) or "component declaration or interpreter"


def _identity(
	root: Path, manifest: Manifest, item: PythonComponent, repository: Path
) -> RuntimeIdentity | str:
	try:
		return runtime_identity(root, manifest, item, repository=str(repository))
	except RuntimeUnavailable as error:
		return str(error)


def mismatch(repository: Path) -> str:
	with candidate_snapshot(repository, timeout_seconds=30) as snapshot:
		staged = load_manifest(snapshot.root)
		try:
			working = load_manifest(repository)
		except ValidationError:
			return "working-tree quality-gate.toml missing or invalid"
		if staged.policy_release != working.policy_release:
			return f"quality.policy_release ({staged.policy_release} vs {working.policy_release})"
		return _components(snapshot.root, repository, staged, working)


def _components(candidate: Path, repository: Path, staged: Manifest, working: Manifest) -> str:
	manager = RuntimeManager()
	components = {item.name: item for item in working.python}
	differences = []
	for item in staged.python:
		other = components.get(item.name)
		if other is None:
			differences.append(f"{item.name}: component declaration")
			continue
		required = _identity(candidate, staged, item, repository)
		if not isinstance(required, str) and manager.inspect(repository, required).current:
			continue
		actual = _identity(repository, working, other, repository)
		if isinstance(required, str):
			if required != actual:
				differences.append(f"{item.name}: staged {required}")
			elif item != other:
				differences.append(f"{item.name}: component or Python declaration")
			continue
		if isinstance(actual, str):
			differences.append(f"{item.name}: working-tree {actual}")
			continue
		if manager.path_for(repository, required) == manager.path_for(repository, actual):
			continue
		details = _inputs(required, actual)
		differences.append(f"{item.name}: {details}")
	return "; ".join(differences)


if __name__ == "__main__":
	sys.stdout.write(mismatch(Path(sys.argv[1])))

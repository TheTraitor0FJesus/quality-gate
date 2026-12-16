"""Run with the selected engine so historical runtime identities remain authoritative."""

from __future__ import annotations

import sys
from pathlib import Path

if __package__ in {None, ""}:
	__package__ = "quality_gate"

from .contracts import load_manifest
from .runtime import RuntimeIdentity, RuntimeManager, RuntimeUnavailable, runtime_identity
from .snapshot import candidate_snapshot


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


def mismatch(repository: Path) -> str:
	with candidate_snapshot(repository, timeout_seconds=30) as snapshot:
		staged = load_manifest(snapshot.root)
		working = load_manifest(repository)
		if staged.policy_release != working.policy_release:
			return f"quality.policy_release ({staged.policy_release} vs {working.policy_release})"
		manager = RuntimeManager()
		components = {item.name: item for item in working.python}
		differences = []
		for item in staged.python:
			other = components.get(item.name)
			if other is None:
				differences.append(f"{item.name}: component declaration")
				continue
			try:
				required = runtime_identity(snapshot.root, staged, item, repository=str(repository))
				if manager.inspect(repository, required).current:
					continue
			except RuntimeUnavailable:
				if item != other:
					differences.append(f"{item.name}: component or Python declaration")
				continue
			try:
				actual = runtime_identity(repository, working, other, repository=str(repository))
			except RuntimeUnavailable as error:
				differences.append(f"{item.name}: working-tree {error}")
				continue
			if manager.path_for(repository, required) == manager.path_for(repository, actual):
				continue
			details = _inputs(required, actual)
			differences.append(f"{item.name}: {details}")
		return "; ".join(differences)


if __name__ == "__main__":
	sys.stdout.write(mismatch(Path(sys.argv[1])))

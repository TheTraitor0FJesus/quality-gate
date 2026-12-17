"""Runner integration for environment-example checks."""

from __future__ import annotations

from pathlib import Path

from ..checks.environment_examples import environment_example_result
from ..core.contract_models import CheckResult, Manifest
from ..process.operation import observe_check


def environment_example_results(root: Path, manifest: Manifest) -> list[CheckResult]:
	results = []
	for index, component in enumerate(manifest.python, start=1):
		check_id = f"python.component_{index}.environment_examples"

		def run_check(component_index: int = index - 1) -> CheckResult:
			return environment_example_result(root, manifest, component_index)

		results.append(
			observe_check(
				check_id,
				component.path,
				run_check,
			)
		)
	return results

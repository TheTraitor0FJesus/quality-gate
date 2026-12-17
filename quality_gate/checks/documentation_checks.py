"""Entry points for manifest-controlled documentation checks."""

from __future__ import annotations

from pathlib import Path

from ..core.contract_models import Manifest
from ..core.contracts import CheckResult
from ..process.operation import observe_check
from .documentation_examples import documentation_examples_result
from .documentation_publication import documentation_publication_result
from .documentation_reference import documentation_reference_result


def documentation_contract_results(
	root: Path,
	repository_root: Path,
	manifest: Manifest,
) -> tuple[CheckResult, ...]:
	contract = manifest.documentation
	return (
		observe_check(
			"repository.documentation.reference",
			"authoritative public interfaces and manual Reference entries",
			lambda: documentation_reference_result(root, contract),
			process_required=bool(contract and contract.surfaces),
		),
		observe_check(
			"repository.documentation.examples",
			"statically verified documentation code blocks",
			lambda: documentation_examples_result(
				root, contract, manifest.repository.command_timeout_seconds
			),
			process_required=bool(contract and contract.examples),
		),
		observe_check(
			"repository.documentation.publication",
			"published documentation URL and anchor compatibility",
			lambda: documentation_publication_result(
				root,
				repository_root,
				contract,
				manifest.repository.command_timeout_seconds,
			),
			process_required=bool(contract and contract.publication),
		),
	)

"""Bind documentation commands to the selected, prepared component runtimes."""

from __future__ import annotations

from dataclasses import replace

from ..core.contract_models import Manifest
from ..environments.launcher import PreparedEnvironment


def bind_documentation_runtimes(manifest: Manifest, prepared: PreparedEnvironment) -> Manifest:
	contract = manifest.documentation
	if contract is None:
		return manifest
	executables = {
		f"{{python:{component.name}}}": str(runtime.python)
		for component, runtime in zip(manifest.python, prepared.runtimes, strict=True)
		if runtime.current and runtime.python is not None
	}

	def command(arguments: tuple[str, ...]) -> tuple[str, ...]:
		return (executables.get(arguments[0], arguments[0]), *arguments[1:])

	examples = contract.examples
	if examples is not None:
		examples = replace(
			examples,
			languages=tuple(
				replace(item, command=command(item.command)) for item in examples.languages
			),
		)
	publication = contract.publication
	if publication is not None:
		publication = replace(publication, command=command(publication.command))
	return replace(
		manifest,
		documentation=replace(
			contract,
			surfaces=tuple(
				replace(item, discovery=command(item.discovery)) for item in contract.surfaces
			),
			examples=examples,
			publication=publication,
			link_renderers=tuple(
				replace(item, command=command(item.command)) for item in contract.link_renderers
			),
		),
	)

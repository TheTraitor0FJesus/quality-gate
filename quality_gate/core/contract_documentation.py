"""Manifest parsing for project-specific documentation checks."""

from __future__ import annotations

import re

from .contract_inputs import (
	_ensure_unique,
	_list,
	_positive_int,
	_relative_path,
	_string,
	_table,
	_test_target_list,
)
from .contract_models import (
	DocumentationAnchorRenderer,
	DocumentationContract,
	DocumentationExamples,
	DocumentationLanguage,
	DocumentationPublication,
	DocumentationSurface,
)
from .contract_supplemental import ValidationError

MAX_DOCUMENTATION_ARGUMENT_BYTES = 512
ASCII_CONTROL_END = 32
MAX_DOCUMENTATION_RENDERERS = 16
MAX_DOCUMENTATION_SURFACES = 16
MAX_DOCUMENTATION_LANGUAGES = 16
MAX_DOCUMENTATION_COMMAND_ARGS = 32
_NON_CODE_FENCES = frozenset(
	{
		"shell",
		"sh",
		"bash",
		"zsh",
		"powershell",
		"ps1",
		"text",
		"plaintext",
		"output",
		"console",
		"pseudocode",
	}
)


def _command(value: object, path: str, *, needs_file: bool = False) -> tuple[str, ...]:
	arguments = tuple(
		_string(item, f"{path}[{index}]") for index, item in enumerate(_list(value, path))
	)
	if not arguments or len(arguments) > MAX_DOCUMENTATION_COMMAND_ARGS:
		raise ValidationError(path, f"must contain 1 to {MAX_DOCUMENTATION_COMMAND_ARGS} arguments")
	if any(
		len(item.encode("utf-8")) > MAX_DOCUMENTATION_ARGUMENT_BYTES
		or any(ord(char) < ASCII_CONTROL_END for char in item)
		for item in arguments
	):
		raise ValidationError(path, "arguments must be bounded and contain no control characters")
	if needs_file and sum(item.count("{file}") for item in arguments) != 1:
		raise ValidationError(path, "must contain exactly one {file} placeholder")
	return arguments


def _patterns(value: object, path: str) -> tuple[str, ...]:
	if not isinstance(value, list):
		raise ValidationError(path, "expected list")
	if not value:
		return ()
	return _test_target_list(value, path)


def _parse_surface(value: object, index: int) -> DocumentationSurface:
	path = f"documentation.surfaces[{index}]"
	table = _table(value, path)
	allowed = {"name", "discovery", "learn", "guides", "quick_starts", "reference"}
	unknown = sorted(set(table) - allowed)
	if unknown:
		raise ValidationError(path, f"unknown field {unknown[0]!r}")
	name = _string(table.get("name"), f"{path}.name")
	return DocumentationSurface(
		name=name,
		discovery=_command(table.get("discovery"), f"{path}.discovery"),
		learn=_test_target_list(table.get("learn"), f"{path}.learn"),
		guides=_patterns(table.get("guides", []), f"{path}.guides"),
		quick_starts=_patterns(table.get("quick_starts", []), f"{path}.quick_starts"),
		reference=_test_target_list(table.get("reference"), f"{path}.reference"),
	)


def _parse_examples(value: object) -> DocumentationExamples:
	path = "documentation.examples"
	table = _table(value, path)
	allowed = {"paths", "excluded_fences", "languages"}
	unknown = sorted(set(table) - allowed)
	if unknown:
		raise ValidationError(path, f"unknown field {unknown[0]!r}")
	paths = _patterns(table.get("paths", []), f"{path}.paths")
	excluded = tuple(
		_string(item, f"{path}.excluded_fences[{index}]").casefold()
		for index, item in enumerate(
			_list(table.get("excluded_fences", []), f"{path}.excluded_fences")
		)
	)
	_ensure_unique(excluded, f"{path}.excluded_fences", "must contain unique fence names")
	if set(excluded) - _NON_CODE_FENCES:
		raise ValidationError(
			f"{path}.excluded_fences", "contains an unsupported non-code classification"
		)
	languages = []
	for index, raw in enumerate(_list(table.get("languages", []), f"{path}.languages")):
		language_path = f"{path}.languages[{index}]"
		language = _table(raw, language_path)
		unknown_language_fields = sorted(
			set(language) - {"name", "fences", "command", "timeout_seconds"}
		)
		if unknown_language_fields:
			raise ValidationError(language_path, f"unknown field {unknown_language_fields[0]!r}")
		fences = tuple(
			_string(item, f"{language_path}.fences[{fence_index}]").casefold()
			for fence_index, item in enumerate(
				_list(language.get("fences"), f"{language_path}.fences")
			)
		)
		if not fences:
			raise ValidationError(f"{language_path}.fences", "must contain at least one fence name")
		_ensure_unique(fences, f"{language_path}.fences", "must contain unique fence names")
		if set(fences) & set(excluded):
			raise ValidationError(f"{language_path}.fences", "cannot also be an excluded fence")
		languages.append(
			DocumentationLanguage(
				name=_string(language.get("name"), f"{language_path}.name").casefold(),
				fences=fences,
				command=_command(
					language.get("command"), f"{language_path}.command", needs_file=True
				),
				timeout_seconds=_positive_int(
					language.get("timeout_seconds", 120), f"{language_path}.timeout_seconds"
				),
			)
		)
		if re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", languages[-1].name) is None:
			raise ValidationError(f"{language_path}.name", "must be a safe file extension")
	if len(languages) > MAX_DOCUMENTATION_LANGUAGES:
		raise ValidationError(path, f"must contain at most {MAX_DOCUMENTATION_LANGUAGES} languages")
	_ensure_unique((item.name for item in languages), path, "duplicate language name")
	all_fences = [fence for language in languages for fence in language.fences]
	_ensure_unique(all_fences, path, "a fence name may select only one static checker")
	return DocumentationExamples(paths, excluded, tuple(languages))


def _parse_publication(value: object) -> DocumentationPublication:
	path = "documentation.publication"
	table = _table(value, path)
	allowed = {"inventory", "command", "tag_prefix"}
	unknown = sorted(set(table) - allowed)
	if unknown:
		raise ValidationError(path, f"unknown field {unknown[0]!r}")
	inventory = _relative_path(table.get("inventory"), f"{path}.inventory")
	if any(char in inventory for char in "*?[]{}"):
		raise ValidationError(f"{path}.inventory", "must be one repository-relative file")
	tag_prefix = _string(table.get("tag_prefix", "v"), f"{path}.tag_prefix")
	if tag_prefix != "v":
		raise ValidationError(f"{path}.tag_prefix", "must be v; release tag selection is fixed")
	return DocumentationPublication(
		inventory,
		_command(table.get("command"), f"{path}.command"),
		tag_prefix,
	)


def _parse_link_renderers(value: object) -> tuple[DocumentationAnchorRenderer, ...]:
	path = "documentation.links.renderers"
	renderers = []
	for index, raw in enumerate(_list(value, path)):
		renderer_path = f"{path}[{index}]"
		table = _table(raw, renderer_path)
		allowed = {"name", "paths", "command"}
		unknown = sorted(set(table) - allowed)
		if unknown:
			raise ValidationError(renderer_path, f"unknown field {unknown[0]!r}")
		renderers.append(
			DocumentationAnchorRenderer(
				_string(table.get("name"), f"{renderer_path}.name"),
				_test_target_list(table.get("paths"), f"{renderer_path}.paths"),
				_command(table.get("command"), f"{renderer_path}.command"),
			)
		)
	if len(renderers) > MAX_DOCUMENTATION_RENDERERS:
		raise ValidationError(path, "must contain at most 16 renderer integrations")
	_ensure_unique((item.name.casefold() for item in renderers), path, "duplicate renderer name")
	return tuple(renderers)


def parse_documentation_contract(value: object) -> DocumentationContract:
	table = _table(value, "documentation")
	allowed = {"surfaces", "examples", "publication", "links"}
	unknown = sorted(set(table) - allowed)
	if unknown:
		raise ValidationError("documentation", f"unknown field {unknown[0]!r}")
	surfaces = tuple(
		_parse_surface(raw, index)
		for index, raw in enumerate(_list(table.get("surfaces", []), "documentation.surfaces"))
	)
	if len(surfaces) > MAX_DOCUMENTATION_SURFACES:
		raise ValidationError(
			"documentation.surfaces",
			f"must contain at most {MAX_DOCUMENTATION_SURFACES} declarations",
		)
	_ensure_unique(
		(surface.name.casefold() for surface in surfaces),
		"documentation.surfaces",
		"duplicate surface name",
	)
	examples = _parse_examples(table["examples"]) if "examples" in table else None
	publication = _parse_publication(table["publication"]) if "publication" in table else None
	link_renderers: tuple[DocumentationAnchorRenderer, ...] = ()
	if "links" in table:
		links = _table(table["links"], "documentation.links")
		unknown_links_fields = sorted(set(links) - {"renderers"})
		if unknown_links_fields:
			raise ValidationError(
				"documentation.links", f"unknown field {unknown_links_fields[0]!r}"
			)
		link_renderers = _parse_link_renderers(links.get("renderers", []))
	return DocumentationContract(surfaces, examples, publication, link_renderers)

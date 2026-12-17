"""Strict YAML 1.2 documents shared by workflow migration and integrity."""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping
from io import StringIO
from typing import Any, cast

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError
from ruamel.yaml.events import AliasEvent, DocumentStartEvent, ScalarEvent


def _yaml() -> YAML:
	parser = YAML(typ="rt", pure=True)
	parser.allow_duplicate_keys = False
	parser.preserve_quotes = True
	parser.width = 4096
	return parser


def workflow_document(source: str) -> MutableMapping[str, Any]:
	"""Load one mapping without aliases, explicit tags, merges or YAML 1.1 rules."""
	source = source.replace("\r\n", "\n")
	try:
		for event in _yaml().parse(source):
			if isinstance(event, DocumentStartEvent) and event.version not in (None, (1, 2)):
				raise ValueError("workflow must use YAML 1.2")
			if isinstance(event, ScalarEvent) and event.value == "<<":
				raise ValueError("workflow merge keys are unsupported")
			if isinstance(event, AliasEvent) or getattr(event, "anchor", None):
				raise ValueError("workflow anchors and aliases are unsupported")
			if getattr(event, "tag", None) is not None:
				raise ValueError("workflow explicit tags are unsupported")
		data = _yaml().load(source)
	except (YAMLError, RecursionError) as error:
		raise ValueError("workflow YAML is invalid or has duplicate keys") from error
	if not isinstance(data, MutableMapping):
		raise ValueError("workflow must be a mapping")
	_validate_tree(data)
	return cast(MutableMapping[str, Any], data)


def _validate_tree(value: object) -> None:
	if isinstance(value, MutableMapping):
		for key, child in value.items():
			if not isinstance(key, str) or key == "<<":
				raise ValueError("workflow mapping keys must be strings without merges")
			_validate_tree(child)
	elif isinstance(value, list):
		for child in value:
			_validate_tree(child)


def dump_workflow(document: MutableMapping[str, Any], source: str) -> str:
	"""Preserve comments and quotes, then require exact semantic round-trip."""
	buffer = StringIO()
	_yaml().dump(document, buffer)
	result = buffer.getvalue()
	if "\r\n" in source:
		result = result.replace("\n", "\r\n")
	if workflow_document(result) != document:
		raise ValueError("workflow serialization changed document semantics")
	return result


def permission_mapping(value: object) -> dict[str, str]:
	"""Require explicit scalar permission scopes with unambiguous grants."""
	if not isinstance(value, MutableMapping) or any(
		not isinstance(scope, str) or grant not in ("read", "write", "none")
		for scope, grant in value.items()
	):
		raise ValueError("workflow permissions require a scope mapping")
	return dict(value)


def validate_reference_keys(fields: Mapping[str, object]) -> None:
	"""Prevent mixed-case keys from hiding calls during discovery or integrity checks."""
	for key in fields:
		if key.casefold() in {"uses", "steps"} and key != key.casefold():
			raise ValueError(f"workflow {key.casefold()} keys must be lowercase")

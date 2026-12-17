"""Parse bounded environment-example declarations from Python components."""

from __future__ import annotations

import re

from .contract_inputs import (
	_ensure_unique,
	_keys,
	_list,
	_relative_path,
	_string,
	_table,
	_test_target,
	_test_target_list,
)
from .contract_models import _CHECK_ID, EnvironmentExample
from .contract_supplemental import (
	MAX_SUPPLEMENTAL_TESTS,
	ValidationError,
)

_MAX_WAIVER_LINE_DIGITS = 9
_WAIVER_KEYED_PARTS = 5
_WAIVER_UNKEYED_PARTS = 4


def _source_patterns(value: object, path: str) -> tuple[str, ...]:
	patterns = _test_target_list(value, path)
	if any(not pattern.casefold().endswith(".py") for pattern in patterns):
		raise ValidationError(path, "must select only .py source files")
	_ensure_unique((pattern.casefold() for pattern in patterns), path, "must contain unique globs")
	return patterns


def _example_path(value: object, path: str) -> str:
	relative = _test_target(value, path)
	if any(character in relative for character in "*?[]{}"):
		raise ValidationError(path, "must be one exact repository-relative path")
	return relative


def _validate_waiver_line(parts: list[str], path: str) -> None:
	line = parts[2]
	if (
		len(line) > _MAX_WAIVER_LINE_DIGITS
		or not line.isdecimal()
		or str(int(line)) != line
		or int(line) < 1
	):
		raise ValidationError(f"{path}.target", "must use a positive exact line number")


def _validate_missing_key_waiver(parts: list[str], path: str) -> None:
	relative = _relative_path(parts[1], f"{path}.target")
	if "\\" in parts[1] or not relative.casefold().endswith(".py"):
		raise ValidationError(f"{path}.target", "missing-key waiver must target a Python source")
	if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", parts[4]):
		raise ValidationError(f"{path}.target", "missing-key waiver must name one environment key")


def _validate_assignment_waiver(kind: str, parts: list[str], path: str) -> None:
	if kind == "duplicate_assignment" and len(parts) != _WAIVER_KEYED_PARTS:
		raise ValidationError(f"{path}.target", "duplicate-assignment waiver must name one key")
	if kind == "malformed_assignment" and len(parts) != _WAIVER_UNKEYED_PARTS:
		raise ValidationError(f"{path}.target", "malformed-assignment waiver has an invalid shape")
	relative = _relative_path(parts[1], f"{path}.target")
	if "\\" in parts[1] or any(character in relative for character in "*?[]{}"):
		raise ValidationError(f"{path}.target", "must target one exact environment-example path")
	if kind == "duplicate_assignment" and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", parts[4]):
		raise ValidationError(f"{path}.target", "duplicate-assignment waiver must name one key")


def validate_environment_example_waiver(check_id: str, target: str, path: str) -> None:
	if not re.fullmatch(r"python\.component_[1-9][0-9]*\.environment_examples", check_id):
		return
	parts = target.split("::")
	if len(parts) not in {_WAIVER_UNKEYED_PARTS, _WAIVER_KEYED_PARTS} or not _CHECK_ID.fullmatch(
		parts[0]
	):
		raise ValidationError(
			f"{path}.target",
			"must identify one environment example finding with an exact source and line",
		)
	_validate_waiver_line(parts, path)
	kind = parts[3]
	if kind == "missing_key" and len(parts) == _WAIVER_KEYED_PARTS:
		_validate_missing_key_waiver(parts, path)
	elif kind in {"duplicate_assignment", "malformed_assignment"}:
		_validate_assignment_waiver(kind, parts, path)
	else:
		raise ValidationError(f"{path}.target", "finding kind is not waivable")


def parse_environment_examples(value: object, path: str) -> tuple[EnvironmentExample, ...]:
	declarations: list[EnvironmentExample] = []
	for index, raw in enumerate(_list(value, path)):
		item_path = f"{path}[{index}]"
		table = _table(raw, item_path)
		_keys(table, {"name", "example", "sources"}, item_path)
		name = _string(table.get("name"), f"{item_path}.name")
		if not _CHECK_ID.fullmatch(name):
			raise ValidationError(f"{item_path}.name", "must be a stable lowercase identifier")
		declarations.append(
			EnvironmentExample(
				name,
				_example_path(table.get("example"), f"{item_path}.example"),
				_source_patterns(table.get("sources"), f"{item_path}.sources"),
			)
		)
	if len(declarations) > MAX_SUPPLEMENTAL_TESTS:
		raise ValidationError(path, f"must contain at most {MAX_SUPPLEMENTAL_TESTS} declarations")
	_ensure_unique((item.name.casefold() for item in declarations), path, "duplicate name")
	return tuple(declarations)

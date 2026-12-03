"""Bound and parse repository inputs for environment-example checks."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from .contract_models import EnvironmentExample, Manifest
from .contract_supplemental import (
	MAX_SUPPLEMENTAL_TARGET_BYTES,
	MAX_SUPPLEMENTAL_TARGET_MATCHES,
	MAX_SUPPLEMENTAL_TOTAL_BYTES,
	MAX_SUPPLEMENTAL_TOTAL_MATCHES,
	ValidationError,
)

_ASSIGNMENT_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True, slots=True)
class ExampleIssue:
	line: int
	kind: str
	key: str | None = None


def _inside(path: Path, root: Path) -> bool:
	return path == root or root in path.parents


def _production_owner(path: str, manifest: Manifest) -> tuple[int, ...]:
	owners = []
	for index, component in enumerate(manifest.python):
		roots = (component.path, *component.source_roots)
		if any(root == "." or path == root or path.startswith(root + "/") for root in roots):
			owners.append(index)
	return tuple(owners)


@dataclass(slots=True)
class _SelectionTotals:
	matches: int = 0
	path_bytes: int = 0
	seen_sources: dict[str, str] = field(default_factory=dict)

	def add(self, pattern_field: str, matches: int, path_bytes: int) -> None:
		self.matches += matches
		self.path_bytes += path_bytes
		if self.matches > MAX_SUPPLEMENTAL_TOTAL_MATCHES:
			raise ValidationError(
				pattern_field,
				f"all source globs must select at most {MAX_SUPPLEMENTAL_TOTAL_MATCHES} paths",
			)
		if self.path_bytes > MAX_SUPPLEMENTAL_TOTAL_BYTES:
			raise ValidationError(
				pattern_field,
				f"all selected paths must use at most {MAX_SUPPLEMENTAL_TOTAL_BYTES} bytes",
			)


def _resolved_root(root: Path) -> Path:
	try:
		return root.resolve(strict=True)
	except OSError as error:
		raise ValidationError("manifest", "repository root cannot be resolved") from error


def _example_path(root: Path, declaration: EnvironmentExample, field_name: str) -> Path:
	try:
		example_path = (root / declaration.example).resolve(strict=False)
	except (OSError, RuntimeError) as error:
		raise ValidationError(
			f"{field_name}.example", "must resolve inside the repository"
		) from error
	if not _inside(example_path, root):
		raise ValidationError(f"{field_name}.example", "must resolve inside the repository")
	return example_path


def _glob_matches(root: Path, pattern: str, pattern_field: str) -> list[Path]:
	try:
		matches: list[Path] = []
		for match in (root / ".").glob(pattern):
			if len(matches) >= MAX_SUPPLEMENTAL_TARGET_MATCHES:
				raise ValidationError(
					pattern_field,
					f"must select at most {MAX_SUPPLEMENTAL_TARGET_MATCHES} repository paths",
				)
			matches.append(match)
		matches.sort()
		return matches
	except ValidationError:
		raise
	except (OSError, RuntimeError, ValueError) as error:
		raise ValidationError(pattern_field, "must be a valid repository-relative glob") from error


def _resolved_source(match: Path, root: Path, pattern_field: str) -> str:
	try:
		resolved_match = match.resolve(strict=True)
	except (OSError, RuntimeError) as error:
		raise ValidationError(pattern_field, "must match only readable repository paths") from error
	if not _inside(resolved_match, root):
		raise ValidationError(pattern_field, "must match only paths inside the repository")
	if not match.is_file() or resolved_match.suffix.casefold() != ".py":
		raise ValidationError(pattern_field, "must match only Python source files")
	return resolved_match.relative_to(root).as_posix()


def _register_source(
	match: Path,
	root: Path,
	component_index: int,
	declaration_name: str,
	manifest: Manifest,
	pattern_field: str,
	selected: dict[str, str],
	totals: _SelectionTotals,
) -> str | None:
	resolved_relative = _resolved_source(match, root, pattern_field)
	owners = _production_owner(resolved_relative, manifest)
	if len(owners) != 1 or owners[0] != component_index:
		raise ValidationError(
			pattern_field, "sources must belong to exactly one production component"
		)
	canonical = resolved_relative.casefold()
	if canonical in selected:
		return None
	previous = totals.seen_sources.get(canonical)
	if previous is not None and previous != declaration_name:
		raise ValidationError(
			pattern_field, "a Python source cannot map to multiple environment examples"
		)
	totals.seen_sources[canonical] = declaration_name
	selected[canonical] = resolved_relative
	return resolved_relative


def _select_pattern(
	root: Path,
	pattern: str,
	component_index: int,
	declaration: EnvironmentExample,
	manifest: Manifest,
	pattern_field: str,
	selected: dict[str, str],
	totals: _SelectionTotals,
) -> None:
	matches = _glob_matches(root, pattern, pattern_field)
	unique_matches = sorted(set(matches))
	if not unique_matches:
		raise ValidationError(pattern_field, "must select at least one Python source")
	pattern_selected: set[str] = set()
	pattern_bytes = 0
	for match in unique_matches:
		resolved_relative = _register_source(
			match,
			root,
			component_index,
			declaration.name,
			manifest,
			pattern_field,
			selected,
			totals,
		)
		if resolved_relative is None:
			continue
		pattern_selected.add(resolved_relative)
		pattern_bytes += len(resolved_relative.encode("utf-8"))
		if pattern_bytes > MAX_SUPPLEMENTAL_TARGET_BYTES:
			raise ValidationError(
				pattern_field,
				f"matched paths must use at most {MAX_SUPPLEMENTAL_TARGET_BYTES} bytes",
			)
	totals.add(pattern_field, len(pattern_selected), pattern_bytes)


def _resolve_declaration(
	root: Path,
	manifest: Manifest,
	component_index: int,
	declaration_index: int,
	declaration: EnvironmentExample,
	seen_names: set[str],
	totals: _SelectionTotals,
) -> EnvironmentExample:
	field_name = f"python[{component_index}].environment_examples[{declaration_index}]"
	canonical_name = declaration.name.casefold()
	if canonical_name in seen_names:
		raise ValidationError(f"{field_name}.name", "duplicate environment-example name")
	seen_names.add(canonical_name)
	_example_path(root, declaration, field_name)
	selected: dict[str, str] = {}
	pattern_field = f"{field_name}.sources"
	for pattern_index, pattern in enumerate(declaration.sources):
		pattern_field = f"{field_name}.sources[{pattern_index}]"
		_select_pattern(
			root,
			pattern,
			component_index,
			declaration,
			manifest,
			pattern_field,
			selected,
			totals,
		)
	if not selected:
		raise ValidationError(pattern_field, "must select at least one Python source")
	return replace(declaration, selected_sources=tuple(sorted(selected.values())))


def resolve_environment_examples(root: Path, manifest: Manifest) -> Manifest:
	"""Expand each declared source glob once and attach its bounded candidate files."""
	resolved_root = _resolved_root(root)
	totals = _SelectionTotals()
	selected_by_component: list[list[EnvironmentExample]] = [[] for _ in manifest.python]
	seen_names: set[str] = set()
	for component_index, component in enumerate(manifest.python):
		for declaration_index, declaration in enumerate(component.environment_examples):
			selected = _resolve_declaration(
				resolved_root,
				manifest,
				component_index,
				declaration_index,
				declaration,
				seen_names,
				totals,
			)
			selected_by_component[component_index].append(selected)

	components = tuple(
		replace(component, environment_examples=tuple(selected_by_component[index]))
		for index, component in enumerate(manifest.python)
	)
	return replace(manifest, python=components)


def parse_example_keys(text: str) -> tuple[frozenset[str], tuple[ExampleIssue, ...]]:
	"""Read assignment names only; never retain or return dotenv values."""
	keys: set[str] = set()
	issues: list[ExampleIssue] = []
	for line_number, original in enumerate(text.splitlines(), start=1):
		line = original.removeprefix("\ufeff") if line_number == 1 else original
		assignment = line.strip()
		if not assignment or assignment.startswith("#"):
			continue
		if assignment.startswith("export") and len(assignment) > len("export"):
			next_character = assignment[len("export")]
			if next_character.isspace():
				assignment = assignment[len("export") :].lstrip()
		equal = assignment.find("=")
		if equal < 0:
			issues.append(ExampleIssue(line_number, "malformed_assignment"))
			continue
		key = assignment[:equal].strip()
		value = assignment[equal + 1 :].lstrip()
		if not _ASSIGNMENT_KEY.fullmatch(key):
			issues.append(ExampleIssue(line_number, "malformed_assignment"))
			continue
		if value.startswith(("'", '"')) and not _quoted_value_is_well_formed(value):
			issues.append(ExampleIssue(line_number, "malformed_assignment", key))
			continue
		if key in keys:
			issues.append(ExampleIssue(line_number, "duplicate_assignment", key))
		else:
			keys.add(key)
	return frozenset(keys), tuple(issues)


def _quoted_value_is_well_formed(value: str) -> bool:
	quote = value[0]
	escaped = False
	for index in range(1, len(value)):
		character = value[index]
		if escaped:
			escaped = False
		elif character == "\\":
			escaped = True
		elif character == quote:
			remainder = value[index + 1 :].strip()
			return not remainder or remainder.startswith("#")
	return False

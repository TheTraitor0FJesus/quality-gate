"""Two-way manual Reference coverage and interface cross-link checks."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import runner as _runner
from .contract_models import DocumentationContract, DocumentationSurface
from .documentation_common import (
	failed_or_passed,
	finding,
	json_command,
	lines_outside_fences,
	not_applicable,
	resolve_document_target,
	select_files,
	unchecked,
)
from .documentation_links import (
	RenderedHeadings,
	_heading_anchors,
	_html_anchor_locations,
	renderer_heading_inventory,
)
from .documentation_markdown import markdown_tokens

MAX_DOCUMENTATION_ENTRIES = 4096
MAX_DOCUMENTED_SIGNATURES = 128
_REFERENCE = re.compile(r"^\s{0,3}\[([^\]]+)\]:\s*(\S+|<[^>]*>)(?:\s+.*)?$")
_REFERENCE_ENTRY = re.compile(r"^\s*<!--\s*quality-gate:reference\s+(\{.*\})\s*-->\s*$")
_CONCEPT_ENTRY = re.compile(r"^\s*<!--\s*quality-gate:concept\s+(\{.*\})\s*-->\s*$")


def documentation_reference_result(
	root: Path, contract: DocumentationContract | None
) -> _runner.CheckResult:
	check_id = "repository.documentation.reference"
	if contract is None or not contract.surfaces:
		return not_applicable(check_id, "no public documentation surface is declared")
	rendered, issue = renderer_heading_inventory(root, contract, 120)
	if issue:
		return unchecked(check_id, "heading renderer is unavailable", issue)
	findings: list[_runner.Finding] = []
	for surface in contract.surfaces:
		result = _surface_reference_result(root, surface, rendered)
		if isinstance(result, _runner.CheckResult):
			return result
		findings.extend(result)
	return failed_or_passed(
		check_id, "public interfaces and manual Reference entries agree", findings
	)


def _interface_catalog(
	root: Path, surface: DocumentationSurface
) -> tuple[list[dict[str, Any]] | None, tuple[_runner.Finding, ...]]:
	output, issue = json_command(
		root, surface.discovery, 120, "interface tool did not produce JSON"
	)
	if issue:
		return None, issue
	items = output.get("interfaces") if isinstance(output, dict) else output
	if not isinstance(items, list) or len(items) > MAX_DOCUMENTATION_ENTRIES:
		return None, (finding(surface.name, "interface inventory must be a bounded list"),)
	result: list[dict[str, Any]] = []
	all_ids: set[str] = set()
	public_aliases: set[str] = set()
	for index, value in enumerate(items):
		if not isinstance(value, dict):
			return None, (
				finding(surface.name, f"interface inventory item {index} is not an object"),
			)
		identity, name, kind, public = (value.get(key) for key in ("id", "name", "kind", "public"))
		if (
			not isinstance(identity, str)
			or not identity
			or not isinstance(name, str)
			or not name
			or not isinstance(kind, str)
			or not kind
			or not isinstance(public, bool)
		):
			return None, (
				finding(
					surface.name,
					f"interface inventory item {index} lacks id, name, kind, or public",
				),
			)
		if identity in all_ids:
			return None, (finding(surface.name, f"interface inventory repeats id: {identity}"),)
		all_ids.add(identity)
		if not public:
			continue
		validated, issue = _public_interface(value, surface.name)
		if issue or validated is None:
			return None, issue
		mentions = validated["mentions"]
		if public_aliases.intersection(mentions):
			return None, (
				finding(
					surface.name, f"public interface mention aliases are ambiguous: {identity}"
				),
			)
		public_aliases.update(mentions)
		result.append(validated)
	return result, ()


def _reference_entries(
	root: Path, surface: DocumentationSurface
) -> tuple[list[tuple[str, dict[str, Any]]] | None, list[_runner.Finding] | None]:
	paths, issue = select_files(root, surface.reference)
	if issue:
		return None, list(issue)
	if not paths:
		return None, [finding(surface.name, "Reference selection is empty")]
	entries: list[tuple[str, dict[str, Any]]] = []
	for relative, path in paths:
		try:
			text = path.read_text(encoding="utf-8")
		except (OSError, UnicodeError):
			return None, [finding(relative, "Reference file cannot be read as UTF-8")]
		for line_number, line in lines_outside_fences(text):
			if _REFERENCE.match(line):
				continue
			match = _REFERENCE_ENTRY.match(line)
			if not match:
				continue
			try:
				metadata = json.loads(match.group(1))
			except json.JSONDecodeError:
				return None, [finding(relative, "Reference metadata is invalid JSON", line_number)]
			if (
				not isinstance(metadata, dict)
				or not isinstance(metadata.get("id"), str)
				or not isinstance(metadata.get("anchor"), str)
				or not metadata["id"]
				or not metadata["anchor"]
				or (
					metadata.get("signature") is not None
					and not isinstance(metadata.get("signature"), str)
				)
			):
				return None, [
					finding(relative, "Reference metadata needs id and anchor strings", line_number)
				]
			entries.append(
				(
					relative,
					{
						"id": metadata["id"],
						"anchor": metadata["anchor"],
						"signature": metadata.get("signature"),
						"line": line_number,
					},
				)
			)
	return entries, None


def _concept_entries(
	root: Path, surface: DocumentationSurface, rendered: RenderedHeadings | None
) -> tuple[set[tuple[str, str]] | None, tuple[_runner.Finding, ...]]:
	paths, issue = select_files(root, surface.learn)
	if issue:
		return None, issue
	if not paths:
		return None, (finding(surface.name, "Learn selection is empty"),)
	concepts: set[tuple[str, str]] = set()
	concept_ids: set[str] = set()
	for relative, path in paths:
		file_concepts, issue = _file_concepts(relative, path, rendered, concept_ids)
		if issue:
			return None, issue
		concepts.update(file_concepts or ())
	return concepts, ()


def _entry_links_to_concept(
	root: Path,
	reference_path: str,
	entry: dict[str, Any],
	concepts: set[tuple[str, str]],
) -> bool:
	try:
		text = (root / reference_path).read_text(encoding="utf-8")
	except (OSError, UnicodeError):
		return False
	from .documentation_common import links

	section = entry.get("section")
	if section is None:
		return False
	start, end = section
	return any(
		resolve_document_target(root, reference_path, href) in concepts
		for number, href in links(text)
		if start <= number <= end
	)


def _check_interface_mentions(
	root: Path,
	surface: DocumentationSurface,
	catalog: list[dict[str, Any]],
	entries: dict[str, tuple[str, dict[str, Any]]],
) -> list[_runner.Finding]:
	patterns = (*surface.learn, *surface.guides, *surface.quick_starts)
	paths, issue = select_files(root, patterns)
	if issue:
		return list(issue)
	aliases = {
		mention: interface["id"] for interface in catalog for mention in interface["mentions"]
	}
	findings: list[_runner.Finding] = []
	for relative, path in paths:
		try:
			text = path.read_text(encoding="utf-8")
		except (OSError, UnicodeError):
			return [finding(relative, "documentation file cannot be read as UTF-8")]
		findings.extend(_file_interface_mentions(root, relative, text, aliases, entries))
	return findings


def _surface_reference_result(
	root: Path, surface: DocumentationSurface, rendered: RenderedHeadings | None
) -> list[_runner.Finding] | _runner.CheckResult:
	check_id = "repository.documentation.reference"
	findings: list[_runner.Finding] = []
	catalog, issue = _interface_catalog(root, surface)
	if issue or catalog is None:
		return unchecked(check_id, "authoritative interface discovery is unavailable", issue)
	entries, entry_issues = _reference_entries(root, surface)
	if entry_issues:
		findings.extend(entry_issues)
		return findings
	if entries is None:
		return unchecked(check_id, "Reference entries are unavailable", ())
	catalog_by_id = {interface["id"]: interface for interface in catalog}
	entry_by_id = _index_reference_entries(root, entries, rendered, findings)
	for identity in sorted(set(catalog_by_id) - set(entry_by_id)):
		findings.append(
			finding(surface.name, f"public interface is missing a Reference entry: {identity}")
		)
	for identity in sorted(set(entry_by_id) - set(catalog_by_id)):
		findings.append(
			finding(
				entry_by_id[identity][0],
				f"Reference entry is not a public interface: {identity}",
			)
		)
	comparison = _compare_reference_declarations(catalog_by_id, entry_by_id, findings)
	if comparison is not None:
		return comparison
	concepts, issue = _concept_entries(root, surface, rendered)
	if issue or concepts is None:
		return unchecked(
			check_id, "machine-readable Learn concept identities are unavailable", issue
		)
	for path, entry in entries:
		if not _entry_links_to_concept(root, path, entry, concepts):
			findings.append(
				finding(path, f"Reference entry has no valid Learn concept link: {entry['id']}")
			)
	findings.extend(_check_interface_mentions(root, surface, catalog, entry_by_id))
	return findings


def _index_reference_entries(
	root: Path,
	entries: list[tuple[str, dict[str, Any]]],
	rendered: RenderedHeadings | None,
	findings: list[_runner.Finding],
) -> dict[str, tuple[str, dict[str, Any]]]:
	entry_by_id: dict[str, tuple[str, dict[str, Any]]] = {}
	seen_anchors: set[tuple[str, str]] = set()
	for path, entry in entries:
		identity = entry["id"]
		anchor = entry["anchor"]
		if identity in entry_by_id:
			findings.append(finding(path, f"Reference repeats interface id: {identity}"))
		else:
			entry_by_id[identity] = (path, entry)
		anchor_key = (path, anchor)
		if anchor_key in seen_anchors:
			findings.append(finding(path, f"Reference repeats anchor: {anchor}"))
		seen_anchors.add(anchor_key)
		findings.extend(_bind_reference_entry(root, path, entry, rendered))
	return entry_by_id


def _bind_reference_entry(
	root: Path, path: str, entry: dict[str, Any], rendered: RenderedHeadings | None
) -> list[_runner.Finding]:
	try:
		text = (root / path).read_text(encoding="utf-8")
	except (OSError, UnicodeError):
		return [finding(path, "Reference file cannot be read as UTF-8")]
	headings = [
		(token.map[0] + 1, int(token.tag[1:]))
		for token in markdown_tokens(text)
		if token.type == "heading_open" and token.map
	]
	next_entry = next(
		(
			number
			for number, line in lines_outside_fences(text)
			if number > entry["line"] and _REFERENCE_ENTRY.match(line)
		),
		len(text.splitlines()) + 1,
	)
	current = next(
		((line, level) for line, level in headings if entry["line"] < line < next_entry), None
	)
	if current is None:
		return [finding(path, "Reference metadata needs an entry heading", entry["line"])]
	start, level = current
	end = next(
		(line - 1 for line, depth in headings if line > start and depth <= level),
		len(text.splitlines()),
	)
	end = min(end, next_entry - 1)
	entry["section"] = (start, end)
	if rendered and path in rendered.anchors:
		if entry["anchor"] not in rendered.anchors[path]:
			return [finding(path, f"Reference entry anchor does not exist: {entry['anchor']}")]
		if path not in rendered.headings:
			return [finding(path, "renderer must bind Reference heading lines to anchor IDs")]
		heading_ids = rendered.headings[path]
	else:
		heading_ids = _heading_anchors(text)
	locations = [*_html_anchor_locations(text), *heading_ids.items()]
	matching = [line for line, anchor in locations if anchor == entry["anchor"]]
	if len(matching) != 1:
		return [finding(path, f"Reference entry anchor must exist exactly once: {entry['anchor']}")]
	anchor_line = matching[0]
	if not entry["line"] < anchor_line <= end or (
		anchor_line >= start and _anchor_precedes_other_heading(text, anchor_line, headings)
	):
		return [finding(path, f"Reference anchor belongs to another section: {entry['anchor']}")]
	return []


def _anchor_precedes_other_heading(
	text: str, anchor_line: int, headings: list[tuple[int, int]]
) -> bool:
	if any(line == anchor_line for line, _level in headings):
		return False
	next_heading = next((line for line, _level in headings if line > anchor_line), None)
	if next_heading is None:
		return False
	between = text.splitlines()[anchor_line : next_heading - 1]
	return all(not line.strip() for line in between)


def _compare_reference_declarations(
	catalog_by_id: dict[str, dict[str, Any]],
	entry_by_id: dict[str, tuple[str, dict[str, Any]]],
	findings: list[_runner.Finding],
) -> _runner.CheckResult | None:
	check_id = "repository.documentation.reference"
	for identity in sorted(set(catalog_by_id) & set(entry_by_id)):
		interface = catalog_by_id[identity]
		path, entry = entry_by_id[identity]
		if entry["anchor"] != interface["anchor"]:
			findings.append(
				finding(
					path,
					f"Reference anchor differs from the authoritative identity: {identity}",
				)
			)
		if interface["kind"] == "named-export" and entry["anchor"] != interface["name"]:
			findings.append(
				finding(path, f"named export anchor must equal its public name: {identity}")
			)
		authoritative_signature = interface.get("signature")
		if interface["documented_signatures"] and authoritative_signature is None:
			return unchecked(
				check_id,
				"documented signatures have no authoritative declaration",
				(finding(path, f"source tooling must provide a signature for {identity}"),),
			)
		if any(
			signature != authoritative_signature for signature in interface["documented_signatures"]
		):
			findings.append(
				finding(
					path,
					"documented signature differs from the authoritative declaration: "
					+ str(identity),
				)
			)
		if (
			authoritative_signature is not None
			and entry.get("signature") is not None
			and entry.get("signature") != authoritative_signature
		):
			findings.append(
				finding(
					path,
					"documented signature differs from the authoritative declaration: "
					+ str(identity),
				)
			)
		elif entry.get("signature") is not None and authoritative_signature is None:
			return unchecked(
				check_id,
				"signature comparison has no authoritative declaration",
				(
					finding(
						path,
						f"authoritative tooling did not provide a signature for {identity}",
					),
				),
			)
	return None


def _public_interface(
	value: dict[str, Any],
	name: str,
) -> tuple[dict[str, Any] | None, tuple[_runner.Finding, ...]]:
	identity = value["id"]
	anchor = value.get("anchor")
	mentions = value.get("mentions", [value["name"]])
	signature = value.get("signature")
	documented_signatures = value.get("documented_signatures")
	if (
		not isinstance(documented_signatures, list)
		or len(documented_signatures) > MAX_DOCUMENTED_SIGNATURES
		or any(not isinstance(item, str) or not item for item in documented_signatures)
	):
		return None, (
			finding(
				name,
				"discovery must classify actual Reference declarations "
				"in documented_signatures: " + str(identity),
			),
		)
	if not isinstance(anchor, str) or not anchor:
		return None, (finding(name, f"public interface has no stable anchor: {identity}"),)
	if (
		not isinstance(mentions, list)
		or not mentions
		or any(not isinstance(mention, str) or not mention for mention in mentions)
		or (signature is not None and not isinstance(signature, str))
	):
		return None, (
			finding(name, f"public interface has invalid aliases or signature: {identity}"),
		)
	return {**value, "mentions": tuple(mentions)}, ()


def _file_concepts(
	relative: str,
	path: Path,
	rendered: RenderedHeadings | None,
	concept_ids: set[str],
) -> tuple[set[tuple[str, str]] | None, tuple[_runner.Finding, ...]]:
	concepts: set[tuple[str, str]] = set()
	try:
		lines = path.read_text(encoding="utf-8").splitlines()
	except (OSError, UnicodeError):
		return None, (finding(relative, "Learn file cannot be read as UTF-8"),)
	if rendered and relative in rendered.anchors:
		if relative not in rendered.headings:
			return None, (
				finding(relative, "renderer must provide heading line bindings for Learn concepts"),
			)
		headings = rendered.headings[relative]
	else:
		headings = _heading_anchors("\n".join(lines))
	for number, line in lines_outside_fences("\n".join(lines)):
		index = number - 1
		match = _CONCEPT_ENTRY.match(line)
		if not match:
			continue
		try:
			metadata = json.loads(match.group(1))
		except json.JSONDecodeError:
			return None, (finding(relative, "Learn concept metadata is invalid JSON", index + 1),)
		if (
			not isinstance(metadata, dict)
			or not isinstance(metadata.get("id"), str)
			or not metadata["id"]
		):
			return None, (finding(relative, "Learn concept metadata needs a stable id", index + 1),)
		if metadata["id"] in concept_ids:
			return None, (
				finding(relative, f"Learn concept id is duplicated: {metadata['id']}", index + 1),
			)
		concept_ids.add(metadata["id"])
		anchor = headings.get(index + 2)
		if not anchor:
			return None, (
				finding(relative, "concept metadata must immediately precede a heading", index + 2),
			)
		concepts.add((relative, anchor))
	return concepts, ()


def _file_interface_mentions(
	root: Path,
	relative: str,
	text: str,
	aliases: dict[str, str],
	entries: dict[str, tuple[str, dict[str, Any]]],
) -> list[_runner.Finding]:
	findings: list[_runner.Finding] = []
	for block in markdown_tokens(text):
		if block.type != "inline" or block.map is None:
			continue
		target: str | None = None
		for token in block.children or []:
			if token.type == "link_open":
				href = token.attrGet("href")
				target = href if isinstance(href, str) else None
			elif token.type == "link_close":
				target = None
			elif token.type == "code_inline":
				mention = re.sub(r"\(.*\)$", "", token.content.strip()).strip()
				identity = aliases.get(mention)
				if identity is None:
					continue
				line_number = (
					block.map[0]
					+ 1
					+ block.content[: token.meta.get("source_offset", 0)].count("\n")
				)
				entry = entries.get(identity)
				if entry is None:
					findings.append(
						finding(
							relative,
							f"public interface has no Reference target: {identity}",
							line_number,
						)
					)
					continue
				expected_path, metadata = entry
				path_fragment = (
					resolve_document_target(root, relative, target) if target is not None else None
				)
				if path_fragment != (expected_path, metadata["anchor"]):
					findings.append(
						finding(
							relative,
							"public interface mention must link to its Reference entry: "
							+ str(identity),
							line_number,
						)
					)
	return findings

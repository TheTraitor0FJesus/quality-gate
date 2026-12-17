"""Markdown link and fragment resolution against the supplied candidate tree."""

from __future__ import annotations

import html
import re
from collections import Counter
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

from ..core.contract_models import DocumentationContract
from ..core.contracts import Finding
from .documentation_markdown import inline_text, markdown_tokens

_HTML_HREF = re.compile(r"<a\b[^>]*\bhref\s*=\s*(['\"])(.*?)\1[^>]*>", re.I)


@dataclass(frozen=True)
class RenderedHeadings:
	anchors: dict[str, set[str]]
	headings: dict[str, dict[int, str]]


def markdown_link_findings(
	root: Path, renderer_anchors: dict[str, set[str]] | None = None
) -> list[Finding]:
	"""Return location-specific failures for links in Markdown files under root."""
	markdown, issue = _read_markdown(root)
	if issue:
		return issue
	anchors = {relative: _anchors(text) for relative, (_path, text) in markdown.items()}
	if renderer_anchors:
		anchors.update(renderer_anchors)
	findings: list[Finding] = []
	root_resolved = root.resolve()
	for relative, (path, text) in markdown.items():
		findings.extend(_file_link_findings(root_resolved, relative, path, text, anchors))
	return findings


def renderer_heading_inventory(
	root: Path, contract: DocumentationContract | None, timeout_seconds: int
) -> tuple[RenderedHeadings | None, tuple[Finding, ...]]:
	from .documentation_common import json_command, select_files

	if contract is None or not contract.link_renderers:
		return None, ()
	combined: dict[str, set[str]] = {}
	heading_lines: dict[str, dict[int, str]] = {}
	for renderer in contract.link_renderers:
		paths, issue = select_files(root, renderer.paths)
		if issue:
			return None, issue
		if not paths:
			return None, (Finding(renderer.name, message="renderer selection is empty"),)
		selected = {path for path, _ in paths}
		if selected & combined.keys():
			return None, (Finding(renderer.name, message="renderer selections overlap"),)
		output, issue = json_command(
			root,
			renderer.command,
			timeout_seconds,
			"heading renderer did not produce JSON",
		)
		if issue:
			return None, issue
		validated, issue = _validate_renderer_output(root, renderer.name, selected, output)
		if issue or validated is None:
			return None, issue
		combined.update(validated.anchors)
		heading_lines.update(validated.headings)
	return RenderedHeadings(combined, heading_lines), ()


def _broken(path: str, line: int, target: str, reason: str) -> Finding:
	return Finding(
		path,
		line=line,
		message=f"internal Markdown link does not resolve ({reason}): {target[:160]}",
		action="repair the link target or fragment",
	)


def _resolve_target(candidate: Path) -> Path | None:
	if candidate.exists():
		return candidate
	return None


def _html_anchors(text: str) -> set[str]:
	return {anchor for _line, anchor in _html_anchor_locations(text)}


class _AnchorParser(HTMLParser):
	def __init__(self) -> None:
		super().__init__(convert_charrefs=True)
		self.anchors: list[tuple[int, str]] = []

	def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
		anchors = {
			value
			for name, value in attrs
			if value and (name == "id" or (tag == "a" and name == "name"))
		}
		self.anchors.extend((self.getpos()[0] - 1, value) for value in sorted(anchors))


def _html_anchor_locations(text: str) -> list[tuple[int, str]]:
	result: list[tuple[int, str]] = []
	for block in markdown_tokens(text):
		line = block.map[0] + 1 if block.map else 1
		for token in [block, *(block.children or [])]:
			if token.type in {"html_block", "html_inline"}:
				parser = _AnchorParser()
				parser.feed(token.content)
				offset = token.meta.get("source_offset", 0)
				number = line + block.content[:offset].count("\n")
				result.extend((number + offset, anchor) for offset, anchor in parser.anchors)
	return result


def _heading_anchors(text: str) -> dict[int, str]:
	result: dict[int, str] = {}
	seen: Counter[str] = Counter()
	used = _html_anchors(text)
	tokens = markdown_tokens(text)
	for index, token in enumerate(tokens):
		if token.type != "heading_open" or token.map is None:
			continue
		heading = tokens[index + 1].content
		custom = re.search(r"\s*\{#([^\s}]+)\}\s*$", heading)
		if custom:
			slug = custom.group(1)
		else:
			base = _github_slug(inline_text(tokens[index + 1].children or []))
			ordinal = seen[base]
			slug = base if ordinal == 0 else f"{base}-{ordinal}"
			while slug in used:
				ordinal += 1
				slug = f"{base}-{ordinal}"
			seen[base] = ordinal + 1
		used.add(slug)
		result[token.map[0] + 1] = slug
	return result


def _anchors(text: str) -> set[str]:
	return _html_anchors(text) | set(_heading_anchors(text).values())


def _github_slug(heading: str) -> str:
	value = heading.casefold()
	value = "-".join(value.split())
	return "".join(
		character
		for character in value
		if character == "-" or character.isalnum() or character == "_"
	)


def _links(text: str) -> list[tuple[int, str]]:
	links: list[tuple[int, str]] = []
	for block in markdown_tokens(text):
		line = (block.map[0] + 1) if block.map else 1
		if block.type == "html_block":
			content = re.sub(r"<!--.*?-->", "", block.content, flags=re.S)
			for match in _HTML_HREF.finditer(content):
				links.append(
					(line + content[: match.start()].count("\n"), html.unescape(match.group(2)))
				)
		for token in block.children or ():
			offset = token.meta.get("source_offset", 0)
			number = line + block.content[:offset].count("\n")
			if token.type in {"link_open", "image"}:
				target = token.attrGet("href" if token.type == "link_open" else "src")
				if isinstance(target, str):
					links.append((number, target))
			elif token.type == "html_inline" and not token.content.startswith("<!--"):
				for match in _HTML_HREF.finditer(token.content):
					links.append((number, html.unescape(match.group(2))))
	return links


def _read_markdown(
	root: Path,
) -> tuple[dict[str, tuple[Path, str]], list[Finding]]:
	markdown: dict[str, tuple[Path, str]] = {}
	for path in sorted((*root.rglob("*.md"), *root.rglob("*.markdown"))):
		if path.is_symlink() or not path.is_file():
			continue
		relative = path.relative_to(root).as_posix()
		try:
			markdown[relative] = (path, path.read_text(encoding="utf-8"))
		except (OSError, UnicodeError):
			return {}, [
				Finding(
					relative,
					message="document is unreadable or not valid UTF-8",
					action="restore a readable Markdown document",
				)
			]
	return markdown, []


def _file_link_findings(
	root_resolved: Path,
	relative: str,
	path: Path,
	text: str,
	anchors: dict[str, set[str]],
) -> list[Finding]:
	findings: list[Finding] = []
	for line, target in _links(text):
		parts = urlsplit(target)
		if parts.scheme or parts.netloc or target.startswith(("/", "//")):
			continue
		decoded_path = unquote(parts.path)
		decoded_fragment = unquote(parts.fragment)
		if decoded_path:
			resolved = (path.parent / decoded_path).resolve(strict=False)
			if not resolved.is_relative_to(root_resolved):
				findings.append(_broken(relative, line, target, "target escapes the candidate"))
				continue
			candidate = _resolve_target(resolved)
			if candidate is None:
				findings.append(
					_broken(relative, line, target, "target does not exist in the candidate")
				)
				continue
			target_relative = candidate.relative_to(root_resolved).as_posix()
			if decoded_fragment and target_relative.lower().endswith((".md", ".markdown")):
				if decoded_fragment not in anchors.get(target_relative, set()):
					findings.append(
						_broken(relative, line, target, "heading or explicit anchor does not exist")
					)
		elif decoded_fragment and decoded_fragment not in anchors.get(relative, set()):
			findings.append(
				_broken(relative, line, target, "heading or explicit anchor does not exist")
			)
	return findings


def _validate_renderer_output(
	root: Path,
	name: str,
	selected: set[str],
	output: object,
) -> tuple[RenderedHeadings | None, tuple[Finding, ...]]:
	combined: dict[str, set[str]] = {}
	heading_lines: dict[str, dict[int, str]] = {}
	if (
		not isinstance(output, dict)
		or output.get("schema") != 1
		or not isinstance(output.get("anchors"), dict)
	):
		return None, (
			Finding(name, message="renderer output must use schema 1 with an anchors map"),
		)
	anchors = output["anchors"]
	if set(anchors) != selected:
		return None, (
			Finding(
				name,
				message="renderer output does not cover its exact selected Markdown files",
			),
		)
	for path, values in anchors.items():
		if (
			not isinstance(values, list)
			or any(not isinstance(value, str) or not value for value in values)
			or len(set(values)) != len(values)
		):
			return None, (
				Finding(path, message="renderer returned invalid or duplicate heading IDs"),
			)
		combined[path] = set(values)
	bindings = output.get("headings", {})
	if not isinstance(bindings, dict) or not set(bindings).issubset(selected):
		return None, (Finding(name, message="renderer heading bindings have invalid paths"),)
	for path, entries in bindings.items():
		try:
			if not isinstance(entries, dict):
				raise ValueError("heading map required")
			mapped = {int(line): anchor for line, anchor in entries.items()}
			expected = _heading_anchors((root / path).read_text(encoding="utf-8"))
			if (
				set(mapped) != set(expected)
				or any(str(line) not in entries for line in mapped)
				or any(
					not isinstance(anchor, str) or anchor not in combined[path]
					for anchor in mapped.values()
				)
				or len(set(mapped.values())) != len(mapped)
			):
				raise ValueError("heading map does not match rendered headings")
		except (ValueError, TypeError, OSError, UnicodeError):
			return None, (
				Finding(
					path,
					message="renderer must bind actual heading lines to unique rendered IDs",
				),
			)
		heading_lines[path] = mapped
	return RenderedHeadings(combined, heading_lines), ()

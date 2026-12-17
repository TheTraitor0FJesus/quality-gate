"""Data-only, formatting-preserving version edits and explicit registrations."""

from __future__ import annotations

import ast
import json
import re
import tomllib
from collections.abc import Mapping

from .publication import PublicationError
from .publication_flow_support import _projection

_STRINGS = re.compile(
	r'''"""[\s\S]*?"""|\x27\x27\x27[\s\S]*?\x27\x27\x27|"(?:\\.|[^"\\])*"|'[^']*' ''', re.X
)


def projection_edit(content: str, projection: Mapping[str, object], old: str, new: str) -> str:
	"""Locate the unique scalar by parsing each possible edit, never executing source."""
	if _projection(content, projection) != old:
		raise PublicationError("native version projections disagree with the authority")
	prefix = str(projection.get("prefix", ""))
	options: list[str] = []
	for match in _STRINGS.finditer(content):
		token = match.group()
		try:
			value = (
				json.loads(token)
				if projection["format"] == "json"
				else tomllib.loads("value = " + token)["value"]
				if projection["format"] == "toml"
				else ast.literal_eval(token)
			)
		except (ValueError, SyntaxError):
			continue
		if value != prefix + old:
			continue
		quote = token[:3] if token.startswith(('"""', "'''")) else token[0]
		replacement = quote + prefix + new + quote
		candidate = content[: match.start()] + replacement + content[match.end() :]
		try:
			if _projection(candidate, projection) == new:
				options.append(candidate)
		except (ValueError, SyntaxError):
			continue
	if len(options) != 1:
		raise PublicationError(
			"version scalar is missing, ambiguous or unsupported; edit it manually"
		)
	return options[0]


def registration_edit(content: str, key: str, kind: str, old: str, new: str) -> str:
	"""Extend declared literal provider inventories while retaining historical entries."""
	tree = ast.parse(content)
	assignments = [
		node
		for node in tree.body
		if isinstance(node, ast.Assign)
		and len(node.targets) == 1
		and isinstance(node.targets[0], ast.Name)
		and node.targets[0].id == key
	]
	writes = [
		node
		for node in ast.walk(tree)
		if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and node.id == key
	]
	if len(assignments) != 1 or len(writes) != 1:
		raise PublicationError(f"registration {key} requires one literal assignment")
	expected: object
	node = assignments[0].value
	if kind == "version-map" and isinstance(node, ast.Dict):
		value = ast.literal_eval(node)
		if (
			not isinstance(value, dict)
			or len(value) != len(node.keys)
			or value.get("v" + old) != old
			or "v" + new in value
		):
			raise PublicationError(f"registration {key} conflicts with the current candidate")
		entry = f'"v{new}": "{new}",'
		expected = {**value, "v" + new: new}
	elif (
		kind in {"candidate-policy", "historical-policy"}
		and isinstance(node, ast.Call)
		and isinstance(node.func, ast.Name)
		and node.func.id == "frozenset"
		and len(node.args) == 1
		and not node.keywords
	):
		node = node.args[0]
		value = ast.literal_eval(node)
		if (
			not isinstance(node, ast.Set)
			or not isinstance(value, set)
			or len(value) != len(node.elts)
		):
			raise PublicationError(f"registration {key} requires a unique literal set")
		version = old if kind == "historical-policy" else new
		if "v" + version in value:
			if kind == "historical-policy":
				return content
			raise PublicationError(f"registration {key} already contains the candidate")
		if kind == "candidate-policy" and "v" + old not in value:
			raise PublicationError(f"registration {key} lacks the current policy")
		entry = f'"v{version}",'
		expected = value | {"v" + version}
	else:
		raise PublicationError(f"unsupported registration {key}")
	return _insert_entry(content, key, kind, node, tree.body.index(assignments[0]), entry, expected)


def _insert_entry(
	content: str, key: str, kind: str, node: ast.expr, index: int, entry: str, expected: object
) -> str:
	lines = content.splitlines(keepends=True)
	if node.end_lineno is None or node.lineno == node.end_lineno:
		raise PublicationError(f"registration {key} requires a multiline literal")
	closing = lines[node.end_lineno - 1]
	indent = closing[: len(closing) - len(closing.lstrip())]
	unit = "\t" if "\t" in lines[node.lineno] else "    "
	newline = "\r\n" if closing.endswith("\r\n") else "\n"
	lines.insert(node.end_lineno - 1, indent + unit + entry + newline)
	candidate = "".join(lines)
	try:
		assignment = ast.parse(candidate).body[index]
		if not isinstance(assignment, ast.Assign):
			raise ValueError("invalid assignment")
		literal = assignment.value
		if kind != "version-map":
			if not isinstance(literal, ast.Call):
				raise ValueError("invalid policy")
			literal = literal.args[0]
		if ast.literal_eval(literal) != expected:
			raise ValueError("registration contents differ")
	except (ValueError, SyntaxError) as error:
		raise PublicationError(
			f"registration {key} requires a separated multiline literal with a trailing comma"
		) from error
	return candidate

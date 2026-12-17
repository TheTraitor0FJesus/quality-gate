"""Root scanner inputs from a captured candidate or immutable Git objects."""

from __future__ import annotations

import os
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path

from ..core.edit_protocol import MAX_CONFIG_BYTES, EditError
from ..environments.edit_inputs import Configuration
from ..process.edit_process import run_process
from ..process.operation import current_operation

CONFIG = ".gitleaks.toml"
IGNORE = ".gitleaksignore"


def _validate_keys(value: object) -> None:
	if isinstance(value, list):
		for item in value:
			_validate_keys(item)
	elif isinstance(value, dict):
		keys = {key.casefold() for key in value}
		# Viper folds case and treats dots as separators, unlike TOML quoted keys.
		if len(keys) != len(value) or any("." in key for key in keys):
			raise EditError("configuration")
		for item in value.values():
			_validate_keys(item)


def _validate_config(content: bytes) -> None:
	try:
		parsed = tomllib.loads(content.decode("utf-8"))
		_validate_keys(parsed)
	except (ValueError, RecursionError) as error:
		raise EditError("configuration") from error
	values = {key.casefold(): value for key, value in parsed.items()}
	extend = values.get("extend", {})
	if not isinstance(extend, dict):
		raise EditError("configuration")
	options = {key.casefold(): value for key, value in extend.items()}
	defaults = options.get("usedefault", False)
	rules = values.get("rules", [])
	if (
		{"path", "url"}.intersection(options)
		or not isinstance(defaults, bool)
		or not isinstance(rules, list)
		or not (defaults or rules)
	):
		raise EditError("configuration")
	rule_ids: set[str] = set()
	for rule in rules:
		if not isinstance(rule, dict):
			raise EditError("configuration")
		rule_id = next((value for key, value in rule.items() if key.casefold() == "id"), None)
		if not isinstance(rule_id, str) or not rule_id.strip() or rule_id in rule_ids:
			raise EditError("configuration")
		rule_ids.add(rule_id)


@dataclass(frozen=True, slots=True)
class ScannerConfiguration:
	config: bytes | None
	ignore: bytes | None

	def __post_init__(self) -> None:
		if self.config is not None:
			_validate_config(self.config)
		if self.ignore is not None:
			try:
				self.ignore.decode("utf-8")
			except UnicodeError as error:
				raise EditError("configuration") from error
			if b"\0" in self.ignore:
				raise EditError("configuration")

	@classmethod
	def capture(cls, inputs: Configuration) -> ScannerConfiguration:
		return cls(inputs.capture(CONFIG), inputs.capture(IGNORE))

	def materialize(self, root: Path) -> set[str]:
		paths = set()
		for name, content in ((CONFIG, self.config), (IGNORE, self.ignore)):
			if content is not None:
				(root / name).write_bytes(content)
				paths.add(name)
		return paths


def scanner_environment() -> dict[str, str]:
	allowed = {"LANG", "LC_ALL", "PATH"}
	environment = {key: value for key, value in os.environ.items() if key in allowed}
	environment.update(
		{"GIT_NO_LAZY_FETCH": "1", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_ALLOW_PROTOCOL": ""}
	)
	return environment


def git_output(repository: Path, deadline: float, *args: str) -> bytes:
	environment = scanner_environment()
	if args[0] == "ls-files" and (index := os.environ.get("GIT_INDEX_FILE")):
		if not (repository / index).is_file():
			raise EditError("configuration")
		environment["GIT_INDEX_FILE"] = index
	command = ["git", *args]
	operation = current_operation()
	if operation is None:
		code, output, diagnostics = run_process(
			command, root=repository, environment=environment, deadline=deadline, own_tree=True
		)
	else:
		code, output, diagnostics = operation.run_process(
			command,
			root=repository,
			environment=environment,
			timeout_seconds=deadline - time.monotonic(),
			check_execution=False,
		)
	if code or diagnostics:
		raise EditError("configuration")
	return output


def git_configuration(
	repository: Path, deadline: float, *, tip: str | None = None
) -> ScannerConfiguration:
	"""Read both entries in one listing, then use only the selected object IDs."""
	listing = ("ls-files", "--stage", "-z") if tip is None else ("ls-tree", "-z", tip)
	entries = git_output(repository, deadline, *listing, "--", CONFIG, IGNORE)
	files: dict[str, bytes] = {}
	for entry in entries.split(b"\0"):
		if not entry:
			continue
		header, name = entry.decode("ascii").split("\t", 1)
		mode, middle, last = header.split()
		if mode not in {"100644", "100755"} or name not in {CONFIG, IGNORE} or name in files:
			raise EditError("configuration")
		if (tip is None and last != "0") or (tip is not None and middle != "blob"):
			raise EditError("configuration")
		content = git_output(
			repository, deadline, "cat-file", "blob", middle if tip is None else last
		)
		if len(content) > MAX_CONFIG_BYTES:
			raise EditError("limits")
		files[name] = content
	return ScannerConfiguration(files.get(CONFIG), files.get(IGNORE))

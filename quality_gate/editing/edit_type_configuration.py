"""Validate captured typing settings without loading project plugins."""

from __future__ import annotations

import configparser
import json
import tomllib
from pathlib import Path
from typing import Any

from ..core.edit_protocol import EditError
from ..environments.edit_inputs import Configuration


class TypingConfiguration(Configuration):
	"""Validate captured settings as data without loading project plugins."""

	def capture(self, relative: str, *, required: bool = False) -> bytes | None:
		content = super().capture(relative, required=required)
		if content is None:
			return None
		name = Path(relative).name
		try:
			if name in {"uv.lock", "poetry.lock", "Pipfile"} or (
				name.endswith(".toml") and name != "quality-gate.toml"
			):
				tomllib.loads(content.decode("utf-8"))
			elif name == "Pipfile.lock":
				settings = json.loads(
					content.decode("utf-8"),
					object_pairs_hook=self._json_object,
					parse_constant=self._invalid_json_constant,
				)
				if not isinstance(settings, dict):
					raise EditError("configuration")
			elif name in {"mypy.ini", ".mypy.ini", "setup.cfg"}:
				configparser.RawConfigParser().read_string(content.decode("utf-8"))
		except (ValueError, UnicodeError, configparser.Error) as error:
			raise EditError("configuration") from error
		return content

	@staticmethod
	def _json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
		settings = dict(pairs)
		if len(settings) != len(pairs):
			raise EditError("configuration")
		return settings

	@staticmethod
	def _invalid_json_constant(_value: str) -> None:
		raise EditError("configuration")

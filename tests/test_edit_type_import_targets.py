"""Mypy targets must retain coverage of every owned implementation."""

from __future__ import annotations

import pytest

from quality_gate.edit_inputs import SourceFile
from quality_gate.edit_protocol import EditError
from quality_gate.edit_type_imports import _source_module_targets


def test_sibling_stub_and_implementation_do_not_collapse_to_stub_only() -> None:
	sources = [
		SourceFile("app/api.py", b"def value() -> int: return 'bad'\n", ""),
		SourceFile("app/api.pyi", b"def value() -> int: ...\n", ""),
	]

	with pytest.raises(EditError, match="dependencies"):
		_source_module_targets(sources, ("app", "tests"), ())

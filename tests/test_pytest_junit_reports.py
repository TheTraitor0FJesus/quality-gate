from pathlib import Path

import pytest

MAX_SAFE_DETAIL_CHARS = 256


@pytest.mark.parametrize(
	("xml", "category"),
	[
		("<broken secret=private-value", "parse"),
		(
			'<testsuites><testsuite tests="1" failures="0" errors="0" skipped="0"/></testsuites>',
			"validation",
		),
		("<!DOCTYPE testsuites><testsuites/>", "dtd"),
		("x" * (16 * 1024 * 1024 + 1), "size"),
	],
	ids=["malformed", "inconsistent", "dtd", "oversized"],
)
def test_junit_errors_have_safe_actionable_diagnostics(
	tmp_path: Path, xml: str, category: str
) -> None:
	from quality_gate.pytest_ci import _pytest_outcome

	raw = tmp_path / "raw.xml"
	raw.write_text(xml, encoding="utf-8")
	result = _pytest_outcome(0, raw, tmp_path / "public.xml")
	assert result["status"] == "error"
	assert result["reason"] == "junit_unavailable"
	assert result["junit_error"] == category
	assert "private-value" not in result["detail"]
	assert len(result["detail"]) < MAX_SAFE_DETAIL_CHARS


@pytest.mark.parametrize("unreadable", [True, False])
def test_junit_io_failures_identify_read_or_write(tmp_path: Path, unreadable: bool) -> None:
	from quality_gate.pytest_ci import _pytest_outcome

	raw = tmp_path / "raw.xml"
	public = tmp_path / "public.xml"
	if unreadable:
		raw.mkdir()
	else:
		raw.write_text(
			'<testsuite tests="1" failures="0" errors="0" '
			'skipped="0"><testcase name="ok"/></testsuite>'
		)
		public.mkdir()
	result = _pytest_outcome(0, raw, public)
	assert result["status"] == "error"
	assert result["junit_error"] == ("read" if unreadable else "write")


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
@pytest.mark.parametrize("entity", ['"expanded"', 'SYSTEM "file:///unreadable"'])
def test_junit_document_types_are_rejected_before_entity_expansion(
	tmp_path: Path,
	encoding: str,
	entity: str,
) -> None:
	from quality_gate.pytest_ci import _public_report

	raw = tmp_path / "raw.xml"
	raw.write_bytes(
		(
			f"<!DOCTYPE testsuites [<!ENTITY payload {entity}>]>"
			'<testsuites><testsuite name="&payload;"/></testsuites>'
		).encode(encoding)
	)
	public = tmp_path / "public.xml"
	with pytest.raises(ValueError, match="document types are forbidden"):
		_public_report(raw, public)
	assert not public.exists()

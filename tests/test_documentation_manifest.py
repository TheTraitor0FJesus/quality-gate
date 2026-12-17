from __future__ import annotations

import pytest

from quality_gate.core.contracts import ValidationError, parse_manifest


def _manifest(policy_release: str = "v5.2.0") -> str:
	return f'''[quality]
schema = 2
policy_release = "{policy_release}"

[repository]
name = "docs-fixture"
domains = ["repository"]
required_documents = ["README.md"]

[[documentation.surfaces]]
name = "sdk"
discovery = ["python", "tools/public_inventory.py"]
learn = ["docs/learn/**/*.md"]
guides = ["docs/guides/**/*.md"]
quick_starts = ["docs/quick-start.md"]
reference = ["docs/reference/**/*.md"]

[documentation.examples]
paths = ["docs/**/*.md"]
excluded_fences = ["bash", "text", "output", "pseudocode"]

[[documentation.examples.languages]]
name = "py"
fences = ["python", "py"]
command = ["python", "-m", "py_compile", "{{file}}"]
timeout_seconds = 45

[documentation.publication]
inventory = "docs/site-urls.json"
command = ["python", "tools/render_urls.py"]
tag_prefix = "v"
'''


def test_documentation_contract_parses_bounded_integrations() -> None:
	manifest = parse_manifest(_manifest())

	assert manifest.documentation is not None
	assert manifest.documentation.surfaces[0].name == "sdk"
	assert manifest.documentation.examples is not None
	assert manifest.documentation.examples.languages[0].command[-1] == "{file}"
	assert manifest.documentation.publication is not None
	assert manifest.documentation.publication.tag_prefix == "v"


def test_renderer_only_site_needs_no_artificial_public_reference_surface() -> None:
	content = _manifest()
	start = content.index("[[documentation.surfaces]]")
	end = content.index("[documentation.examples]")
	manifest = parse_manifest(content[:start] + content[end:])
	assert manifest.documentation is not None
	assert manifest.documentation.surfaces == ()


def test_documentation_contract_requires_policy_v520() -> None:
	with pytest.raises(ValidationError, match=r"requires policy v5\.2\.0 or newer"):
		parse_manifest(_manifest("v5.1.0"))


def test_documentation_static_checker_must_receive_the_example_file() -> None:
	content = _manifest().replace('"{file}"', '"docs/guide.py"')
	with pytest.raises(ValidationError, match="exactly one \\{file\\} placeholder"):
		parse_manifest(content)

"""Environment-example contract and analysis behavior."""

from __future__ import annotations

from pathlib import Path

from quality_gate.contracts import load_manifest


def _environment_fixture(
	root: Path, *, source: str = 'import os\nTOKEN = os.getenv("TOKEN")\n'
) -> None:
	(root / "app").mkdir(parents=True)
	(root / "README.md").write_text("fixture\n", encoding="utf-8")
	(root / ".env.example").write_text("TOKEN=\n", encoding="utf-8")
	(root / "app/settings.py").write_text(source, encoding="utf-8")
	(root / "quality-gate.toml").write_text(
		'''waivers = []

[quality]
schema = 2
policy_release = "v5.0.1"

[repository]
name = "environment-fixture"
domains = ["repository", "python"]
required_documents = ["quality-gate.toml", "README.md"]

[[python]]
name = "app"
path = "app"
python_version = "3.12"
dependency_inputs = []
test_paths = []
tests_applicable = false
tests_reason = "fixture has no tests"
timeout_seconds = 300

[[python.environment_examples]]
name = "app-config"
example = ".env.example"
sources = ["app/**/*.py"]
''',
		encoding="utf-8",
	)


def test_manifest_loads_environment_example_declaration(tmp_path: Path) -> None:
	_environment_fixture(tmp_path)

	manifest = load_manifest(tmp_path)

	declaration = manifest.python[0].environment_examples[0]
	assert declaration.name == "app-config"
	assert declaration.example == ".env.example"
	assert declaration.sources == ("app/**/*.py",)
	assert declaration.selected_sources == ("app/settings.py",)

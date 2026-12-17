"""Shared source and artifact builders for release controller tests."""

from __future__ import annotations

import hashlib
import os
import subprocess
import zipfile
from pathlib import Path

from quality_gate.core.release_contract import (
	UNIFIED_RELEASE_PLATFORM_TOOL_PATHS,
	UNIFIED_RELEASE_POLICY_FILES,
	release_dependencies,
	release_tools,
	supports_unified_inventory,
)


def make_source(
	root: Path,
	version: str = "2.0.0",
	*,
	policy_release: str | None = None,
) -> None:
	selected_policy_release = policy_release or f"v{version}"
	(root / "AGENTS.md").write_text("contract\n", encoding="utf-8")
	(root / ".release").mkdir()
	(root / ".release" / "version.toml").write_text(f'version = "{version}"\n', encoding="utf-8")
	(root / ".release" / "notes.md").write_text(
		f"""# Quality Gate v{version}

Version: {version}
Impact: MAJOR
Changes: release controller fixture.
Required adaptation: fixture only.

## Interface
fixture

## Integrations
fixture

## Configuration
fixture

## Persisted data
fixture

## Delivery/runtime
fixture
""",
		encoding="utf-8",
	)
	(root / "quality_gate").mkdir()
	(root / "quality_gate" / "__init__.py").write_text(
		f'__version__ = "{version}"\n', encoding="utf-8"
	)
	(root / "pyproject.toml").write_text(
		f'[project]\nname = "quality-gate"\nversion = "{version}"\n',
		encoding="utf-8",
	)
	(root / "quality-gate.toml").write_text(
		f"""[quality]
schema = 2
policy_release = "{selected_policy_release}"

[repository]
name = "quality-gate"
domains = ["repository"]
required_documents = ["AGENTS.md", ".release/version.toml", ".release/notes.md"]
""",
		encoding="utf-8",
	)
	workflow = root / ".github" / "workflows" / "quality.yml"
	workflow.parent.mkdir(parents=True)
	workflow.write_text(
		"""name: Quality Gate
on:
  pull_request:
  push:
    branches: [main]
permissions: read
concurrency:
  group: quality-test
  cancel-in-progress: true
jobs:
  quality-gate:
    name: Quality Gate
    runs-on: ubuntu-latest
    timeout-minutes: 1
""",
		encoding="utf-8",
	)
	environment = os.environ.copy()
	environment["GIT_CONFIG_GLOBAL"] = str(root / "missing-global-config")
	environment["GIT_CONFIG_NOSYSTEM"] = "1"
	for arguments in (
		("init",),
		("config", "user.name", "Quality Gate Test"),
		("config", "user.email", "quality-gate@example.test"),
		("add", "."),
		("commit", "-m", "source"),
	):
		result = subprocess.run(
			["git", *arguments],
			cwd=root,
			env=environment,
			capture_output=True,
			check=False,
			text=True,
		)
		assert result.returncode == 0, result.stderr


def _add_unified_inventory(
	version: str,
	files: list[tuple[str, str, bytes]],
	tools: list[tuple[str, str, str, bytes]],
) -> None:
	if supports_unified_inventory(f"v{version}"):
		files.extend(
			(
				f"{name}-{dependency_version}-py3-none-any.whl",
				"dependency",
				f"dependency:{name}".encode(),
			)
			for name, dependency_version in release_dependencies(version).items()
		)
		files.extend(
			(path, "policy", f"policy:{path}".encode()) for path in UNIFIED_RELEASE_POLICY_FILES
		)
		platform = "linux"
		for name, tool_version in release_tools(version).items():
			if name in {"gitleaks", "biome"}:
				path = UNIFIED_RELEASE_PLATFORM_TOOL_PATHS[platform][name]
			else:
				path = f"{name}-{tool_version}-py3-none-any.whl"
			tools.append((name, tool_version, path, f"tool:{name}".encode()))


def make_artifact(
	root: Path,
	version: str = "2.0.0",
	*,
	valid_wheel: bool = True,
	audit_init_failure: str | None = None,
) -> Path:
	artifact = root / "release"
	artifact.mkdir()
	wheel = artifact / f"quality_gate-{version}-py3-none-any.whl"
	files: list[tuple[str, str, bytes]] = []
	tools: list[tuple[str, str, str, bytes]] = []
	if valid_wheel:
		package = f"quality_gate-{version}.dist-info"
		with zipfile.ZipFile(wheel, "w", compression=zipfile.ZIP_DEFLATED) as archive:
			archive.writestr("quality_gate/__init__.py", f'__version__ = "{version}"\n')
			archive.writestr(
				"quality_gate/cli.py",
				"import sys\nfrom . import __version__\n"
				"def main():\n"
				"    if sys.argv[1:] == ['runtimes', '--json']:\n"
				"        import json, tomllib, pathlib\n"
				"        root = pathlib.Path.cwd()\n"
				"        manifest = tomllib.loads((root / 'quality-gate.toml').read_text())\n"
				"        print(json.dumps(dict(schema=1, engine_version=__version__,\n"
				"            root=str(root), policy=dict(available=True,\n"
				"            release=manifest['quality']['policy_release']),\n"
				"            components=manifest['python'], error=None)))\n"
				"    else: print(__version__, sys.prefix)\n"
				"if __name__ == '__main__': main()\n",
			)
			archive.writestr(
				"quality_gate/_probe.py",
				"import os\n"
				"from pathlib import Path\n"
				"def record(stage, policy_release, root, cache_dir=None):\n"
				"    expected_root = Path(os.environ.get(\n"
				'        "QUALITY_GATE_RELEASE_EXPECT_ROOT", root\n'
				"    ))\n"
				"    if Path(root).resolve() != expected_root.resolve():\n"
				"        raise SystemExit(2)\n"
				"    if cache_dir is not None:\n"
				'        cache_key = "XDG_CACHE_HOME"\n'
				'        expected_cache = Path(os.environ[cache_key]) / "quality-gate"\n'
				"        if Path(cache_dir).resolve() != expected_cache.resolve():\n"
				"            raise SystemExit(2)\n"
				'    marker = os.environ.get("QUALITY_GATE_RELEASE_PROBE")\n'
				"    if marker:\n"
				'        with open(marker, "a", encoding="utf-8") as stream:\n'
				'            stream.write(f"{stage} {policy_release}\\n")\n'
				'    cache_marker = os.environ.get("QUALITY_GATE_RELEASE_CACHE_MARKER")\n'
				'    if stage == "setup" and cache_marker:\n'
				'        cache_key = "XDG_CACHE_HOME"\n'
				'        Path(cache_marker).write_text(os.environ[cache_key], encoding="utf-8")\n'
				'    if os.environ.get("QUALITY_GATE_RELEASE_FAIL_STAGE") == stage:\n'
				'        if stage == "audit": return False\n'
				"        raise SystemExit(1)\n"
				"    return True\n",
			)
			archive.writestr(
				"quality_gate/environments/launcher.py",
				"from .._probe import record\n"
				"def prepare_bootstrap(root, *, policy_release, cache_dir, create_runtimes):\n"
				"    if not create_runtimes:\n"
				"        raise SystemExit(2)\n"
				'    record("setup", policy_release, root, cache_dir)\n',
			)
			runner_source = (
				"import os\n"
				"from pathlib import Path\n"
				"from types import SimpleNamespace\n"
				"from .._probe import record\n"
				"def _component_commands(*args, **kwargs): return []\n"
				"def _audit_result(root, policy_release, stage):\n"
				"    cache_key = 'XDG_CACHE_HOME'\n"
				"    cache_root = Path(os.environ[cache_key]).resolve()\n"
				"    repository = Path(root).resolve()\n"
				"    cache_marker = os.environ.get('QUALITY_GATE_RELEASE_CACHE_MARKER')\n"
				"    if cache_marker:\n"
				"        prepared_cache = Path(cache_marker).read_text(encoding='utf-8')\n"
				"        if Path(prepared_cache).resolve() != cache_root:\n"
				"            raise ValueError('audit cache differs from runtime setup cache')\n"
				"    if cache_root == repository or repository in cache_root.parents:\n"
				"        raise ValueError('audit native cache overlaps the repository')\n"
				"    passed = record(stage, policy_release, root)\n"
				"    results = () if passed else (SimpleNamespace(\n"
				"        check_id='audit.history',\n"
				"        status=SimpleNamespace(value='failed'),\n"
				"        findings=(object(),), omitted_findings=0\n"
				"    ),)\n"
				"    return SimpleNamespace(exit_code=0 if passed else 1, results=results)\n"
				"def bootstrap_audit(root, *, policy_release):\n"
				'    print("release artifact audit diagnostic", flush=True)\n'
				'    return _audit_result(root, policy_release, "audit")\n'
				"def bootstrap_product_audit(root, *, policy_release):\n"
				'    return _audit_result(root, policy_release, "product-audit")\n'
			)
			if audit_init_failure == "import":
				runner_source = "raise ImportError('private audit initialization marker')\n"
			elif audit_init_failure == "patch":
				runner_source = "from types import SimpleNamespace\n"
			elif audit_init_failure is not None:
				raise ValueError(f"unknown audit initialization failure: {audit_init_failure}")
			archive.writestr("quality_gate/execution/runner.py", runner_source)
			archive.writestr("quality_gate/execution/runner_python_tools.py", runner_source)
			for subsystem in ("execution", "environments", "core"):
				archive.writestr(f"quality_gate/{subsystem}/__init__.py", "")
			for module_name in (
				"release_audit.py",
				"release_diagnostics.py",
				"release_static_diagnostics.py",
				"core/output_redaction.py",
			):
				archive.write(
					Path(__file__).parents[1] / "quality_gate" / module_name,
					f"quality_gate/{module_name}",
				)
			archive.writestr(
				"quality_gate/pytest_ci.py",
				"import argparse\n"
				"import os, tomllib\n"
				"from pathlib import Path\n"
				"from ._probe import record\n"
				"parser = argparse.ArgumentParser()\n"
				"parser.add_argument('--root')\n"
				"parser.add_argument('--source-sha')\n"
				"parser.add_argument('--policy-release')\n"
				"parser.add_argument('--output')\n"
				"args = parser.parse_args()\n"
				"if len(args.source_sha) != 40: raise SystemExit(2)\n"
				"source = Path(args.root) / 'quality-gate.toml'\n"
				"pin = tomllib.loads(source.read_text())['quality']['policy_release']\n"
				"cache = Path(os.environ['XDG_CACHE_HOME']) / 'quality-gate/releases'\n"
				"with (cache / pin / 'release.toml').open('rb') as policy:\n"
				"    assert tomllib.load(policy)['release']['version'] == pin\n"
				"record('pytest', args.policy_release, args.root)\n",
			)
			archive.writestr(
				f"{package}/METADATA",
				f"Metadata-Version: 2.1\nName: quality-gate\nVersion: {version}\n",
			)
			archive.writestr(
				f"{package}/WHEEL",
				"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
			)
			archive.writestr(f"{package}/RECORD", "")
	else:
		wheel.write_bytes(b"not a wheel")
	files.append((wheel.name, "artifact", wheel.read_bytes()))
	_add_unified_inventory(version, files, tools)
	manifest = ["[release]", f'version = "v{version}"', ""]
	for path, kind, content in files:
		file_path = artifact / path
		file_path.parent.mkdir(parents=True, exist_ok=True)
		file_path.write_bytes(content)
		manifest.extend(
			[
				"[[release.files]]",
				f'path = "{path}"',
				f'sha256 = "{hashlib.sha256(content).hexdigest()}"',
				f'kind = "{kind}"',
				"",
			]
		)
	for name, tool_version, path, content in tools:
		file_path = artifact / path
		file_path.parent.mkdir(parents=True, exist_ok=True)
		file_path.write_bytes(content)
		manifest.extend(
			[
				"[[release.tools]]",
				f'name = "{name}"',
				f'version = "{tool_version}"',
				f'path = "{path}"',
				f'sha256 = "{hashlib.sha256(content).hexdigest()}"',
				"",
			]
		)
	(artifact / "release.toml").write_text("\n".join(manifest), encoding="utf-8")
	return artifact

"""Exercise the standalone Linux bootstrap without an engine or a checkout on PATH."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

UNCHECKED = 2


@pytest.mark.parametrize(
	"host",
	["sys.platform = 'win32'", "sys.platform = 'darwin'", "platform.machine = lambda: 'aarch64'"],
)
def test_cli_rejects_unsupported_host_before_loading_backends(host: str) -> None:
	result = subprocess.run(
		[
			sys.executable,
			"-c",
			f"import sys, runpy, platform; {host}; "
			"runpy.run_module('quality_gate', run_name='__main__')",
			"--help",
		],
		capture_output=True,
		text=True,
		check=False,
	)
	assert result.returncode != 0
	assert "requires Linux" in result.stderr
	assert "Traceback" not in result.stderr


def test_bootstrap_installs_isolated_launcher(tmp_path: Path) -> None:
	home = tmp_path / "clean home"
	home.mkdir()
	archive = home / "bootstrap.pyz"
	build = Path(__file__).parents[1] / "scripts" / "build_bootstrap.py"
	subprocess.run([sys.executable, "-I", str(build), str(archive)], check=True)
	launcher = home / ".local/bin/quality-gate"
	environment = {"HOME": str(home), "PATH": f"{launcher.parent}:{os.defpath}"}
	environment["PATH"] += os.pathsep + str(Path(sys.executable).parent)
	environment["PYTHONPATH"] = str(home)
	(home / "quality_gate.py").write_text("raise RuntimeError('shadow')", encoding="utf-8")
	for _ in range(2):
		subprocess.run([sys.executable, "-I", str(archive)], cwd=home, env=environment, check=True)
		result = subprocess.run(
			["quality-gate", "install", "--help"],
			cwd=home,
			env=environment,
			capture_output=True,
			text=True,
			check=True,
		)
		assert "--version" in result.stdout
	event = "00888888-0000-4000-8000-000000000000"
	expired = json.dumps(
		{
			"schema": 2,
			"mode": "background",
			"event_id": event,
			"cancel_path": str(home / "cancel"),
			"root": str(home),
			"files": [],
			"deadline_unix_ms": 1,
		}
	).encode()
	response = subprocess.run(
		[str(launcher), "edit-types"],
		input=expired,
		cwd=home,
		env=environment,
		capture_output=True,
		check=False,
		timeout=5,
	)
	assert response.returncode == UNCHECKED
	output = json.loads(response.stdout)
	assert (output["schema"], output["event_id"], output["reason"]) == (2, event, "deadline")
	preview = subprocess.run(
		[str(launcher), "sync", "--cache-dir", str(home / "cache"), "--prune"],
		cwd=home,
		env=environment,
		capture_output=True,
		check=True,
	)
	assert b"prune preview:" in preview.stdout
	loop = home / "loop"
	loop.symlink_to(loop)
	for root in (loop, home / "missing"):
		failure = subprocess.run(
			[str(launcher), "--root", str(root), "runtimes", "--json"],
			cwd=home,
			env=environment,
			capture_output=True,
			check=False,
		)
		assert failure.returncode == UNCHECKED
		assert json.loads(failure.stdout)["error"]["reason_code"] == "root_not_found"
	launcher.unlink()
	launcher.symlink_to(home / "quality_gate.py")
	denied = subprocess.run(
		[sys.executable, "-I", str(archive)],
		cwd=home,
		env=environment,
		capture_output=True,
		check=False,
	)
	assert denied.returncode == UNCHECKED
	assert b"unsafe" in denied.stderr
	assert launcher.is_symlink()


def test_exact_release_requires_retained_publication(monkeypatch: pytest.MonkeyPatch) -> None:
	import io
	import urllib.request

	from quality_gate import install

	monkeypatch.setattr(sys, "argv", ["quality-gate", "install", "--version", "v5.2.0"])
	metadata = b'{"id":42,"tag_name":"v5.2.0","draft":false,"prerelease":false,"immutable":true}'
	monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(metadata))
	with pytest.raises(ValueError, match="receipt"):
		install.dispatch()


@pytest.mark.parametrize(
	("command", "reason"),
	[
		("runtimes", "inspection_failed"),
		("edit-check", "release"),
		("edit-check", "unsafe_path"),
		("edit-check", "manifest"),
		("edit-check", "limits"),
	],
)
def test_launcher_failure_keeps_machine_output(
	reason: str,
	tmp_path: Path,
	command: str,
	monkeypatch: pytest.MonkeyPatch,
	capsys: pytest.CaptureFixture[str],
) -> None:
	import io

	from quality_gate import install

	monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "empty"))
	path = tmp_path / "quality-gate.toml"
	if reason == "unsafe_path":
		path.symlink_to(tmp_path / "absent")
	elif reason == "limits":
		path.write_bytes(b" " * 300000)
	elif reason == "manifest":
		path.write_bytes(b"[")
	else:
		path.write_text(
			'[quality]\nschema=2\npolicy_release="v5.2.0"\n[repository]\n'
			'name="sample"\ndomains=["repository"]\nrequired_documents=["README.md"]\n',
			encoding="utf-8",
		)
	args = ["quality-gate", "--root", str(tmp_path), command]
	if command == "runtimes":
		args.append("--json")
	else:
		monkeypatch.setattr(
			sys,
			"stdin",
			io.TextIOWrapper(
				io.BytesIO(
					json.dumps(
						{
							"schema": 1,
							"root": str(tmp_path),
							"files": [],
							"deadline_unix_ms": int(time.time() * 1000) + 5000,
						}
					).encode()
				)
			),
		)
	monkeypatch.setattr(sys, "argv", args)
	assert install.dispatch() == UNCHECKED
	output = json.loads(capsys.readouterr().out)
	assert output["schema"] == 1
	if command == "runtimes":
		assert output["error"]["reason_code"] == reason
	else:
		assert output["status"] == "unchecked"
		assert output["reason"] == reason
	assert not (tmp_path / "empty").exists()


def test_staged_identity_differs_only_for_effective_inputs(tmp_path: Path) -> None:
	from quality_gate.install_diagnostics import mismatch

	subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
	(tmp_path / "src").mkdir()
	(tmp_path / "tests").mkdir()
	manifest = tmp_path / "quality-gate.toml"
	manifest.write_text(
		"""[quality]
schema = 2
policy_release = "v5.2.0"
[repository]
name = "sample"
domains = ["repository", "python"]
required_documents = ["README.md"]
[[python]]
name = "sample"
path = "src"
python_version = "3.12"
dependency_inputs = ["requirements.txt"]
test_paths = ["tests"]
tests_applicable = true
""",
		encoding="utf-8",
	)
	requirements = tmp_path / "requirements.txt"
	requirements.write_text("# staged\n", encoding="utf-8")
	subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
	(tmp_path / "README.md").write_text("unrelated", encoding="utf-8")
	assert not mismatch(tmp_path)
	requirements.write_text("# working\n", encoding="utf-8")
	assert mismatch(tmp_path) == "sample: requirements.txt"
	requirements.unlink()
	assert (
		mismatch(tmp_path)
		== "sample: working-tree dependency input is unavailable: requirements.txt"
	)
	subprocess.run(["git", "add", "-u"], cwd=tmp_path, check=True)
	assert not mismatch(tmp_path)
	requirements.write_text("# restored only in worktree\n", encoding="utf-8")
	assert mismatch(tmp_path) == "sample: staged dependency input is unavailable: requirements.txt"
	manifest.unlink()
	assert mismatch(tmp_path) == "working-tree quality-gate.toml missing or invalid"
	manifest.write_text("invalid", encoding="utf-8")
	assert mismatch(tmp_path) == "working-tree quality-gate.toml missing or invalid"
	manifest.write_bytes(
		subprocess.check_output(["git", "show", ":quality-gate.toml"], cwd=tmp_path)
	)
	manifest.write_text(manifest.read_text().replace("v5.2.0", "v5.1.0"), encoding="utf-8")
	assert mismatch(tmp_path) == "quality.policy_release (v5.2.0 vs v5.1.0)"


def _publication(archive: Path, monkeypatch: pytest.MonkeyPatch, damage: str = "") -> None:
	import hashlib
	import io
	import tomllib
	import urllib.request

	from quality_gate.install_release import API, PROVIDER
	from quality_gate.publishing.publication_flow_support import RECEIPT_MARKER

	digest = hashlib.sha256(archive.read_bytes()).hexdigest()
	config = b"""schema = 1
workflow = ".github/workflows/release.yml"
[[producers]]
name = "linux"
job = "Build linux"
checks = ["Verify package"]
deliverables = ["quality-gate-v{version}-Linux.zip"]
"""
	sha = "a" * 40
	tag = "v5.2.0"
	name = f"quality-gate-{tag}-Linux.zip"
	url = f"https://github.com/{PROVIDER}/releases/download/{tag}/{name}"
	receipt = {
		"schema": 1,
		"candidate": {
			"version": "5.2.0",
			"repository": PROVIDER,
			"provider_repository": PROVIDER,
			"source_sha": sha,
			"provider_sha": sha,
			"config": tomllib.loads(config.decode()),
		},
		"verification": {
			"provider_sha": sha,
			"run_id": 0 if damage == "run" else 1,
			"producers": [
				{
					"producer": "other" if damage == "producer" else "linux",
					"artifact_attempt": 2 if damage in {"attempt", "future"} else 1,
					"artifact_id": 2,
					"attempt": 2 if damage == "future" else 1,
					"job_id": 3,
					"latest_attempt": 1,
					"digest": "a" * 64,
				}
			],
		},
		"deliverables": [{"kind": "archive", "name": name, "sha256": digest}],
	}
	metadata = {
		"id": 1,
		"immutable": True,
		"tag_name": tag,
		"draft": False,
		"prerelease": False,
		"body": RECEIPT_MARKER + json.dumps(receipt) + "-->\n",
		"assets": [
			{
				"name": name,
				"browser_download_url": url if damage != "platform" else url + ".exe",
				"digest": "sha256:" + ("c" * 64 if damage == "digest" else digest),
			}
		],
	}
	raw = f"https://raw.githubusercontent.com/{PROVIDER}/{sha}/.release"
	responses = {
		f"{API}/releases/latest": json.dumps(metadata).encode(),
		f"{API}/releases/tags/{tag}": json.dumps(metadata).encode(),
		f"{API}/commits/{tag}": json.dumps(
			{"sha": "d" * 40 if damage == "source" else sha}
		).encode(),
		f"{raw}/version.toml": b'version = "5.2.0"',
		f"{raw}/publisher.toml": config,
		url: archive.read_bytes(),
	}
	monkeypatch.setattr(
		urllib.request, "urlopen", lambda address, **kw: io.BytesIO(responses[address])
	)


def test_repeat_install_reuses_engine_and_sync_reselects_release(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
	import zipfile

	from release_test_support import make_artifact

	from quality_gate import install
	from quality_gate.environments.distribution import PolicyCache

	monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
	monkeypatch.chdir(tmp_path)
	cache = PolicyCache()
	artifact = make_artifact(tmp_path, "5.2.0")
	archive = tmp_path / "release.zip"
	with zipfile.ZipFile(archive, "w") as bundle:
		bundle.comment = b"a" * 40
		for member in artifact.rglob("*"):
			if member.is_file():
				bundle.write(member, member.relative_to(artifact))
	_publication(archive, monkeypatch)

	def launch(*args: str) -> None:
		monkeypatch.setattr(sys, "argv", ["quality-gate", *args])
		assert install.dispatch() == 0

	cache.sync(archive)
	launch("install")
	(tmp_path / "quality-gate.toml").write_text(
		'[quality]\npolicy_release="v5.2.0"\n', encoding="utf-8"
	)
	launch("format", "example.py")
	version, prefix = capfd.readouterr().out.splitlines()[-1].split(" ", 1)
	assert version == "5.2.0"
	assert (Path(prefix) / "bin/python").is_file()
	launch("install", "--version", "v5.2.0")
	old = tmp_path / "old"
	old.mkdir()
	cache.sync(make_artifact(old, "5.1.0"))
	launch("sync", "--source", str(archive))
	launch("sync", "--rollback")
	assert "policy release selected: v5.1.0" in capfd.readouterr().out
	launch("format", "example.py")
	assert capfd.readouterr().out.strip() == f"5.2.0 {prefix}"

	with (tmp_path / "quality-gate.toml").open("a", encoding="utf-8") as stream:
		stream.write('[[python]]\nname="sample"\n')
	(cache.releases / "v5.2.0/gitleaks").chmod(0o644)
	monkeypatch.setattr(sys, "argv", ["quality-gate", "runtimes", "--json"])
	assert install.dispatch() == UNCHECKED
	result = json.loads(capfd.readouterr().out)
	assert result["components"][0]["name"] == "sample"
	assert result["policy"]["available"] is False
	assert result["policy"]["reason_code"] == "release_unavailable"


@pytest.mark.parametrize(
	"damage", ["run", "attempt", "future", "digest", "source", "producer", "platform", "archive"]
)
def test_publication_must_match_before_execution(
	tmp_path: Path,
	damage: str,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	import zipfile

	from quality_gate.ci.ci_release import CiReleaseError
	from quality_gate.install_release import resolve

	archive = tmp_path / "asset.zip"
	with zipfile.ZipFile(archive, "w") as bundle:
		bundle.comment = b"b" * 40
		bundle.writestr("release.toml", '[release]\nversion = "v5.2.0"\n')
	_publication(archive, monkeypatch, damage)
	expected = {
		"run": "run ID",
		"attempt": "producer attempt",
		"future": "producer attempt",
		"digest": "asset digest",
		"source": "tag source",
		"producer": "producer verification",
		"platform": "expected archive",
		"archive": "archive source",
	}
	with pytest.raises((CiReleaseError, ValueError), match=expected[damage]):
		resolve(None).extract(tmp_path)
	assert not (tmp_path / "release").exists()

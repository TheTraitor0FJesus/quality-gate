from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from quality_gate.checks.secrets import (
	secret_audit_result,
	secret_candidate_result,
	secret_history_result,
)
from quality_gate.core.contracts import Manifest, Status, Verdict, fingerprint_secret, load_manifest
from quality_gate.core.reporting import render

FIXTURES = Path(__file__).parent / "fixtures"


def _prepared(tmp_path: Path, scanner: Path) -> SimpleNamespace:
	return SimpleNamespace(
		policy_root=tmp_path / "release",
		release_manifest=SimpleNamespace(
			tools=(SimpleNamespace(name="gitleaks", path=scanner.name),)
		),
	)


def _manifest(tmp_path: Path, waiver: str = "") -> Manifest:
	waiver_root = "" if waiver else "waivers = []\n"
	value = f"""{waiver_root}

[quality]
schema = 2
policy_release = "v2.0.0"

[repository]
name = "fixture"
domains = ["repository"]
required_documents = ["AGENTS.md"]

[repository.limits]
max_blob_size_mib = 5

[repository.defaults]
command_timeout_seconds = 120
test_timeout_seconds = 300
gate_timeout_seconds = 600
{waiver}"""
	path = tmp_path / "quality-gate.toml"
	path.write_text(value, encoding="utf-8")
	return load_manifest(tmp_path)


def _scanner(tmp_path: Path) -> Path:
	scanner = tmp_path / "gitleaks"
	scanner.write_bytes(b"scanner")
	return scanner


def _run_fake_scanner(report: list[dict[str, object]]) -> tuple[int, bytes]:
	return 1, json.dumps(report).encode()


def test_candidate_finding_exposes_only_location_and_fingerprint(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	secret = "synthetic-github-token-value"
	report = [
		{
			"File": "config.env",
			"StartLine": 4,
			"Secret": secret,
			"Description": "credential rule",
		}
	]
	scanner = _scanner(tmp_path)
	release = tmp_path / "release"
	release.mkdir()
	(release / scanner.name).write_bytes(scanner.read_bytes())
	prepared = _prepared(tmp_path, scanner)
	prepared.policy_root = release
	monkeypatch.setattr(
		"quality_gate.checks.secrets._run_scanner",
		lambda *args, **kwargs: _run_fake_scanner(report),
	)
	result = secret_candidate_result(tmp_path, _manifest(tmp_path), prepared)

	assert result.status.value == "failed"
	assert "config.env:4" in result.findings[0].path + result.findings[0].message
	assert fingerprint_secret(secret) in result.findings[0].message
	assert secret not in result.findings[0].message
	assert "credential rule" not in result.findings[0].message
	assert secret not in render(Verdict((result,)), verbose=True)


def test_exact_fingerprint_waiver_applies_to_one_candidate_finding(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	reviewed_secret = "fixture-secret-value"
	unreviewed_secret = "different-fixture-secret"
	report = [
		{"File": "fixtures/example.txt", "StartLine": 1, "Secret": reviewed_secret},
		{"File": "fixtures/example.txt", "StartLine": 1, "Secret": unreviewed_secret},
	]
	scanner = _scanner(tmp_path)
	release = tmp_path / "release"
	release.mkdir()
	(release / scanner.name).write_bytes(scanner.read_bytes())
	prepared = _prepared(tmp_path, scanner)
	prepared.policy_root = release
	waiver = f"""
[[waivers]]
kind = "secret"
check_id = "secrets.candidate"
target = "fixtures/example.txt:1"
reason = "synthetic fixture"
approved_by = "Human Reviewer"
reviewed_on = "2026-08-01"
expires_on = "2099-12-31"
fingerprint = "{fingerprint_secret(reviewed_secret)}"
"""

	monkeypatch.setattr(
		"quality_gate.checks.secrets._run_scanner",
		lambda *args, **kwargs: _run_fake_scanner(report),
	)
	result = secret_candidate_result(tmp_path, _manifest(tmp_path, waiver), prepared)

	unreviewed_fingerprint = fingerprint_secret(unreviewed_secret)
	reviewed_fingerprint = fingerprint_secret(reviewed_secret)
	assert result.status is Status.FAILED
	assert len(result.findings) == 1
	assert result.findings[0].path == "fixtures/example.txt:1"
	assert result.findings[0].message == f"secret detected (fingerprint: {unreviewed_fingerprint})"
	for verbose in (False, True):
		output = render(Verdict((result,)), verbose=verbose)
		assert unreviewed_fingerprint in output
		assert reviewed_fingerprint not in output
		assert reviewed_secret not in output
		assert unreviewed_secret not in output


def test_exact_fingerprint_waiver_waives_matching_candidate(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	secret = "fixture-secret-value"
	report = [{"File": "fixtures/example.txt", "StartLine": 1, "Secret": secret}]
	scanner = _scanner(tmp_path)
	release = tmp_path / "release"
	release.mkdir()
	(release / scanner.name).write_bytes(scanner.read_bytes())
	prepared = _prepared(tmp_path, scanner)
	prepared.policy_root = release
	waiver = f"""
[[waivers]]
kind = "secret"
check_id = "secrets.candidate"
target = "fixtures/example.txt:1"
reason = "synthetic fixture"
approved_by = "Human Reviewer"
reviewed_on = "2026-08-01"
expires_on = "2099-12-31"
fingerprint = "{fingerprint_secret(secret)}"
"""

	monkeypatch.setattr(
		"quality_gate.checks.secrets._run_scanner",
		lambda *args, **kwargs: _run_fake_scanner(report),
	)
	result = secret_candidate_result(tmp_path, _manifest(tmp_path, waiver), prepared)

	assert result.status is Status.WAIVED
	assert result.findings == ()
	for verbose in (False, True):
		assert secret not in render(Verdict((result,)), verbose=verbose)


def test_missing_scanner_is_unchecked(tmp_path: Path) -> None:
	prepared = SimpleNamespace(
		policy_root=tmp_path / "release",
		release_manifest=SimpleNamespace(tools=()),
	)
	result = secret_candidate_result(tmp_path, _manifest(tmp_path), prepared)

	assert result.status.value == "unchecked"


def test_history_requires_an_unambiguous_base(tmp_path: Path) -> None:
	prepared = SimpleNamespace(
		policy_root=tmp_path / "release",
		release_manifest=SimpleNamespace(tools=()),
	)
	result = secret_history_result(tmp_path, _manifest(tmp_path), prepared, base="missing")

	assert result.status.value == "unchecked"
	assert result.check_id == "secrets.history"
	assert result.summary == "base-to-head history is unavailable or ambiguous"


def test_history_finding_contains_commit_location_without_secret(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	from cli_feature_support72 import _git

	assert _git(tmp_path, "init").returncode == 0
	secret = "history-secret-value"
	report = [
		{
			"File": "config.env",
			"StartLine": 2,
			"Commit": "a" * 40,
			"Secret": secret,
		}
	]
	scanner = _scanner(tmp_path)
	release = tmp_path / "release"
	release.mkdir()
	(release / scanner.name).write_bytes(scanner.read_bytes())
	prepared = _prepared(tmp_path, scanner)
	prepared.policy_root = release
	monkeypatch.setattr(
		"quality_gate.checks.secrets._resolve_commit",
		lambda *args: "b" * 40,
	)
	monkeypatch.setattr(
		"quality_gate.checks.secrets._run_scanner",
		lambda *args, **kwargs: _run_fake_scanner(report),
	)

	result = secret_history_result(
		tmp_path,
		_manifest(tmp_path),
		prepared,
		base="origin/main",
		head="HEAD",
	)

	assert result.status is Status.FAILED
	assert result.findings[0].path == f"{'a' * 40}:config.env:2"
	assert secret not in result.findings[0].message


def test_malformed_scanner_report_is_unchecked(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	scanner = _scanner(tmp_path)
	release = tmp_path / "release"
	release.mkdir()
	(release / scanner.name).write_bytes(scanner.read_bytes())
	prepared = _prepared(tmp_path, scanner)
	prepared.policy_root = release

	def write_invalid_report(*args: object, **kwargs: object) -> tuple[int, bytes]:
		return 1, b"not json"

	monkeypatch.setattr("quality_gate.checks.secrets._run_scanner", write_invalid_report)
	result = secret_candidate_result(tmp_path, _manifest(tmp_path), prepared)

	assert result.status is Status.UNCHECKED


def test_audit_finding_uses_commit_location_and_hash(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	from cli_feature_support72 import _git

	assert _git(tmp_path, "init").returncode == 0
	secret = "audit-synthetic-credential-value"
	commit = "a" * 40
	report = [
		{
			"File": "config.env",
			"StartLine": 7,
			"Commit": commit,
			"Secret": secret,
			"Description": secret,
		}
	]
	scanner = _scanner(tmp_path)
	release = tmp_path / "release"
	release.mkdir()
	(release / scanner.name).write_bytes(scanner.read_bytes())
	prepared = _prepared(tmp_path, scanner)
	monkeypatch.setattr("quality_gate.checks.secrets._is_shallow", lambda *args: False)

	def run_scanner(command: list[str], *args: object, **kwargs: object) -> tuple[int, bytes]:
		assert command[1] == "git"
		assert (
			command[command.index("--log-opts") + 1]
			== "--root -m --no-ext-diff --no-textconv --all"
		)
		return _run_fake_scanner(report)

	monkeypatch.setattr("quality_gate.checks.secrets._run_scanner", run_scanner)
	result = secret_audit_result(tmp_path, _manifest(tmp_path), prepared)

	assert result.check_id == "secrets.audit"
	assert result.status is Status.FAILED
	assert len(result.findings) == 1
	finding = result.findings[0]
	assert finding.path == f"{commit}:config.env:7"
	fingerprint = hashlib.sha256(secret.encode("utf-8")).hexdigest()
	assert finding.message == f"secret detected (fingerprint: {fingerprint})"
	assert secret not in str(finding)
	for verbose in (False, True):
		output = render(Verdict((result,)), verbose=verbose)
		assert finding.path in output
		assert fingerprint in output
		assert secret not in output


def test_audit_requires_complete_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
	monkeypatch.setattr("quality_gate.checks.secrets._is_shallow", lambda *args: True)
	result = secret_audit_result(
		tmp_path,
		_manifest(tmp_path),
		SimpleNamespace(
			policy_root=tmp_path / "release",
			release_manifest=SimpleNamespace(tools=()),
		),
	)

	assert result.check_id == "secrets.audit"
	assert result.status is Status.UNCHECKED
	assert result.summary == "complete Git history is unavailable"


def _merge_history(tmp_path: Path) -> tuple[str, str, str]:
	from cli_feature_support72 import _git

	def git(*args: str) -> str:
		result = _git(tmp_path, "-c", "user.name=Test", "-c", "user.email=t@example.org", *args)
		assert result.returncode == 0, result.stderr
		return result.stdout.strip()

	git("init")
	git("commit", "--allow-empty", "-m", "root")
	base = git("rev-parse", "HEAD")
	git("checkout", "-b", "side")
	git("commit", "--allow-empty", "-m", "side")
	git("checkout", "--detach", base)
	git("commit", "--allow-empty", "-m", "main")
	git("merge", "--no-commit", "side")
	secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"[:36]
	(tmp_path / "key.txt").write_text(f"access={secret}\n", encoding="utf-8")
	git("add", "key.txt")
	git("commit", "-m", "resolve")
	merge = git("rev-parse", "HEAD")
	git("rm", "key.txt")
	git("commit", "-m", "remove")
	return base, merge, secret


def test_merge_resolution_removed_before_tip_is_scanned_in_range_and_audit(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	from cli_feature_support72 import REPOSITORY, _git

	from quality_gate.environments.launcher import prepare_policy

	prepared = prepare_policy(REPOSITORY, load_manifest(REPOSITORY))
	manifest = _manifest(tmp_path)
	base, merge, secret = _merge_history(tmp_path)
	ignore = tmp_path / ".gitleaksignore"
	ignore.write_text(f"{merge}:key.txt:github-pat:1\n", encoding="utf-8")
	index = tmp_path / ".git/index"
	candidate = tmp_path / "snapshot"
	candidate.mkdir()
	monkeypatch.setenv("GITLEAKS_CONFIG", str(tmp_path / "missing.toml"))
	monkeypatch.setenv("GITLEAKS_CONFIG_TOML", "[invalid")
	before = index.read_bytes(), ignore.read_bytes()
	for result in (
		secret_history_result(tmp_path, manifest, prepared, base=base, candidate=candidate),
		secret_audit_result(tmp_path, manifest, prepared),
	):
		assert result.status is Status.FAILED, result
		assert merge in str(result.findings) and secret not in str(result.findings)
	assert (index.read_bytes(), ignore.read_bytes()) == before
	alternate = tmp_path / ".git/alternate-index"
	alternate.write_bytes(index.read_bytes())
	assert _git(tmp_path, "add", ".gitleaksignore").returncode == 0
	ignore.unlink()
	assert secret_audit_result(tmp_path, manifest, prepared).status is Status.PASSED
	with monkeypatch.context() as environment:
		environment.setenv("GIT_INDEX_FILE", str(alternate))
		assert secret_audit_result(tmp_path, manifest, prepared).status is Status.FAILED
		environment.setenv("GIT_INDEX_FILE", str(tmp_path / ".git/missing-index"))
		unavailable = secret_audit_result(tmp_path, manifest, prepared)
		assert unavailable.status is Status.UNCHECKED
		assert "configuration" in unavailable.summary
	(candidate / ".gitleaks.toml").write_text(
		'[[rules]]\nid = "fixture"\nregex = "access=ghp_[A-Za-z0-9]+"\n', encoding="utf-8"
	)
	result = secret_audit_result(tmp_path, manifest, prepared, candidate=candidate)
	assert result.status is Status.FAILED
	assert result.findings[0].path == f"{merge}:key.txt:1"
	assert fingerprint_secret(f"access={secret}") in result.findings[0].message
	(tmp_path / ".git/shallow").write_text(f"{base}\n", encoding="ascii")
	result = secret_history_result(tmp_path, manifest, prepared, base=base)
	assert result.status is Status.UNCHECKED
	assert result.summary == "base-to-head history is unavailable or ambiguous"

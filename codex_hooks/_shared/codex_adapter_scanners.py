"""codex hook adapter codex_adapter_scanners."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path
from time import monotonic
from typing import Any

from .codex_hook_adapter_common import (
	BUILTIN_SECRET_PATTERNS,
	CODEX_GIT_CONFIG,
	POST_EDIT_BUDGET_SECONDS,
	POST_EDIT_FAST_RUFF_TIMEOUT_SECONDS,
	POST_EDIT_HEAVY_SECURITY,
	RUFF_CONFIG,
	SCANNABLE_EXTENSIONS,
	as_text,
	changed_paths,
	emit_json,
)


def run_semgrep(file_path: Path) -> list[dict[str, Any]]:
	semgrep_bin = shutil.which("semgrep")
	if not semgrep_bin:
		return [
			{
				"severity": "LOW",
				"tool": "HOOK",
				"line": "-",
				"message": (
					"semgrep not installed - SAST scan skipped. Install: pip install semgrep"
				),
				"check_id": "setup",
			}
		]
	try:
		result = subprocess.run(
			[
				semgrep_bin,
				"--config=p/default",
				"--json",
				"--quiet",
				str(file_path),
			],
			capture_output=True,
			text=True,
			encoding="utf-8",
			errors="replace",
			timeout=90,
		)
	except subprocess.TimeoutExpired:
		return [
			{
				"severity": "LOW",
				"tool": "HOOK",
				"line": "-",
				"message": "semgrep timed out after 90s - SAST scan skipped.",
				"check_id": "timeout",
			}
		]
	findings: list[dict[str, Any]] = []
	try:
		data = json.loads(as_text(result.stdout))
		for item in data.get("results", []):
			extra = item.get("extra", {})
			severity = str(extra.get("severity", "WARNING")).upper()
			if severity == "WARNING":
				severity = "MEDIUM"
			findings.append(
				{
					"severity": severity,
					"tool": "SAST",
					"line": item.get("start", {}).get("line", "?"),
					"message": str(extra.get("message", "")).split("\n")[0],
					"check_id": item.get("check_id", ""),
				}
			)
	except Exception:
		if result.returncode != 0:
			detail = (
				(as_text(result.stderr) or as_text(result.stdout) or "unknown error")
				.strip()
				.splitlines()[0]
			)
			return [
				{
					"severity": "LOW",
					"tool": "HOOK",
					"line": "-",
					"message": f"semgrep failed - SAST scan skipped. {detail}",
					"check_id": "runtime",
				}
			]
	return findings


def run_detect_secrets(file_path: Path) -> list[dict[str, Any]]:
	if find_spec("detect_secrets") is None:
		return [
			{
				"severity": "LOW",
				"tool": "HOOK",
				"line": "-",
				"message": (
					"detect-secrets not installed - secret scan skipped. "
					"Install: pip install detect-secrets"
				),
				"check_id": "setup",
			}
		]
	try:
		result = subprocess.run(
			[sys.executable, "-m", "detect_secrets", "scan", file_path.name],
			cwd=str(file_path.parent),
			capture_output=True,
			text=True,
			encoding="utf-8",
			errors="replace",
			timeout=15,
		)
	except subprocess.TimeoutExpired:
		return [
			{
				"severity": "LOW",
				"tool": "HOOK",
				"line": "-",
				"message": "detect-secrets timed out after 15s - secret scan skipped.",
				"check_id": "timeout",
			}
		]
	tool_error = {
		"severity": "LOW",
		"tool": "HOOK",
		"line": "-",
		"message": "Optional scanner failed or returned an invalid report.",
		"check_id": "runtime",
	}
	findings: list[dict[str, Any]] = []
	try:
		data = json.loads(as_text(result.stdout))
		for _filename, secrets in data["results"].items():
			for secret in secrets:
				findings.append(
					{
						"severity": "CRITICAL",
						"tool": "SECRET",
						"line": secret.get("line_number", "?"),
						"message": f"Secret detected: {secret.get('type', 'unknown secret')}",
						"check_id": secret.get("type", "secret"),
					}
				)
	except (ValueError, TypeError, KeyError, AttributeError):
		findings.append(tool_error)
		return findings
	if result.returncode != 0:
		findings.append(tool_error)
	return findings


def run_builtin_secret_scan(file_path: Path) -> list[dict[str, Any]]:
	try:
		content = file_path.read_text(encoding="utf-8", errors="ignore")
	except OSError:
		return []
	findings: list[dict[str, Any]] = []
	for line_number, line in enumerate(content.splitlines(), start=1):
		for name, pattern in BUILTIN_SECRET_PATTERNS:
			if pattern.search(line):
				findings.append(
					{
						"severity": "CRITICAL",
						"tool": "SECRET",
						"line": line_number,
						"message": f"Secret detected: {name}",
						"check_id": name,
					}
				)
	return findings


def git_env() -> dict[str, str]:
	env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
	if not env.get("GIT_CONFIG_GLOBAL") and CODEX_GIT_CONFIG.exists():
		env["GIT_CONFIG_GLOBAL"] = str(CODEX_GIT_CONFIG)
	return env


def scan_security(path: Path, *, heavy: bool = False) -> tuple[bool, str | None]:
	if not path.exists() or not path.is_file():
		return False, None
	extension_key = path.suffix.lower() if path.suffix else path.name.lower()
	if extension_key not in SCANNABLE_EXTENSIONS:
		return False, None
	findings = run_builtin_secret_scan(path)
	if heavy:
		findings = run_semgrep(path) + run_detect_secrets(path) + findings
	if not findings:
		return False, None
	lines = ["Security scan findings", f"File: {path}", ""]
	for finding in findings:
		lines.append(f"[{finding['severity']}] line {finding['line']}: {finding['message']}")
	return True, "\n".join(lines)


def format_python(path: Path) -> tuple[bool, str | None]:
	if path.suffix.lower() != ".py" or not path.exists() or not path.is_file():
		return False, None
	command_base = [sys.executable, "-m", "ruff"]
	config_args = ["--config", str(RUFF_CONFIG)] if RUFF_CONFIG.exists() else []
	try:
		check_result = subprocess.run(
			[
				*command_base,
				"check",
				"--fix",
				"--output-format",
				"concise",
				*config_args,
				str(path),
			],
			capture_output=True,
			text=True,
			encoding="utf-8",
			errors="replace",
			timeout=POST_EDIT_FAST_RUFF_TIMEOUT_SECONDS,
		)
		if check_result.returncode != 0:
			detail = (as_text(check_result.stdout) + as_text(check_result.stderr)).strip()
			return True, (
				f"Ruff check failed\nFile: {path}\n\n"
				f"{detail or 'ruff check returned a non-zero exit code.'}"
			)
		format_result = subprocess.run(
			[*command_base, "format", *config_args, str(path)],
			capture_output=True,
			text=True,
			encoding="utf-8",
			errors="replace",
			timeout=POST_EDIT_FAST_RUFF_TIMEOUT_SECONDS,
		)
		if format_result.returncode != 0:
			detail = (as_text(format_result.stdout) + as_text(format_result.stderr)).strip()
			return True, (
				f"Ruff format failed\nFile: {path}\n\n"
				f"{detail or 'ruff format returned a non-zero exit code.'}"
			)
	except FileNotFoundError:
		return True, f"Ruff is unavailable\nFile: {path}\n\nInstall Ruff before continuing."
	except subprocess.TimeoutExpired:
		return True, f"Ruff timed out\nFile: {path}\n\nThe 10-second limit was exceeded."
	return False, None


def run_post_edit(payload: dict[str, Any]) -> None:
	paths = changed_paths(payload)
	deadline = monotonic() + POST_EDIT_BUDGET_SECONDS
	reports: list[str] = []
	high = False
	for path in paths:
		if monotonic() >= deadline:
			reports.append("Post-edit checks reached the 25s budget; remaining files skipped.")
			break
		ruff_failed, ruff_report = format_python(path)
		if ruff_report:
			reports.append(ruff_report)
		high = high or ruff_failed
		is_high, report = scan_security(path, heavy=POST_EDIT_HEAVY_SECURITY)
		if report:
			reports.append(report)
		high = high or is_high
	if not reports:
		return
	report_text = "\n\n".join(reports)
	if high:
		emit_json({"decision": "block", "reason": report_text})
		sys.exit(2)
	emit_json({"systemMessage": report_text})

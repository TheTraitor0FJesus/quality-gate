"""codex hook adapter interface."""

from __future__ import annotations

import os
import sys
from typing import Any

from .codex_adapter_git import (
	GATES as GATES,
)
from .codex_adapter_git import (
	current_git_branch as current_git_branch,
)
from .codex_adapter_git import (
	emit_gate_report as emit_gate_report,
)
from .codex_adapter_git import (
	filter_py_files_under as filter_py_files_under,
)
from .codex_adapter_git import (
	find_baseline_config as find_baseline_config,
)
from .codex_adapter_git import (
	find_mypy_root as find_mypy_root,
)
from .codex_adapter_git import (
	find_project_ruff_dir as find_project_ruff_dir,
)
from .codex_adapter_git import (
	find_test_dir as find_test_dir,
)
from .codex_adapter_git import (
	format_git_gate_summary as format_git_gate_summary,
)
from .codex_adapter_git import (
	gate_recovery_action as gate_recovery_action,
)
from .codex_adapter_git import (
	has_ruff_config as has_ruff_config,
)
from .codex_adapter_git import (
	repo_root as repo_root,
)
from .codex_adapter_git import (
	run_gate_safely as run_gate_safely,
)
from .codex_adapter_git import (
	run_git as run_git,
)
from .codex_adapter_git import (
	run_git_pre_commit as run_git_pre_commit,
)
from .codex_adapter_git import (
	run_mypy_gate as run_mypy_gate,
)
from .codex_adapter_git import (
	run_pytest_gate as run_pytest_gate,
)
from .codex_adapter_git import (
	run_ruff_commands as run_ruff_commands,
)
from .codex_adapter_git import (
	run_ruff_gate as run_ruff_gate,
)
from .codex_adapter_git import (
	run_shared_quality_gate as run_shared_quality_gate,
)
from .codex_adapter_git import (
	staged_files as staged_files,
)
from .codex_adapter_git import (
	summarize_gate_detail as summarize_gate_detail,
)
from .codex_adapter_git import (
	venv_python as venv_python,
)
from .codex_adapter_safety import (
	PythonPathVisitor as PythonPathVisitor,
)
from .codex_adapter_safety import (
	command_tokens as command_tokens,
)
from .codex_adapter_safety import (
	conservative_sensitive_text as conservative_sensitive_text,
)
from .codex_adapter_safety import (
	executable_name as executable_name,
)
from .codex_adapter_safety import (
	git_search_tokens as git_search_tokens,
)
from .codex_adapter_safety import (
	has_scratch_path_segment as has_scratch_path_segment,
)
from .codex_adapter_safety import (
	local_command_sensitive_path as local_command_sensitive_path,
)
from .codex_adapter_safety import (
	local_sensitive_access as local_sensitive_access,
)
from .codex_adapter_safety import (
	matches_env_access as matches_env_access,
)
from .codex_adapter_safety import (
	matches_secret_exfil as matches_secret_exfil,
)
from .codex_adapter_safety import (
	python_file_expressions as python_file_expressions,
)
from .codex_adapter_safety import (
	python_path_values as python_path_values,
)
from .codex_adapter_safety import (
	python_scope_names as python_scope_names,
)
from .codex_adapter_safety import (
	python_sensitive_path as python_sensitive_path,
)
from .codex_adapter_safety import (
	redirect_sensitive_path as redirect_sensitive_path,
)
from .codex_adapter_safety import (
	remote_command_access as remote_command_access,
)
from .codex_adapter_safety import (
	remote_segment_risk as remote_segment_risk,
)
from .codex_adapter_safety import (
	search_option as search_option,
)
from .codex_adapter_safety import (
	search_sensitive_path as search_sensitive_path,
)
from .codex_adapter_safety import (
	segment_sensitive_access as segment_sensitive_access,
)
from .codex_adapter_safety import (
	sensitive_path_match as sensitive_path_match,
)
from .codex_adapter_safety import (
	shell_segments as shell_segments,
)
from .codex_adapter_safety import (
	shell_tokens as shell_tokens,
)
from .codex_adapter_safety import (
	ssh_option_sensitive_path as ssh_option_sensitive_path,
)
from .codex_adapter_safety import (
	ssh_remote_start as ssh_remote_start,
)
from .codex_adapter_safety import (
	ssh_sensitive_access as ssh_sensitive_access,
)
from .codex_adapter_safety import (
	transfer_operand_path as transfer_operand_path,
)
from .codex_adapter_safety import (
	transfer_sensitive_access as transfer_sensitive_access,
)
from .codex_adapter_scanners import (
	format_python as format_python,
)
from .codex_adapter_scanners import (
	git_env as git_env,
)
from .codex_adapter_scanners import (
	run_builtin_secret_scan as run_builtin_secret_scan,
)
from .codex_adapter_scanners import (
	run_detect_secrets as run_detect_secrets,
)
from .codex_adapter_scanners import (
	run_post_edit as run_post_edit,
)
from .codex_adapter_scanners import (
	run_semgrep as run_semgrep,
)
from .codex_adapter_scanners import (
	scan_security as scan_security,
)
from .codex_hook_adapter_common import (
	BUILTIN_SECRET_PATTERNS as BUILTIN_SECRET_PATTERNS,
)
from .codex_hook_adapter_common import (
	CMD_SUBST_RE as CMD_SUBST_RE,
)
from .codex_hook_adapter_common import (
	CODEX_GIT_CONFIG as CODEX_GIT_CONFIG,
)
from .codex_hook_adapter_common import (
	CODEX_HOME as CODEX_HOME,
)
from .codex_hook_adapter_common import (
	COMMAND_WRAPPERS as COMMAND_WRAPPERS,
)
from .codex_hook_adapter_common import (
	DIFF_FILE_RE as DIFF_FILE_RE,
)
from .codex_hook_adapter_common import (
	DUMP_VERBS_RE as DUMP_VERBS_RE,
)
from .codex_hook_adapter_common import (
	GATE_SUMMARY_DETAIL_LIMIT as GATE_SUMMARY_DETAIL_LIMIT,
)
from .codex_hook_adapter_common import (
	LOCAL_ACCESS_COMMANDS as LOCAL_ACCESS_COMMANDS,
)
from .codex_hook_adapter_common import (
	MAX_TEST_DEPTH as MAX_TEST_DEPTH,
)
from .codex_hook_adapter_common import (
	MYPY_TIMEOUT_SECONDS as MYPY_TIMEOUT_SECONDS,
)
from .codex_hook_adapter_common import (
	OBFUSCATED_EXEC_RE as OBFUSCATED_EXEC_RE,
)
from .codex_hook_adapter_common import (
	PATCH_FILE_RE as PATCH_FILE_RE,
)
from .codex_hook_adapter_common import (
	PATH_VALUE_OPTIONS as PATH_VALUE_OPTIONS,
)
from .codex_hook_adapter_common import (
	PAYLOAD_PARSE_ERROR_KEY as PAYLOAD_PARSE_ERROR_KEY,
)
from .codex_hook_adapter_common import (
	POST_EDIT_BUDGET_SECONDS as POST_EDIT_BUDGET_SECONDS,
)
from .codex_hook_adapter_common import (
	POST_EDIT_FAST_RUFF_TIMEOUT_SECONDS as POST_EDIT_FAST_RUFF_TIMEOUT_SECONDS,
)
from .codex_hook_adapter_common import (
	POST_EDIT_HEAVY_SECURITY as POST_EDIT_HEAVY_SECURITY,
)
from .codex_hook_adapter_common import (
	PYTEST_TIMEOUT_SECONDS as PYTEST_TIMEOUT_SECONDS,
)
from .codex_hook_adapter_common import (
	PYTHON_WRITE_METHODS as PYTHON_WRITE_METHODS,
)
from .codex_hook_adapter_common import (
	QUALITY_GATE_MANIFEST as QUALITY_GATE_MANIFEST,
)
from .codex_hook_adapter_common import (
	RISKY_DIR_PATTERNS as RISKY_DIR_PATTERNS,
)
from .codex_hook_adapter_common import (
	RUFF_CONFIG as RUFF_CONFIG,
)
from .codex_hook_adapter_common import (
	RUFF_TIMEOUT_SECONDS as RUFF_TIMEOUT_SECONDS,
)
from .codex_hook_adapter_common import (
	SAFE_ENV_TEMPLATE_SUFFIXES as SAFE_ENV_TEMPLATE_SUFFIXES,
)
from .codex_hook_adapter_common import (
	SCANNABLE_EXTENSIONS as SCANNABLE_EXTENSIONS,
)
from .codex_hook_adapter_common import (
	SCRIPT_CODE_OPTIONS as SCRIPT_CODE_OPTIONS,
)
from .codex_hook_adapter_common import (
	SCRIPT_COMMANDS as SCRIPT_COMMANDS,
)
from .codex_hook_adapter_common import (
	SCRIPT_FILE_ACCESS_RE as SCRIPT_FILE_ACCESS_RE,
)
from .codex_hook_adapter_common import (
	SEARCH_COMMANDS as SEARCH_COMMANDS,
)
from .codex_hook_adapter_common import (
	SEARCH_EXPRESSION_OPTIONS as SEARCH_EXPRESSION_OPTIONS,
)
from .codex_hook_adapter_common import (
	SEARCH_PATH_OPTIONS as SEARCH_PATH_OPTIONS,
)
from .codex_hook_adapter_common import (
	SEARCH_PATTERN_OPTIONS as SEARCH_PATTERN_OPTIONS,
)
from .codex_hook_adapter_common import (
	SEARCH_VALUE_OPTIONS as SEARCH_VALUE_OPTIONS,
)
from .codex_hook_adapter_common import (
	SENSITIVE_FILE_PATTERNS as SENSITIVE_FILE_PATTERNS,
)
from .codex_hook_adapter_common import (
	SENSITIVE_NAME_PATTERNS as SENSITIVE_NAME_PATTERNS,
)
from .codex_hook_adapter_common import (
	SHELL_OPERATORS as SHELL_OPERATORS,
)
from .codex_hook_adapter_common import (
	SHELL_TOKEN_RE as SHELL_TOKEN_RE,
)
from .codex_hook_adapter_common import (
	SKIP_DIRS as SKIP_DIRS,
)
from .codex_hook_adapter_common import (
	SSH_PATH_OPTIONS as SSH_PATH_OPTIONS,
)
from .codex_hook_adapter_common import (
	SSH_VALUE_OPTIONS as SSH_VALUE_OPTIONS,
)
from .codex_hook_adapter_common import (
	TEXT_OUTPUT_COMMANDS as TEXT_OUTPUT_COMMANDS,
)
from .codex_hook_adapter_common import (
	WRAPPER_VALUE_OPTIONS as WRAPPER_VALUE_OPTIONS,
)
from .codex_hook_adapter_common import (
	as_text as as_text,
)
from .codex_hook_adapter_common import (
	changed_paths as changed_paths,
)
from .codex_hook_adapter_common import (
	emit_json as emit_json,
)
from .codex_hook_adapter_common import (
	extract_patch_paths as extract_patch_paths,
)
from .codex_hook_adapter_common import (
	is_patch_payload as is_patch_payload,
)
from .codex_hook_adapter_common import (
	load_payload as load_payload,
)
from .codex_hook_adapter_common import (
	normalize_tool_input as normalize_tool_input,
)
from .codex_hook_adapter_common import (
	resolve_path as resolve_path,
)
from .codex_hook_adapter_common import (
	unique as unique,
)
from .codex_hook_adapter_common import (
	unique_paths as unique_paths,
)
from .command_safety import CommandViolation, evaluate_command
from .github_safety import GithubViolation, evaluate_github_tool


def codex_block(event: str, reason: str) -> None:
	if event == "PreToolUse":
		emit_json(
			{
				"hookSpecificOutput": {
					"hookEventName": "PreToolUse",
					"permissionDecision": "deny",
					"permissionDecisionReason": reason,
				}
			}
		)
		return
	else:
		emit_json({"decision": "block", "reason": reason})
	sys.exit(2)


def destructive_command_reason(violation: CommandViolation) -> str:
	return (
		"USER SAFETY HOOK blocked this command "
		f"[{violation.rule_id}: {violation.label}]. "
		"Do not retry or rephrase it. Continue with a safe alternative. "
		"If it is essential, show the exact command to the user and briefly explain "
		"why they must run it manually."
	)


def sensitive_access_reason(rule: str) -> str:
	return (
		f"USER SAFETY HOOK blocked sensitive-file access [{rule}]. "
		"Do not retry or use an equivalent access path. Continue without secrets. "
		"If that is impossible, ask the user for the minimum non-secret input needed."
	)


def github_safety_reason(violation: GithubViolation) -> str:
	return (
		"USER SAFETY HOOK blocked this GitHub MCP action "
		f"[{violation.rule_id}: {violation.label}]. Main is read-only. "
		"Continue on an explicit non-main branch and use a pull request. "
		"Do not retry through another tool. If the action is essential, give the "
		"user the exact action and briefly explain why they must perform it."
	)


def github_safety_violation(payload: dict[str, Any]) -> GithubViolation | None:
	tool_input = normalize_tool_input(payload.get("tool_input", {}))
	tool_name = str(payload.get("tool_name", ""))
	return evaluate_github_tool(tool_name, tool_input)


def matches_shell_block(command: str) -> str | None:
	violation = evaluate_command(command)
	return violation.rule_id if violation else None


def run_safety(payload: dict[str, Any]) -> None:
	if parse_error := payload.get(PAYLOAD_PARSE_ERROR_KEY):
		codex_block(
			"PreToolUse",
			"USER SAFETY HOOK blocked this tool call [invalid-hook-payload: "
			f"{parse_error}]. The safety payload could not be parsed. Do not retry the "
			"command blindly; report this hook parsing error to the user.",
		)
		return
	if violation := github_safety_violation(payload):
		codex_block("PreToolUse", github_safety_reason(violation))
		return
	run_local_safety(payload)


def run_local_safety(payload: dict[str, Any]) -> None:
	"""Apply command and local-file checks after host-tool policy passes."""
	tool_input = normalize_tool_input(payload.get("tool_input", {}))
	command = str(tool_input.get("command", ""))
	is_patch = is_patch_payload(command)
	base_cwd = str(
		tool_input.get("workdir") or tool_input.get("cwd") or payload.get("cwd") or os.getcwd()
	)
	branch_cache: dict[str, str | None] = {}

	def branch_lookup(repository_path: str | None) -> str | None:
		try:
			cwd = str(resolve_path(repository_path or ".", base_cwd))
		except OSError:
			return None
		if cwd not in branch_cache:
			branch_cache[cwd] = current_git_branch(cwd)
		return branch_cache[cwd]

	if not is_patch and (violation := evaluate_command(command, branch_lookup=branch_lookup)):
		codex_block("PreToolUse", destructive_command_reason(violation))
		return
	segments = shell_segments(command) if not is_patch else []
	if not is_patch and (sensitive_match := local_sensitive_access(command, segments)):
		codex_block(
			"PreToolUse",
			sensitive_access_reason(f"sensitive-file-access:{sensitive_match}"),
		)
		return
	if not is_patch and (exfiltration_match := matches_secret_exfil(command, segments)):
		codex_block(
			"PreToolUse",
			sensitive_access_reason(exfiltration_match),
		)
		return

	for path in changed_paths(payload, base_cwd=base_cwd):
		path_text = str(path)
		if matches_env_access(path_text):
			codex_block(
				"PreToolUse",
				sensitive_access_reason("runtime-env-file"),
			)
			return
		if sensitive_match := sensitive_path_match(path_text):
			codex_block(
				"PreToolUse",
				sensitive_access_reason(f"sensitive-file-access:{sensitive_match}"),
			)
			return


def main() -> None:
	mode = sys.argv[1] if len(sys.argv) > 1 else ""
	payload = load_payload()
	if mode == "pre_tool_use":
		run_safety(payload)
	elif mode == "post_edit":
		run_post_edit(payload)
	elif mode == "git_pre_commit":
		run_git_pre_commit()


if __name__ == "__main__":
	main()

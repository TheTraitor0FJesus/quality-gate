"""quality feedback shared definitions.

Generate bounded model context from validated, source-free hook results.
"""

from __future__ import annotations

import re

from _shared.quality_diagnostics import KNOWN_REASONS

MAX_CONTEXT_CHARS = 6000


MAX_PATH_CHARS = 4096


FIRST_CONTROL_CODE = 32


CHECKS = frozenset(
	{
		"ruff",
		"attribution",
		"settings",
		"legacy_security",
		"builtin_secrets",
		"integrity",
		"types",
		"secrets",
		"background",
	}
)


RULE = re.compile(r"^(?:[A-Z][A-Z0-9]{0,15}|invalid-syntax)$")


FINGERPRINT = re.compile(r"^[0-9a-f]{64}$")


MAX_SECRET_FINDINGS = 200


MAX_INTEGRITY_FINDINGS = 200


MAX_TYPE_FINDINGS = 200


MYPY_RULE = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")


MAX_DELIVERY_STATE_BYTES = 1024


RECOVERY = {
	"abandoned_shell_call": (
		"A previous turn ended without command completion evidence. Its capture was retained "
		"under events/unconfirmed; earlier edits remain unchecked. A new baseline is captured."
	),
	"mutation_not_confirmed": (
		"Repeat the edit through apply_patch or restore trusted tool completion metadata; "
		"verification remains incomplete."
	),
	"mutation_failed": (
		"The shell command failed; inspect partial changes "
		"and repeat a successful attributable edit."
	),
	"mechanism_unavailable": "Disable this mechanism until its implementation is installed.",
	"release": "Run explicit Gate sync and edit-setup for the selected release, then retry.",
	"unsupported_policy": (
		"Use the explicit consumer upgrade route; preserve the current pin until reviewed."
	),
	"runtime": (
		"Run explicit Gate setup for the component or restore the configured baseline Python."
	),
	"tool": "Run explicit edit-setup for the selected policy and retry offline.",
	"deadline": (
		"Restore timely verification or explicitly adjust the measured edit budget, then retry."
	),
	"stale_result": "Capture the final content again and repeat verification.",
	"stale_input": "Capture current content again and repeat verification.",
	"overlapping_shell_calls": (
		"Finish overlapping commands, then retry with one shell mutation at a time."
	),
	"snapshot_limit": (
		"Inspect the selected project root and the reported snapshot limit; "
		"a nested working directory may select the same root. Use an attributable patch to retry."
	),
	"snapshot_missing": (
		"Stored Pre evidence is unavailable; inspect capture and pairing evidence before "
		"choosing recovery. Registration failure is not established. Retry an attributable patch."
	),
	"settings_missing": (
		"Initialize managed hook settings and explicitly prepare the required releases."
	),
	"manifest": "Correct the working-tree Gate manifest; do not replace its policy with baseline.",
	"invalid_request": (
		"Repeat the edit through a supported tool and retry integrity verification."
	),
	"invalid_settings": (
		"Restore valid managed settings and the selected release identities, then retry."
	),
	"unsafe_path": (
		"Restore touched files as regular files inside the project root, then retry verification."
	),
	"limits": "Reduce touched-file count or size and retry; coverage remains incomplete.",
	"io": "Check input readability and temporary-workspace creation/cleanup, then retry.",
	"dependencies": "Restore the component's required dependencies and typing stubs, then retry.",
	"tool_output": "Restore the selected Gate release and retry; raw output is omitted.",
	"background": "Restore valid hook settings and retry; verification remains incomplete.",
}


for _reason in KNOWN_REASONS:
	RECOVERY.setdefault(
		_reason,
		(
			"Inspect retained evidence for the failed operation and restore "
			"that boundary before retrying; verification remains incomplete."
		),
	)


RECOVERY.update(
	{
		"cancelled": (
			"Verification was cancelled; retry current final bytes when the owning task is active."
		),
		"configuration": (
			"Restore the selected check configuration, then retry current final bytes."
		),
		"invalid_provider_result": (
			"Inspect provider identity and its supported result contract, then"
			" retry; do not trust incomplete output."
		),
		"background_unavailable": (
			"Inspect the background state or launch operation and retained OS "
			"error; retry after restoring that boundary."
		),
	}
)


ACTION_REQUIRED = (
	"ACTION REQUIRED: Fix the reported findings within the task scope. "
	"The hook will check the next edit automatically. "
	"Report unresolved or out-of-scope blockers explicitly."
)


UNCHECKED_ACTION_REQUIRED = (
	"ACTION REQUIRED: Immediately report this incomplete verification to the user. "
	"Include the check and diagnostic above, repository, affected paths, and any available "
	"source-free evidence path; identify unavailable details and never include secrets or source. "
	"Do not claim verification passed. If the user has already authorized diagnosing or "
	"repairing this incomplete verification, continue within that authorized scope and "
	"report progress; repeated reports of the same unresolved condition do not require "
	"renewed approval. Otherwise pause the task and await the user's instructions "
	"before repairing prerequisites or continuing work."
)

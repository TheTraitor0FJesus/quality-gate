# Internal execution contracts

These guarantees span source owners. Public commands belong in the [CLI reference](cli.md);
[concepts](concepts.md) explains candidates, readiness and evidence.

## Workspace ownership

Quality Gate puts temporary work under the checked repository's
ignored `temp/` directory. At startup it reclaims an inactive `qg-` workspace only when a user-local
HMAC key validates the root-level owner record and directory identity, the in-directory marker and
active-lock identities match, and Gate acquires the run lock. A signed cleanup record permits a later
run to resume after partial removal. A name prefix or marker alone does not authorize deletion.
Quality Gate preserves foreign entries, ambiguous directories, legacy `.quality-gate-edit-*`
directories, active runs and the root lock. Each invocation removes only its own workspace when it
exits. On POSIX, `temp/` also retains a private, authenticated `.quality-gate-cleanup-<key-id>`
directory for deletion journals. Separate user-state keys use separate areas. A previous authenticated
area and its journals remain available when that key is restored; untrusted areas are preserved.
An incomplete older key file is preserved alongside a separate recovery key, so restoring the older
key permits its signed records to be checked again.
Read-only checkouts and candidate snapshots use a private hashed workspace
per repository under the user-local system temporary directory. Every consumer repository must ignore its root
`temp/` directory in `.gitignore`, for example `/temp/`. Cache staging and atomic replacement
files remain beside their persistent targets. `sync`, `setup`, rollback, confirmed prune,
`format`, `edit-setup`, and [`release prepare`](cli.md#release-prepare) are explicit mutation commands. An `edit-check` request with
`phase: "write"` applies approved Ruff fixes and formatting only; `phase: "validate"` is
read-only. Omitting `phase` preserves the earlier synchronous writer-and-diagnostics behavior.

Sources: [workspace manager](../quality_gate/temp_workspace.py) and
[ownership tests](../tests/test_temp_workspace.py).

## Deadlines and result ownership

Each `check` or `audit` owns one operation after local admission. Its monotonic work clock starts
before repository discovery and candidate construction, then covers preparation, readiness probes,
cache validation, scanners and checks. The staged manifest sets the work limit from that original
start; workspace lock waits and stale-workspace reclamation use that same deadline, and every child
process uses the remaining operation time and its existing shorter command cap.
Local admission keeps its separate queue contract. After work stops, process-tree termination, snapshot,
workspace, nested tool-temporary, and native-cache staging roots share one separately bounded
120-second cleanup phase. Native cache leases stay held until that cleanup finishes.
The final report is rendered only after cleanup settles, and the operation's elapsed duration
includes that cleanup.

Windows cleanup removes each owned name through its identity-checked handle using POSIX disposition
when supported. This permits directory removal while a delete-sharing reader still holds a file
handle. Unsupported systems retain legacy disposition; access errors remain blocking. Immutable
WinAPI bindings and structure classes are initialized once, while ownership records, file identities
and attributes are checked afresh. The cleanup allowance covers the entire operation and is never
renewed per root. Enclosing hook deadlines include this allowance. The installed test CLI owns its
separate execution and process-cleanup budget.

Reports preserve check IDs, outcome/status lines and exit precedence. Appended operation and
check telemetry records monotonic elapsed time, actual scope, stage and execution disposition
(`executed`, `reused` or `not-run`); outcome remains the check's separate `passed`, `failed`,
`unchecked` or other status. Readiness, policy/runtime cache lookup and validation, candidate
preparation and cleanup have their own stage observations. A reused result must carry its original
execution identity and duration separately from current lookup and validation. For file-local Ruff
evidence, `original_elapsed_ms` is the longest original producer operation duration among reused
files. `original_operation_id` identifies that producer by its operation name and UTC start time.
This representative duration includes the producer's work beyond formatting and is not a sum of
per-file execution times. Mixed fresh and reused checks remain `executed`; fully reused formatting
is `reused`, including a retained failed outcome. [Adaptive selection](testing.md#when-python-can-be-reused) preserves the distinction between
current execution and verified earlier work. Live progress goes to stderr, not result JSON. Telemetry is additive, redacted and bounded; it does not
change whether a check is eligible or which exit code wins.

Gate v5 never executes pytest or Coverage. Independent execution belongs to
[testing](testing.md). Keep child execution sequential within an operation:
its stage stack, process-start observations and cleanup registrations describe
nested work and cannot attribute independent concurrent checks correctly.

Sources: [operation](../quality_gate/operation.py),
[process supervision](../quality_gate/runner_process.py) and
[operation tests](../tests/test_runner_operation.py).

Working-tree edit commands stop worker execution before the request deadline to reserve
response delivery time. If process or workspace cleanup consumes that reserve, the transport
still allows one bounded delivery interval for the final unchecked JSON response. A blocked
stdout must not keep the CLI alive indefinitely. [edit_cli.py](../quality_gate/edit_cli.py)
owns delivery; [process contract tests](../tests/test_edit_check_process.py) cover delayed
cleanup and blocked output.

## Native hooks

The native pre-commit wrapper reads the staged manifest, resolves `quality.policy_release`, verifies
that exact cached release, and calls the Gate without importing mutable repository source. The
wrapper has no separate policy-version pin. The native pre-push wrapper blocks updates and
deletion of the remote default branch when Git can prove its name. For each other update it
scans locally available outgoing commits with the selected release's Gitleaks scanner. A first
push scans all reachable history; an update with a known remote object scans commits reachable
from the local object but not that remote object. Multiple updates retain the union of their
individual ranges. Deletions add no history. Annotated tags must peel to commits. Missing objects,
shallow history, scanner errors, and timeouts return `PUSH UNCHECKED`. Fetch or repair the
required history and restore the pinned release before retrying; the hook does not fetch or install.
Findings show locations and fingerprints, never credential values. History waivers retain the
`secrets.history` check ID and exact commit, path, line, and fingerprint matching.

Local enforcement can be bypassed by disabling hooks or using an unconfigured
machine. Server-side checks and review remain necessary. See
[integrations](integrations.md#repository-enforcement).

Sources: [hook protocol](../quality_gate/hooks.py),
[hook setup](../quality_gate/hook_setup.py) and [queue contract](local-gate-queue.md).

## CI preparation inputs

The [prepare action](../.github/actions/prepare/action.yml) uses short-lived repository Actions
artifacts as an untrusted Linux download cache for Provider bootstrap. Consumers download the
release directly: transferring a second copy from Actions would save no package downloads. Only the quality job publishes a miss, before
component setup. Concurrent runs can publish equivalent bundles. Neither the writer nor the
artifact name authenticates any bytes. Each job obtains fresh immutable release metadata and
[checks the bundle](../quality_gate/ci_preparation.py) against the archive digest and the hash-locked build backend. The archive already contains the Engine, pinned tool
artifacts and dependency wheels. Other project dependencies still use normal resolution:
a mutable index or local project cannot be authenticated by a cache key.

Never unpack the outer artifact into the workspace or restore pip state, environments or results.
Use a fresh private destination for each attempt. A failed lookup or incomplete restore falls
back to independent downloads. Both paths require the same [release verification](../quality_gate/ci_release.py),
offline policy installation and job-local setup selected by the plan. A cache hit reports avoided
origin downloads, not a passed check. See [preparation tests](../tests/test_ci_preparation.py).

## Prepared runtime integrity

[RuntimeManager](../quality_gate/runtime.py) uses one exclusive lock per checkout runtime namespace
for setup. Engine consumers hold shared locks through use; Gate releases them after cleanup.
Setup signs the empty directory inside an authenticated workspace before moving it into
the generation namespace without replacement. Install directly at the final path because
console scripts embed it. The venv and pip processes inherit the exclusive lock so that
killing the setup controller cannot admit recovery while an installer is still running.
On interruption, stop the installer process group, including nested writers such as
ensurepip that do not inherit the lock. Leave interrupted cleanup to the next setup
under a newly acquired exclusive lock. The
[storage transaction](../quality_gate/runtime_storage.py) authenticates directory identities
and switches the complete selection after validation. A retained installation can belong to
both selections during the switch. Interrupted installation and obsolete generations are
reclaimed before more replacements are admitted. Ambiguous ownership blocks cleanup.
See [lifecycle tests](../tests/test_runtime_lifecycle.py).

The versioned key excludes component
verification settings. Keep those settings in the [evidence identity](verification-evidence.md).
Inspection compares the policy inventory and the installed file digest without running cached code.
A missing or inconsistent entry cannot prove readiness. Setup leaves damaged entries in place rather
than deleting an unknown directory. See [runtime recovery](runtimes.md#storage-and-replacement).

The digest detects changes between uses, not hostile writers that can replace both metadata and
files. Each component must check the installation before using a previously selected interpreter.
[Sharing tests](../tests/test_runtime_sharing.py) cover concurrent setup and mutations between tests.

## Native tool caches

Each applicable Python component runs Ruff during its Gate checks. The runner runs mypy only when the
component enables type checking with `typecheck = true`. Native-cache selection never skips a
configured tool invocation. Each process receives a persistent native cache namespace keyed by the
shared Git directory for linked worktrees, prepared runtime fingerprint and engine version, exact
pinned tool and policy configuration, host platform and Python version, command options, and component
import root. Worktrees in one clone can share namespaces; separate clones remain isolated. For a
persistent namespace, the runner copies the current candidate to a stable, read-only source root that
it owns while holding that namespace's lease. Gate operations supervise staging against the original
work deadline, then transfer the validated source root to the shared cleanup phase and keep the lease
held until cleanup finishes. The runner derives file timestamps from file contents so Ruff can reuse
entries when equal source bytes arrive in different temporary snapshots. If staging is unsafe or
unavailable, the runner uses the original snapshot with that Gate run's private cache. Standalone
callers retain synchronous staging and cleanup. The cache directory is under the policy cache's
`native-tools/` directory. A bounded OS-lock lease is held while each process runs. Busy,
inaccessible, unowned, or invalid storage uses the private cache and continues verification.
Provider-owned entries expire after 30 days and are limited to eight namespaces per repository and
tool; cleanup skips active leases and removes no unowned entry.

The runner exposes a `NativeToolCacheSelection` record beside each native tool command, with
`namespace_id`, `storage`, `fallback_reason`, and `selection_duration_ms`. During an operation,
`lookup_ms` reports the total namespace-selection cost, including metadata validation.
`tool_cache=native-persistent` or `native-private` identifies the selected storage; a bounded
fallback reason explains private selection. Both paths execute the tool. These observations
do not prove an internal Ruff or mypy cache hit or reuse of a complete check result.
Lookup, pruning, namespace preparation and source preparation have separate stage observations.
Maintenance-lock and namespace-lease waits use the remaining original work budget. Pruning and
namespace preparation run in bounded children while the parent retains the maintenance lock;
namespace preparation also retains its namespace lease. Preparation workers do not mark a check as
executed: that disposition requires the checked tool's own process to start. Standalone cache
callers retain their existing local waits and synchronous maintenance.

A private fallback still executes the tool. For repeated storage failures, let active
runs finish before rebuilding only the policy cache's `native-tools/` state.
The default cache is under LOCALAPPDATA on Windows, or XDG_CACHE_HOME on Unix with
`~/.cache` as fallback. See [evidence](verification-evidence.md) for result reuse,
which is distinct from a native tool's internal cache.

Sources: [cache owner](../quality_gate/native_cache.py) and
[Python tool execution](../quality_gate/runner_python_tools.py).

# Working-tree typing interface

The [edit-types command](cli.md#working-tree-interfaces) runs selected-policy mypy on
affected Python components. It writes no project files and imports no project code
while checking prerequisites. See [candidate scope](concepts.md#candidates-and-working-tree-feedback).
The host owns the event budget, cancellation, delivery and independent freshness checks.

## Request

Send one UTF-8 JSON object on stdin and close it. File paths are relative to the
absolute root. Hashes bind raw bytes; null requires that the file be absent.

```json
{
  "schema": 1,
  "root": "/absolute/project",
  "files": [
    {"path": "app/api.py", "sha256": "<64 lowercase hex digits>"},
    {"path": "app/removed.py", "sha256": null}
  ],
  "deadline_unix_ms": 1792512009000,
  "baseline": {"policy_release": "v2.4.2"},
  "cache_dir": "/absolute/cache"
}
```

This is a template; supply current hashes and a fresh integer Unix-millisecond
deadline. Schema, root, files and deadline are required. Schema 1 permits ten files
and at most ten seconds. Baseline supplies only a policy release for unmanaged
scope; an invalid manifest never falls back to baseline. The optional cache path
must be absolute and external. Editing downloads, installs and repairs nothing.

For bounded background work, use schema 2 with `mode: "background"`, a canonical UUID
`event_id`, and `cancel_path` shaped as `<cache>/edit-types-events/<event_id>.cancel`.
The host creates that file to cancel work and matches the response to the same event.
Background work has at most thirty seconds and checks cancellation during execution.
Schema 1 remains synchronous.

Managed analysis covers each affected whole component, including unchanged files.
Declarations and source roots determine scope. A typecheck opt-out provides no typing
evidence. Full ownership includes external test and analysis paths using the staged
Gate resolver. Unknown or ambiguous ownership is unchecked; reasoned exclusions
provide no typing evidence. Source-directory membership and declaration changes
invalidate earlier evidence. See [ownership](consumer-setup.md#account-for-python-analysis-files).

Unmanaged scope requires a baseline and a prepared root-local `.venv` with the exact
released mypy and necessary dependencies/stubs. Prerequisite inspection executes
no project imports or plugins.

## Result

The response binds status, fixed reason/action, root, files, configuration, selected
releases/runtimes, components, freshness digest, processes and timing. The writes flag
is always false. Background responses also carry schema 2, mode and the matching event.

A component record describes scope, environment, state and diagnostics. Diagnostics
contain only path, line, column and mypy code, without messages, source, values or
exceptions. Freshness binds root, files, settings, tools and the complete source and
directory inventory. Before delivery, root, hashes, membership, environment and event
must still match. Any change makes the evidence stale.

| Status | Exit | Meaning |
| --- | ---: | --- |
| passed | 0 | Complete applicable scope has no findings |
| not_applicable | 0 | No affected scope; does not prove mypy ran |
| failed | 1 | Mypy diagnostics exist |
| unchecked | 2 | Completeness cannot be established |

Unavailable runtimes, stale inputs, unsupported policies, cancellation and limit
exhaustion are unchecked. Partial checking cannot establish success. The host shows
only complete coverage with matching hashes and a consistent exit code.

## Bounds and compatibility

Limits are 64 KiB/request, ten files, 256 KiB/result, 1,024 sources, 16 MiB/source text
and 200 diagnostics. Exceeding any bound is unchecked, without truncated evidence.
The exact accepted policy set belongs to [edit_protocol.py](../quality_gate/edit_protocol.py).
See [consumer setup](consumer-setup.md) and [interface acceptance](release.md#working-tree-interface-verification).

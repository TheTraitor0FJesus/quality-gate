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

The response fields are defined by [edit_types.py](../quality_gate/editing/edit_types.py)
and the transport in [edit_cli.py](../quality_gate/edit_cli.py).

| Field | Value and constraints |
| --- | --- |
| `schema`, `check_id`, `engine_version` | Request schema, `"mypy"`, installed engine version |
| `status`, `reason`, `action` | Status below; reason and recovery action are `null` on completed checks, fixed codes/text on unchecked results |
| `writes_may_have_occurred` | Always `false` |
| `root`, `root_identity` | Resolved absolute root and `{device, inode}` identity; `null` before successful intake |
| `files` | Requested `{path, sha256}` records, including null digests for absent files |
| `configuration` | `{path, sha256}` configuration identities, including absent inputs with null digests |
| `selections` | Release and runtime provenance objects, indexed by component `selection` |
| `components` | Scope records described below |
| `freshness_sha256` | Digest of the completed identity; `null` when unavailable |
| `process_count`, `elapsed_ms` | Process count and elapsed milliseconds |
| `mode`, `event_id` | Present for accepted schema 2 background requests, with `mode: "background"` and the matching canonical UUID |

Early unchecked results retain these schema-1 envelope fields with empty lists,
null identities and a recovery action. Once a background request is decoded, its
schema, mode and event identity are preserved on failure too. A malformed request
may fail before that identity is available.

Each component contains `name`, `path`, `coverage`, `status`, `reason`, `selection`,
`inventory`, `directories`, `scope_sha256`, `dependency_inputs`, `diagnostics`,
`source_count`, `import_count` and `analysis_ms`. `coverage` is `managed` or `baseline`.
`selection` is a zero-based index, or `null` for an inapplicable component.
`inventory` and `dependency_inputs` contain `{path, sha256}` records.
`directories` binds directory membership; `scope_sha256` hashes inventory and directories.
`diagnostics` contains only `{path, line, column, code}`, without messages, source,
values or exceptions. Inapplicable components can have empty inventories and diagnostics.

Selection provenance includes `policy_release`, `release_sha256`, `policy_sha256`,
`mypy_version`, `mypy_sha256`, `python`, `python_version`, `python_sha256`,
`base_python`, `base_python_sha256`, `runtime_fingerprint`, `environment_sha256`
and `environment`. Its producer is
[edit_type_environment.py](../quality_gate/editing/edit_type_environment.py).

`freshness_sha256` binds `root`, `root_identity`, `files`, `configuration`,
`selections` and component records excluding only `analysis_ms`. Schema 2 also
binds `schema`, `mode` and `event_id`. Before delivery, root, hashes, directory
membership, environment and event must still match. Any change makes the evidence stale.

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
The exact accepted policy set belongs to [edit_protocol.py](../quality_gate/core/edit_protocol.py).
See [consumer setup](consumer-setup.md) and [interface acceptance](release.md#working-tree-interface-verification).

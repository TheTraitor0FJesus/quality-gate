# Working-tree Ruff interface

The [edit-check command](cli.md#working-tree-interfaces) applies the selected published
Ruff configuration to explicit files. It does not replace full Gate or inspect Git
history. See [candidate scope](concepts.md#candidates-and-working-tree-feedback).
The host owns the event deadline, delivery and independent freshness validation.

## Request

Send one UTF-8 JSON object on stdin and close the stream. Paths are relative to the
absolute root; SHA-256 covers raw current bytes.

```json
{
  "schema": 1,
  "root": "/absolute/project",
  "files": [{"path": "src/example.py", "sha256": "<64 lowercase hex digits>"}],
  "deadline_unix_ms": 1792065605000,
  "cache_dir": "/absolute/cache",
  "baseline": {"policy_release": "v2.4.2", "python": "/absolute/python", "python_version": "3.12"}
}
```

This is a request template. Replace the digest and timestamp before sending it.
The deadline is integer Unix milliseconds. The cache path is optional. Baseline
selects a published policy and existing interpreter only for files outside managed
components. Invalid manifests, unsupported pins and unavailable managed runtimes
never fall back to baseline. Unsafe, missing, stale or partially read files are unchecked.

With full Python ownership, external tests, source roots and analysis paths use the
same resolver as staged Gate. Unknown or ambiguous ownership is unchecked.
A reasoned exclusion has excluded coverage and inapplicable status, without analysis
evidence. Declaration changes invalidate evidence. See [ownership](consumer-setup.md#account-for-python-analysis-files).

Omitting `phase` preserves safe fixes, formatting and final checks in one call.
`phase: "write"` applies only safe fixes and formatting; the host then captures new
hashes. `phase: "validate"` checks current bytes without writing. An older engine
that rejects the phase cannot establish success. Only explicit Python implementation
and stub files are checked. Inapplicable files are reported without analysis.
No tests, typing, secret scanning, manifest changes or dependency installation occur.

## Result

The completed response has these exact fields. The producers are
[edit_check.py](../quality_gate/editing/edit_check.py) and
[edit_cli.py](../quality_gate/edit_cli.py).

| Field | Value and constraints |
| --- | --- |
| `schema`, `engine_version`, `root` | Schema `1`, installed engine version, resolved absolute project root |
| `status`, `reason` | Status below; `reason` is `null` for completed checks |
| `files` | One record per requested file, with the fields below |
| `selections` | Selected release/tool/runtime identity objects, indexed by each file's `selection` |
| `inputs` | Configuration records with `path` and `sha256`; a null digest records an absent input |
| `process_count`, `elapsed_ms` | Process count and elapsed milliseconds |
| `writes_may_have_occurred` | Whether any file changed on completed execution; conservative `true` on an unchecked failure unless validation forbids writing |
| `phase` | Present only for explicit `write` or `validate`, matching the request |

Each file record contains `path`, `status`, `coverage`, `component`, `input_sha256`,
`sha256`, `changed`, `evidence`, `selection`, `findings` and `format`.
`coverage` is `managed`, `baseline` or `excluded`; `component` is a managed component
name or `null`. `selection` is a zero-based index or `null` when no Ruff selection
was assigned. A `not_applicable` file can still have a selection when Ruff excluded
it from analysis after batch selection.
`input_sha256` binds original bytes and `sha256` binds final bytes; `changed` records
the difference. `evidence` is `executed`, `reused` or `not_applicable`.
`format` is `passed`, `failed` or `not_applicable`. Each nested finding contains
`check_id`, `rule`, `line`, `column` and `action`, without raw diagnostic text.
Its file path is the enclosing `files[]` record's `path` field.

Selection identities contain `policy_release`, `release_sha256`, `policy_sha256`,
`ruff_version`, `ruff_sha256`, `python`, `python_version`, `python_sha256` and
`runtime_fingerprint`.
Their exact construction is in [edit_invocation.py](../quality_gate/editing/edit_invocation.py).
They must be compared as complete identities rather than reduced to a version string.

An early unchecked response uses the smaller envelope from
[edit_protocol.unchecked](../quality_gate/core/edit_protocol.py): `schema`, `status`,
`reason`, `action`, `files` and `writes_may_have_occurred`, plus transport
`elapsed_ms` and explicit `phase` when known. Transport failures may also carry
`stage` identifying the failure stage. It need not carry `engine_version`,
`root`, `selections`, `inputs` or `process_count`. `action` is fixed recovery text;
`files` may be empty. Never interpret this envelope as completed coverage.
Validation preserves file bytes, sets `writes_may_have_occurred` and every
`changed` to `false`, and returns equal `input_sha256` and `sha256`.
A completed write phase returns no findings and no `failed` file or format status.
No result exposes source, raw tool diagnostics or exception messages.

| Status | Exit | Meaning |
| --- | ---: | --- |
| passed | 0 | Checks completed, or the requested write phase completed |
| not_applicable | 0 | No applicable files |
| failed | 1 | Ruff, syntax or formatting findings remain |
| unchecked | 2 | Verification could not complete |

Accept only a complete result with consistent exit/status, exact requested coverage
and fresh file, configuration, environment and release identities. Recapture hashes
and retry the complete batch after a stale input. Evidence from before a write
cannot establish the result for new bytes.

## Bounds and compatibility

Limits are 64 KiB/request, 10 files, 128 KiB/file, 1 MiB/source batch, 256 KiB/config
file, 1 MiB/config batch, 512 KiB/tool stream, 200 findings and 256 KiB/result.
Legacy and write modes have a ten-second limit; validation has thirty seconds.
Exceeded limits, partial output and timeout are unchecked, without truncation into success.

The exact accepted policy set belongs to [edit_protocol.py](../quality_gate/core/edit_protocol.py).
A supported pin also requires a verified cached release. Use
[edit-setup](cli.md#edit-setup) for explicit native Ruff preparation.
See [evidence reuse](edit-check-evidence.md#unchanged-content-reuse) and
[interface acceptance](release.md#working-tree-interface-verification).

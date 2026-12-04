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

The JSON result contains engine/root identity, status, reason, files, selections,
inputs, process count, elapsed time and whether writes may have occurred. Explicit
phases also return their phase. It binds input/final hashes, selected policy, Ruff,
Python and configuration hashes. It exposes no source, tool diagnostic text or
exception messages. Validation preserves file bytes and returns equal input/final hashes.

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

The exact accepted policy set belongs to [edit_protocol.py](../quality_gate/edit_protocol.py).
A supported pin also requires a verified cached release. Use
[edit-setup](cli.md#edit-setup) for explicit native Ruff preparation.
See [evidence reuse](edit-check-evidence.md#unchanged-content-reuse) and
[interface acceptance](release.md#working-tree-interface-verification).

# Automated standards acceptance for issue 216

## Status

Implementation and focused verification are ready for aggregate review. Aggregate acceptance
remains conditional on review and the owner's permitted reductions in verification.
The combined installed-candidate Gate passes on Windows and Linux. The first full Linux
behavioral run completed red. The fresh focused run passes in a prepared, non-root environment.
No aggregate code review, pull request, push, publication or consumer activation has occurred.
The owner requires a readiness report before aggregate code review starts.

## Candidate and scope

The verified code candidate is `b718b8db1f4a28ab3efad227d3e86b8f4487fc95`.
It contains issues 217, 218, 219, 220 and 221, followed by provider corpus and platform
corrections. The source manifest selects policy
`v5.1.0` after integration of main commit `abc2ce02` through merge `4878ad17`.
That merge also includes the development Ruff update to 0.17.6.
Consumer repositories, workflow pins and release activation remain unchanged.
External test-runner changes are owner-managed and are not part of this repository candidate.

The installed engine used for final combined checks comes from the actual candidate wheel
built at `43ef7ade34f8766adfc44b1fea78153a60a88dad`. Subsequent changes affect tests,
the provider pin and development requirements. The `quality_gate` package bytes and shared
policy are unchanged. Earlier verification copies selected `v5.1.0` in their isolated
manifest. The current source already selects it. Copies retain the canonical provider GitHub
origin so provider-only workflow approvals receive the correct input identity.

## Installed checks

| Check | Source | Result | Retained run |
| --- | --- | --- | --- |
| Windows staged Gate, installed candidate and policy | `c08ce0f` | Green, 16 passed, 2 not applicable | `tr-027348a7d87b48b28f4169fff1fb7e3f` |
| Linux staged Gate, installed candidate and policy | `c08ce0f` | Green, 16 passed, 2 not applicable | `tr-319f9ee354604fc6abd509291ad21a15` |
| Full Linux independent pytest | `c08ce0f` | Red, 1533 passed, 59 failed, 162 errors, 66 skipped | `tr-0af804c08d7648888abf6b0a182534fa` |
| Windows staged Gate after main integration | `4878ad17` | Green, 15 passed, 1 not applicable | `tr-3cd58421ea0f45aaafb9d71816e8399e` |
| Updated provider pin and workflow expectations | `4878ad17` | Green, 2 passed | `tr-3ab1fb6b9e47498281533ea551f8b36b` |
| Linux prepared environment, expanded focused behavior | `b718b8d` | Green, 296 passed, 21 skipped | `tr-639596ac49d94e1380553b80a357522b` |
| Windows runner-component behavior | Test change committed as `b718b8d` | Green, 10 passed | `tr-6692c629b14e400a927e67bbdabb3e4d` |

The two installed-candidate Gate runs report an unchanged candidate, complete capture,
exit zero and confirmed process cleanup. They analyze the owned production, test and auxiliary Python
corpus. The preceding Linux Mypy diagnostic counted 274 source files. Gate does not execute
pytest, so these results do not establish behavioral acceptance.

The Windows platform archive at `43ef7ad` has SHA-256
`4236da615a2ad0b7cc39b18b6c147c205452a8cead507dcc1bdf279c0434612f`.
The Linux archive has SHA-256
`b588914d1c40ab6da61971d0328155ecc4f5e29ee0ce8e77cbaa721afc1eaba8`.
Linux installed-product probes passed for coverage.py 7.17.5 and pytest 9.1.1.

Task-local evidence lives under `temp/swarm-216/aggregate/`. Completed combined Gate reports
and logs are retained in `final-combined-windows-gate/` and `final-combined-linux-gate/`.
These ignored artifacts belong to the implementation workspace and are not shipped evidence.
The current Linux focused result, JUnit and log are retained in `current-linux-green/`.

## Behavioral evidence and corrections

The provider corpus correction passed 464 focused tests without skips in
`tr-136f417aed2641f0b969c7a2814b05e3`. Subsequent changes were tested separately.
The first platform correction passed 17 tests without skips in
`tr-236e9c89b6c3468c9f82875c7374fed7`.

An opt-in native-cache test initially failed with a historical-policy input. Repeating it
with the candidate policy exposed a separate Windows `WinError 267`. The fixture created
an existing extended working-directory path of 264 characters, which CreateProcess rejected.
Compact session-owned fixture names preserve the original four-byte digest and every assertion.
The repaired native selection passed three tests without skips in
`tr-2fdab8650c8b4d01916c0392344b3fe6`. Seven related Windows and pytest-basetemp tests passed
without skips in `tr-68a7c7961cbb49e78e2a680231927b3f`.

Native Linux verification exposed eight platform typing errors in three test-support files.
Precise platform exceptions repaired these errors without changing Windows API calls, policy
or test assertions. The final installed Linux Gate confirms the correction.

The original isolated provider input used a local filesystem origin. This produced five
workflow findings because provider-only approvals require the canonical GitHub origin.
Correcting the verification input resolved those findings. No workflow weakening was needed.

The first full Linux run lacked jq, Node.js and the base interpreter's build backend.
Gitleaks was installed but absent from PATH. The prepared environment installs hash-locked
setuptools 84.1.0, supplies the command prerequisites and runs as an ordinary user for
permission checks. The expanded focused run covers workflow scripts, wheel loading,
snapshot permissions, pytest routing, Python scope and environment examples.
Its 21 skips consist of 19 unavailable native-host bridge cases and two opt-in native cases.
Separate Windows evidence above covers the repaired native cases.

The inaccessible-policy test previously required every Python check to be unchecked.
The new environment-example contract explicitly returns not applicable without declarations.
The corrected test requires that exact status and retains unchecked and not-run assertions
for the remaining Python checks. Both the module's ten tests and the configured commit hook
passed. The Linux typing fixture uses its supported `QUALITY_GATE_POLICY_ROOT` override
to select the candidate's verified v5.1.0 cache.

## Consumer calibration

The read-only registry inventory locates all seven configured repositories. Historical slice
calibration remains useful but does not prove that every consumer is green under the combined
candidate. No consumer source or pin was edited.

| Consumer | Available evidence | Limit |
| --- | --- | --- |
| ARGUS_BRAIN | Six owned Python files, Ruff findings increased from 0 to 2 | Existing workflow permission finding; no activation |
| ARGUS_WEB | 82 owned Python files, Ruff findings increased from 14 to 79 | Existing typing and workflow findings; no activation |
| ARGUS_tracker_multiuser | 106 of 108 Python files owned, Ruff findings increased from 0 to 194 | Two scripts have no manifest owner; partial coverage |
| ARGUS_TG | Manifest inventory retained | Expired workflow waiver blocks analysis |
| skills | Local HEAD and manifest identity retained, 82 Python files | No combined installed-candidate calibration |
| Obsidian_English | Local HEAD and manifest identity retained, two Python files | No combined installed-candidate calibration |

The pinned-rule disposition inventory is [Ruff rule dispositions](../ruff-rule-dispositions.md).
The detailed historical Ruff calibration and its limitations are in
[Quality policy changes](../quality-policy-changes.md).

## Cost and remaining qualification

Earlier scope calibration measured three warm BRAIN Gate pairs. Baseline median was 8610 ms
and candidate median was 8891 ms, with overlapping ranges and concurrent-host variability.
That sample predates the final combined policy and does not establish its aggregate budget.
The separate Ruff sample measured a 2.377 ms increase on six files. It also cannot establish
the complete Gate budget. Final combined Gate elapsed times of 19.889 seconds on Windows
and 27.791 seconds on Linux are single observations on different platforms, not a comparison.

The required equivalent-work normal and negative or large-input alternating cost matrix is
not complete. Compliance with the 10 percent and 10 second median-overhead limits is not
claimed. The owner permits omitting redundant checks and conditional reductions in ticket
verification if aggregate code review is green. This permission does not turn missing
measurements, incomplete runs or consumer findings into passing results.

The owner subsequently instructed the implementation to stop additional `v5.0.1` verification
and comparisons. The attempted policy-only baseline warmup had completed red with ten Mypy
diagnostics in four test files under the expanded scope. No alternating samples were collected.
That incomplete comparison is retained as a limitation and will not be repeated in this task.

Complete Windows release verification also remains unavailable in this checkout. Its
calculated runtime path is 275 characters, exceeding the controller's 259-character limit.
Short isolated caches suffice for the ordinary installed Gate. System long-path support and
Git long-path support are already enabled; they do not establish that every process launch
accepts a long current directory.

The earlier complete-scope Windows test attempt exhausted the installed runner's fixed
35-minute budget without final pytest totals or JUnit. It is not a full-suite pass. The latest
Linux full-suite result includes missing jq, Node.js, Gitleaks on PATH, a missing build
backend in the base interpreter, unavailable historical release caches, and permission
tests run as root. The prepared focused rerun is green. It does not establish that every
failure in the earlier full run is repaired or that the full suite passes.
Historical-cache and repeated full-suite qualification remain omitted under the owner's
conditional reduction in verification. Publication still
requires the existing exact-source Windows and Linux product jobs and reviewed consumer rollout.

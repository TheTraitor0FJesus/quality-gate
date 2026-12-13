# Independent testing

The v5 Gate checks code quality. Pytest runs independently, using the same manifest test paths and
prepared component runtimes. [Finish direct interpreter processes](runtimes.md#storage-and-replacement)
before replacing runtimes or removing a checkout. `setup` supplies pytest and, with the v5.1.0 inventory, coverage.py;
`runtimes --json` and test-path dependency analysis keep their existing contracts. Coverage execution and reporting are outside Gate.

| Event | Quality checks | Full pytest |
| --- | --- | --- |
| Local commit | Exact staged candidate | Agent-selected development tests only |
| Feature push | Existing shared quality route when called | No automatic full run |
| PR to a non-default branch | Proposed merge and PR history | No automatic full run |
| PR to the default branch | Proposed merge and PR history | Same merge, fresh or verified baseline |
| Manual Quality Gate dispatch | Full candidate quality | All applicable tests, fresh |
| Ordinary default-branch push or merge | Candidate and newly reachable history | All applicable tests, fresh or verified baseline |
| Product verification before publication | Installed candidate audit | Exact source and candidate policy on Windows and Linux |

The pinned planner verifies the current PR base, head, merge SHA and ordered parents before
component setup. Quality and independent pytest can then run in parallel. The candidate secret
scan checks merge content; the separate base-to-merge range includes commits reachable through
the head even when their changes disappear from the final tree. A missing or stale merge requires
a new run. The required aggregate rechecks the PR and accepts a skipped test job only when the
event or the verified plan calls for it. A failed, cancelled or missing mandatory job blocks success.

Both the [provider](../.github/workflows/quality.yml) and [managed caller](../templates/quality.yml)
isolate metadata edits from active checks. Superseding code and retarget events still compete for
the PR slot. An unfinished run cannot establish success. Each push and manual dispatch gets its
own slot: cancelling an earlier push could leave a gap between verified history ranges.
Push detection scans the entire previous-tip-to-candidate range, even when both trees match.
For a force push, the same range includes all commits newly reachable from the new tip.
Shallow history or an unavailable previous tip blocks the result as incomplete;
restore complete history and perform a full audit. This detection does not enforce branch protection.

### When Python can be reused

[Python input selection](../quality_gate/adaptive.py) keeps every Git path and mode. It omits
only the contents of conventional, non-executable documentation outside declared Python inputs
and eligible declared web assets. A rename, addition, deletion, mode change, mixed Python change,
fixture, unknown input or configuration change invalidates the comparison. Repository, documentation,
web and secret checks retain their own applicability. A fresh Python route runs all applicable
components and declared selections, not just changed tests.

Local commits use [authenticated evidence](verification-evidence.md), never Actions results.
The [CI planner](../quality_gate/ci_plan.py) instead checks successful Actions runs and individual
job conclusions for the same base, pinned provider and offline Python context. An eligible full
run on the default branch via **Actions → Quality Gate → Run workflow**, or a verified earlier
PR run with the managed caller, can establish the baseline. A fresh default-branch push
can establish the next baseline too. Direct pushes have no size exemption. Only dependency-free Python 3.12
consumers with matching hosted Linux image and interpreter identity are eligible. Every component
must have owned analysis targets. When tests apply, the planner also requires a bounded, closed
set of simple Python modules without imports, dynamic calls, test configuration or hooks.
For example, a test reading README.md requires fresh pytest even for a README-only change.
Custom dependencies,
documentation adapters, uncertain provenance and unavailable Actions metadata select fresh checks.
Private repositories without access to past job conclusions run fresh under the existing read grants.
For a metadata edit, both fresh jobs must attest the same proposed merge SHA, PR number,
target, base, head, complete tree fingerprint and execution context for exact reuse. For a merge
or squash, the previous tip must be the first parent, and GitHub must identify one merged PR
whose merge commit is the pushed SHA. Both jobs must still agree on the verified merge and
match the same inputs, including the complete pushed tree. A prior head-only check cannot supply
this evidence. Independent ordinary documentation reuse remains subject to the Python input
comparison above. The planner reports the source run and prior job duration, not measured savings.

No downloaded test report or local evidence authorizes a CI skip. If the proof changes after selection,
retry with fresh verification. Manual dispatch ignores earlier results; it does not replace full-history
audit or installed-product qualification.

### Provider and independent execution

For the Quality Gate provider, quality CI uses the candidate engine through
`scripts/release_adapter.py bootstrap-check` with the manifest's published policy. Local commit
hooks use the installed engine. When engine behavior changes, a passing installed-engine hook
does not establish that the candidate bootstrap checks pass, even with the same policy release.
The lightweight `Quality Gate` aggregate retains the existing required-check name and requires both
quality and behavioral verification for default-target PRs and default-branch pushes. Strict up-to-date protection prevents reuse after a base change.
The workflow also checks merge parents and rechecks current PR identity before reporting success.
A retargeted PR requires a fresh check. Callers with explicit activity lists must include `edited`.

`quality_gate.pytest_ci` runs every applicable Python component and every declared test path, without
affected-test selection or environment provisioning. Assertion failures, collection errors, empty
or entirely skipped mandatory selections, unavailable runtimes, interruption, timeout and missing or
inconsistent JUnit evidence prevent success. Explicit `tests_applicable = false` components produce
`not_applicable` with their declared reason. Supplemental non-pytest runners retain their separate
execution ownership.

## Background-error warnings

The local test runner and `quality_gate.pytest_ci` apply the same three native pytest `-W` filters
to each applicable test process:

```text
error::pytest.PytestUnhandledThreadExceptionWarning
error::pytest.PytestUnraisableExceptionWarning
error:coroutine ':RuntimeWarning
```

The first two filters fail on unhandled thread exceptions and unraisable exceptions. The third uses
the literal message prefix `coroutine '` to catch Python's unawaited-coroutine `RuntimeWarning`.
Pytest's [`-W` message field](https://docs.pytest.org/en/stable/how-to/capture-warnings.html) uses a
case-insensitive literal prefix. The `filterwarnings` configuration uses a regular expression, so
these forms are not interchangeable. The real pinned runtime tests exercise the emitted coroutine
warning.

Other `RuntimeWarning` and deprecation warnings keep pytest's existing behavior. Tests may still
inspect expected warnings with `pytest.warns`. A test's `filterwarnings` mark has priority over the
command-line filters and can override one for that test; agent instructions prohibit using that
override to hide these warnings. The policy only acts on warnings pytest observes before its
process exits. It cannot detect an error that Python or a test suppresses before pytest observes it,
or a background event that occurs after the test process exits. Fix the underlying cause.

The verifier checks out the requested HEAD into a temporary Git worktree before starting pytest. This
keeps ignored or other local-only files out of test imports while leaving prepared runtimes and
published evidence in their separate cache and output locations. The original checkout and the test
worktree are both checked against the requested source SHA.

CI uploads `result.json`, per-component logs and JUnit reports. The result records source SHA,
engine version, policy release, manifest digest, component arguments, exit codes and totals. Source
changes during testing invalidate the result. These records explain the test job; they do not replace
the required job's actual Actions conclusion or authorize publication.

`pytest_junit.py` gives each subtest report a distinct identity before pytest's JUnit writer
processes it. This retains individual subtest records as well as their parent test and lets the
verifier compare suite totals with complete records, including under pytest 9.2. The verifier
keeps `reason: junit_unavailable` for unusable evidence and adds `junit_error` identifying
`read`, `parse`, `size`, `dtd`, `write` or `validation`. Its bounded `detail` gives a recovery action
without XML content, paths or underlying exception text. Only redacted reports enter CI artifacts.

Both the reusable workflow and its callers require `contents: read` and `pull-requests: read`.
The latter lets the built-in token recheck current PR metadata on private same-repository PRs.
An explicit job-level permissions mapping replaces the workflow mapping and must grant both.
Unavailable metadata remains blocking.

For local development, agents choose focused, expanded or full tests under the global instructions
and use the existing test-runner CLI. A successful Gate alone does not prove behavior. See
[operations](operations.md) for Gate commands and [release verification](release.md) for product tests.

## Coverage provider handoff

The v5.1.0 inventory adds coverage.py 7.17.5. Availability on a machine still requires
the verified release and a prepared runtime; source declarations do not establish publication. Earlier inventories, including
v5.0.0 and v5.0.1, do not supply coverage. Runtime identity and readiness retain their existing
meaning; readiness alone does not prove coverage availability under an older policy.

The release lock supplies Windows x64 and Linux x64 coverage wheels for CPython 3.12,
matching the existing product build seams. Coverage itself requires Python 3.11 or newer.
An incompatible interpreter or artifact fails existing offline policy/tool installation.
Setup does not substitute a downloaded coverage version.

For a policy that supplies coverage, setup checks the installed distribution version after
consumer dependencies and before publishing a ready runtime. A conflicting dependency input
fails preparation with the required version and a recovery action. Repeat setup also checks
the pin in an existing runtime. Policies without coverage retain their existing setup behavior.

To qualify a candidate, retain its source SHA, platform archive SHA-256 and version.
Use an isolated manifest-backed project and a separate cache under the repository's `temp/`.
Select `v5.1.0` in that project's manifest, sync its platform archive, then run `setup` and
`doctor` with the same `--cache-dir`. Use `runtimes --json --cache-dir <cache>` to obtain the
exact selected interpreter. Invoke that executable directly:

```text
<python_executable> -m coverage --version
<python_executable> -m pytest --version
```

Record both versions, the executable path and the candidate identities for local runner
integration. Product verification performs these probes before audit and independent full pytest.
Version probes do not measure coverage or execute tests. The independent local runner owns
future coverage flags, measurement and reporting.

Sync rejects missing or corrupt inventory; setup reports incompatible tooling. Restore the
matching archive and interpreter and repeat explicit preparation. After publication, adopt
the verified policy/workflow pair through [consumer setup](consumer-setup.md). Candidate
verification does not authorize consumer updates. Rollback restores both pins together;
historical release caches remain unchanged.

## Local agent verification

For parallel testing with the new runtime format, set `QUALITY_GATE_TEST_PARALLEL=1` during
setup and verification. Setup installs the provider's pinned `test-parallel` extra before it records
the installation. With the older v5.2.0 engine, install `.[test-parallel]` using the prepared
interpreter returned by `quality-gate --root . runtimes --json`.

With pytest-xdist installed, a full selection of this repository's `tests` directory uses the worker
limit in [pyproject.toml](../pyproject.toml), capped by the available CPU count. Module groups stay on
one worker to reuse their fixtures.
Focused file and node selections stay sequential. Nested pytest projects do not inherit this default.
Explicit pytest `-n` settings take precedence, including `-n 0` for sequential diagnosis. Collection-only
and debugger runs also stay sequential. Without pytest-xdist, pytest retains sequential execution.
This extra adds parallel test tooling without upgrading the prepared pytest or policy tools. It does
not change the published policy inventory or provision dependencies during verification. Each worker
keeps its own mutable fixtures and temporary paths.
The provider's full pytest CI job selects this extra during setup. The shared workflow leaves it
disabled for consumers.

Resolve CODEX_HOME from the environment, falling back to `.codex` under the OS user
profile. From the repository root, read the installed runner's help and contract:

```text
python <CODEX_HOME>/tools/test_runner/cli.py --help
python <CODEX_HOME>/tools/test_runner/cli.py contract
python <CODEX_HOME>/tools/test_runner/cli.py run --help
```

Use a path or node ID for direct behavioral verification first. Full scope runs
all applicable declared pytest selections. Use quality-gate scope only when a
standalone staged Gate is explicitly required; authorized commits run it through
the hook. Documentation-only changes do not require pytest unless they affect
tested behavior. The installed runner currently has no documentation-only scope.

Accept only a complete result for the requested canonical repository, scope and
snapshot, with every required stage completed, an exit code, confirmed cleanup,
readable retained logs and an unchanged candidate. A run ID alone is insufficient.
The runner's current public contract owns exact fields and recovery.

## Documentation verification

The shared [documentation checks](documentation-checks.md) validate Markdown paths and fragments,
manual Reference coverage and deterministic cross-links, static examples and published URL
compatibility according to the declared scope. Common required-document and component-path checks
remain independent. Gate does not execute examples or establish behavioral success.
Concept relevance, prose and complete conceptual cross-linking remain review responsibilities.
The contract describes project integration limits and explicit not-applicable reasons.

Windows and Linux installed-candidate qualification remains part of the existing merged-source
release workflow. Local focused fixtures and a PR check do not establish publication or fleet activation.

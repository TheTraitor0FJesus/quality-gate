# Architecture map

Use this map to find subsystem owners and follow cross-component routes. Code and executable configuration define behavior.

## Subsystems

- **CLI and command routing** — `quality_gate/cli.py` owns the public command parser and dispatch. It routes working-tree edit commands through `edit_cli.py`, and runtime inventory through `runtime_cli.py`; the latter inspects prepared environments via `RuntimeManager` without provisioning. Full checks and audits enter `runner.py`.
- **Manifest and results** — `contracts.py` parses and validates `quality-gate.toml`; `contract_models.py` defines manifest and verdict data, with `contract_inputs.py` and `contract_supplemental.py` handling input validation. `reporting.py` renders the resulting verdict. Keep behavior details at these code owners.
- **Gate execution** — `runner.py` exposes the Gate interface; `runner_snapshot.py`, `runner_process.py`, `runner_dependencies.py`, `runner_python_checks.py`, `runner_python_tools.py` and `runner_web.py` implement checks. `runner_python_tools.py` derives pinned Ruff and mypy cache compatibility from `verification_evidence.engine_identity()` and leases namespaces through `native_cache.py`. `operation.py` owns the shared deadline, observations and cleanup. `snapshot.py` builds staged candidates, `snapshot_io.py` supervises their filesystem phases, and `admission.py` and `temp_workspace.py` own admission and workspace lifetimes.
- **Independent testing** — `pytest_ci.py` runs complete declared pytest selections using prepared runtimes and records source-bound evidence. `pytest_junit.py` owns the pytest entrypoint that retains distinct subtest records for strict JUnit validation. Shared CI and installed-artifact verification call this route outside `runner.py`. `ci_candidate.py` checks current PR identity for the required CI result.
- **Policy and Python environments** — `distribution.py` verifies and selects immutable policy releases. `launcher.py` prepares the selected policy and component environments; `runtime.py` fingerprints, inspects, and creates those environments. `runtime_cli.py` reports their current state without calling the creation path. `hooks.py` implements the native Git hook protocol, and `hook_setup.py` safely installs managed wrappers. See [runtime command behavior](runtimes.md) when working on runtime discovery.
- **Working-tree edit commands** — `edit_cli.py`, `edit_protocol.py`, `edit_process.py`, and `edit_worker.py` form the shared request, supervision, and worker boundary. `edit_check.py`, `edit_types.py`, `edit_secrets.py`, and `edit_integrity.py` own the mode implementations. See the [Ruff](edit-check.md), [typing](edit-types.md), [secret](edit-secrets.md), and [integrity](edit-integrity.md) interfaces for caller contracts. These commands do not use the full Gate's staged-candidate orchestration; trace a mode from `cli.py` to its worker implementation before changing it.
- **CI release verification** — `.github/workflows/quality.yml` owns separate quality and pytest jobs with a stable required aggregate. `.github/actions/prepare/action.yml` prepares each job independently. `ci_release.py` and `release_contract.py` validate the downloaded policy release before use. `.github/workflows/parity.yml` runs the platform parity jobs, and `ci_parity.py` compares their results.
- **Consumer workflow migration** — `consumer_rollout.py` selects consumer migrations through `release_rollout.py`, which owns managed PR updates; `release_rollout_merge.py` plans merges of normalized settings and user changes before branch publication; `consumer_workflow.py` owns structural caller discovery and document transformations from the same parsed input. `workflow_yaml.py` provides strict YAML loading. `integrity_workflow_parser.py` exposes the same in-memory layout check to disk-based integrity and generated v5 callers before rollout writes.
- **Publication** — `publication.py` owns publication decisions and validation; `publication_cli.py` is the local entry point, and `publication_flow.py` composes preparation, producer, image, and release operations from the focused `publication_*` modules. Read [the shared publication interface](publication.md) and [publication recovery](publication-recovery.md) before changing those boundaries.
- **Read-only product verification** — `product_verification.py` validates content and transport separately; `scripts/release_build.py` and `scripts/release_adapter.py` produce candidate evidence. Read [the product contract](product-verification.md) before wiring PR checks.
- **Product release** — `release.py` handles local candidate verification, `release_audit.py` owns the self-hosted audit and runtime-tooling launchers and shared temporary cache boundary, `release_static_diagnostics.py` keeps allowlisted Mypy and Ruff details, and `release_diagnostics.py` retains bounded failures after temporary workspace cleanup; `.release/` holds the version, notes, and publisher declarations. Read [the release contract](release.md) when changing release preparation or validation.

- **Verification evidence** — `verification_evidence.py` stores authenticated outcomes; `evidence_identity.py` defines identities, and `evidence_candidate.py` binds staged modes and working bytes. `runner_ruff.py` and its helpers reuse eligible per-file results within the operation deadline. See [the evidence protocol](verification-evidence.md).

- **Codex Python Quality hook** — `codex_hooks/` is the canonical checkout-only source for the shell event coordinator, Python checks, and Post-edit handler; its tests are declared as the `codex-hooks` Python component in `quality-gate.toml`. Codex registrations point directly into this directory, while per-user settings and installation receipts remain under the active `CODEX_HOME`. The hook source is excluded from the published wheel. See [the Windows operating guide](../codex_hooks/README.md) for installation and operation.

## Principal flows

- **Local check or audit** — `cli.py` → `runner.py` → local admission (skipped in CI) → `temp_workspace.py` → `snapshot.py` → `snapshot_io.py` for supervised snapshot filesystem phases → manifest, repository, lesson, policy, web, and Python checks → `reporting.py`. `audit` uses the same runner path and requests complete-history and lesson-readiness checks.
- **Setup and runtime inspection** — `setup` → `launcher.py` → selected immutable release in `distribution.py` → component environments in `runtime.py`. `runtimes --json` → `runtime_cli.py` → release verification and `RuntimeManager.inspect`; it is read-only.
- **Reusable CI check** — `quality.yml` verifies and selects the manifest's immutable policy release, prepares declared Python versions, then invokes the Gate against the candidate commit. The independent pytest job checks the proposed merge, and the required aggregate combines their results. Provider bootstrap setup uses `scripts/release_adapter.py`.
- **Shared publication** — publication entry point → `publication_flow.py` → focused preparation and publication operations. Provider activation and recovery contracts are documented in [the release guide](release.md) and [publication recovery](publication-recovery.md).

## Codex hook interactions

- **Codex edit checks** — shell `PreToolUse`/`PostToolUse` registrations invoke
  `codex_hooks/_shared/quality_coordinator.py`; the `apply_patch` Post-edit registration
  invokes `codex_hooks/python_quality/post_edit_checks.py`. The coordinator reads the
  user-selected checks from `CODEX_HOME/hooks/_shared/python-quality.json`, and its
  managed receipt also remains in `CODEX_HOME`. A receipt with `paused: true` makes
  both registered entry points return silently before reading events or running checks.
  Supported reinstall/prepare/activate preserves an existing user pause.
  Findings require an in-scope fix; the hook checks the next edit automatically.
  A completed failed shell call with valid paired snapshots and no observed file changes
  needs no edit verification and emits no attribution warning. Partial changes from a failed
  call and missing completion or snapshot evidence remain unchecked.
  Unchecked feedback preserves known recovery identifiers and the host-owned repository
  and input paths; these paths identify the requested scope, not an exact failing file.
  Incomplete verification requires
  immediate user reporting with available safe diagnostic context. Previously authorized
  diagnosis or repair continues within its agreed scope without repeated approval for the
  same unresolved condition; otherwise the task pauses for user instructions.
  Clean, pending and inapplicable results remain silent.
  Keep this checkout source available at
  the paths stored in the user's `hooks.json`.
  A security-blocking Pre response discards its own shell snapshot, because the
  rejected tool call cannot deliver the matching Post event.
  Shell capture/read transitions wait within the original caller deadline when a live
  peer holds their state lock; other transactions keep the default 100 ms acquisition limit.
  Captures retain session, turn and call identities. Main-thread Stop and
  Interrupt clean their turn's captures only after command completion is confirmed;
  Interrupt uses bounded cancellation rather than Stop's result drain.
  `quality_completion.py` isolates structured-output, JSONL and optional read-only
  host-history adapters. The bounded history query follows host-recorded started
  subagents because their hook session identity belongs to the parent while command
  records belong to the child. Exact turn/call/cwd checks remain required.
  Unknown storage preserves ownership. A new Pre may reclaim
  legacy captures only after both command and turn completion are confirmed.
  An explicitly failed launch without a host exec session may be reclaimed within
  the same turn; missing process metadata does not establish that exception.
  If an exact terminal turn has no item for a captured call, its snapshot moves to
  events/unconfirmed, allowing a fresh baseline. An unchecked warning is emitted only
  when its baseline differs from the new snapshot or cannot be compared, without
  claiming verification or process termination for the earlier call.
  SubagentStop preserves parent-turn captures; SessionEnd retains session cleanup.
  Shell snapshots exclude the root `temp/` and legacy `.quality-gate-edit-*`
  workspace directories, so concurrent checks do not become attributed edits.
  Overlapping shell calls keep separate captures and mark their observations
  concurrent. The coordinator checks the observed content with all selected
  readers and skips its foreground writer for that ambiguous scope. Observed
  changes do not establish exclusive authorship. Native-history paths are
  checked for unsafe links before canonicalizing Windows aliases for ownership.
  When the Gate secret reader is disabled, builtin protection remains synchronous.
  The existing heavy-security opt-in queues Semgrep/detect-secrets as the internal
  legacy_security reader in the same background lifecycle. Tool errors without
  real findings remain unchecked; real findings fail. The legacy reader verifies
  captured bytes again after scanning.
  Worker recovery preserves deadline and cancellation reasons when analysis or
  result publication exhausts its budget; those outcomes remain unchecked.


## Related guidance

- [Quality policy changes](quality-policy-changes.md) for changes to shared quality behavior.
- [Lessons](lessons.md) for the lesson format and maintenance rules.

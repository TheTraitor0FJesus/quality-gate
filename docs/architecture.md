# Architecture map

Use this map to find subsystem owners and follow cross-component routes. Code and executable configuration define behavior.

## Subsystems

Start at the owner below. Allowed imports are direct, not transitive. All packages may
import their own modules and read the package version. The [architecture test](../tests/test_architecture.py)
checks the edges and cycles independently of Gate. A new cross-package import needs a
corresponding contract here; move shared types down rather than importing a caller.

| Package | Start here | May also import |
| --- | --- | --- |
| core | [Manifest](../quality_gate/core/contracts.py), [models](../quality_gate/core/contract_models.py), [Python ownership](../quality_gate/core/python_scope.py), [release inventory](../quality_gate/core/release_contract.py) and [edit protocol](../quality_gate/core/edit_protocol.py) | none |
| process | [Operation deadline](../quality_gate/process/operation.py), [subprocesses](../quality_gate/process/edit_process.py), [workspace](../quality_gate/process/temp_workspace.py), [snapshot](../quality_gate/process/snapshot.py), [native cache](../quality_gate/process/native_cache.py) | core |
| environments | [Policy acquisition](../quality_gate/environments/distribution.py), [preparation](../quality_gate/environments/launcher.py), [runtime](../quality_gate/environments/runtime.py), [analysis inputs](../quality_gate/environments/edit_inputs.py) and [evidence](../quality_gate/environments/verification_evidence.py) | core, process |
| publishing | [Release edits](../quality_gate/publishing/release_prepare.py), [publication flow](../quality_gate/publishing/publication_flow.py), [product verification](../quality_gate/publishing/product_verification.py) | core, process |
| checks | [Integrity](../quality_gate/checks/integrity.py), [documentation](../quality_gate/checks/documentation_checks.py), [secret scans](../quality_gate/checks/secrets.py), [workflow validation](../quality_gate/checks/integrity_workflow_release.py) reads publisher configuration | core, process, environments, publishing |
| editing | [Worker](../quality_gate/editing/edit_worker.py), [Ruff](../quality_gate/editing/edit_check.py), [typing](../quality_gate/editing/edit_types.py), [secrets](../quality_gate/editing/edit_secrets.py), [integrity](../quality_gate/editing/edit_integrity.py) | core, process, environments, checks |
| ci | [Plan](../quality_gate/ci/ci_plan.py), [reuse inputs](../quality_gate/ci/ci_inputs.py), [release verification](../quality_gate/ci/ci_release.py) and [bootstrap cache](../quality_gate/ci/ci_preparation.py) | core, process, environments, checks |
| execution | [Gate orchestration](../quality_gate/execution/runner.py), [Python](../quality_gate/execution/runner_python_checks.py), [web](../quality_gate/execution/runner_web.py), [dependency checks](../quality_gate/execution/runner_dependencies.py) | core, process, environments, checks, editing, ci |

The package root is the outer layer: [public exports](../quality_gate/__init__.py),
commands and their installation, Git, CI and release adapters. Subsystems do not call
back into these adapters. The [Python API](python-api.md) lists supported imports.

## Principal flows

- [CLI](../quality_gate/cli.py) → Gate orchestration → isolated index snapshot → checks →
  [reporting](../quality_gate/core/reporting.py). [Edit commands](../quality_gate/edit_cli.py)
  instead dispatch a working-tree worker. For reuse, distinguish [staged evidence](verification-evidence.md)
  from [edit evidence](edit-check-evidence.md). Probe environments belong to
  [environments](../quality_gate/environments/probe_environment.py), not the runner.
- [Git hooks](../quality_gate/hooks.py) and the [launcher](../quality_gate/install.py)
  select a verified release. [Engine setup](../quality_gate/install_engine.py) uses the
  [storage transaction](../quality_gate/environments/runtime_storage.py); [runtime inspection](runtimes.md) does not provision.
- Native leases use [namespace storage](../quality_gate/process/cache_namespace.py) and
  [maintenance](../quality_gate/process/cache_maintenance.py). [Worker requests](../quality_gate/process/cache_protocol.py)
  supervise [source staging](../quality_gate/process/cache_source.py) under the operation budget.
- [Reusable CI](../.github/workflows/quality.yml) checks [parents](../quality_gate/ci_parents.py)
  and [PR identity](../quality_gate/ci_candidate.py). [Preparation](../.github/actions/prepare/action.yml)
  precedes [Gate](../quality_gate/ci_check.py) and [independent tests](../quality_gate/pytest_ci.py).
  See [testing](testing.md) for focused checks, full verification and reuse.
- [Bootstrap builder](../scripts/build_bootstrap.py) includes nested Python sources.
  [Wheel packaging](../pyproject.toml) also ships policy data. Follow [release](release.md)
  for [installed verification](../quality_gate/release.py), [publication](publication.md)
  and separate [rollout](../quality_gate/release_rollout.py). See [recovery](publication-recovery.md)
  for failed publication.

## Contracts and decisions

- Before changing cleanup, deadlines, telemetry, hooks or native caches, read the
  affected [internal execution contract](internal-contracts.md).
- Before changing local admission or wrapper budgets, read [local queue](local-gate-queue.md).
- Before changing result reuse, read [verification evidence](verification-evidence.md)
  and [edit-check reuse](edit-check-evidence.md).
- For vocabulary, use the root [glossary](../GLOSSARY.md).

Before changing release selection or consumer adoption, read
[ADR 0001](adr/0001-pin-immutable-policy-and-workflow.md).
Before changing candidate construction or proposing working-tree verification for
local Gate, read [ADR 0002](adr/0002-check-the-index-through-an-isolated-snapshot.md).
Before changing Gate's test execution boundary or the required CI test route, read
[ADR 0003](adr/0003-keep-behavioral-tests-outside-gate.md).
ADRs record rationale; current behavior remains defined by code and tests.

## Related guidance

- [Quality policy changes](quality-policy-changes.md) for changes to shared quality behavior.

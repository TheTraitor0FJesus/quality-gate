# Runtime inventory command

See [concepts](concepts.md) for engine selection, candidate identity and verification evidence.

`quality-gate runtimes --json` reports existing Python environments declared by a repository's
`quality-gate.toml`. Pass `--root <repository>` outside the repository and `--cache-dir <path>` only
when inspecting a non-default Quality Gate cache:

```text
quality-gate --root <repository> runtimes --json
```

The command is read-only. It validates the manifest, verifies the exact selected policy release,
and inspects each component's exact runtime identity using the same fingerprint and paths as
Quality Gate setup. An available runtime matches its recorded installation files, including the interpreter.
Inspection does not start the cached interpreter. It does not select or
quarantine policy entries, create cache directories, prepare environments, install dependencies,
run tests, or create a temporary workspace.

## Shared environments

Two components can report the same executable. Setup shares an environment within one repository
when the policy, Python installation and dependency inputs match. Test paths, component names and
timeouts do not split a shared environment. Each component still has its own test process and results.
Setup keeps local projects and ambiguous requirements separate by component.

## Storage and replacement

On Linux, each checkout, including the main checkout and every linked worktree, owns its
prepared runtimes under the ignored root `temp/quality-gate-runtimes/`. Keep `/temp/` in
`.gitignore`. Setup needs writable local storage with directory locks and user extended attributes.
There is no global fallback. Staged checks and independent pytest use the owning checkout's
environments, not a second installation in the source snapshot.

Run `quality-gate setup` in each worktree after upgrading the engine or changing dependencies.
Existing worktree-creation automation can keep calling setup. It reuses intact installations,
validates replacements before switching, and removes generations no longer referenced by any
declared component, even after removal of the last Python component. If installation fails, the
previous selection survives but does not satisfy different inputs. Retry setup after interruption.
If cleanup is blocked, restore access or move ambiguous entries aside after checking ownership.
Do not install packages into a prepared environment. For damaged files, stop users and move the
affected environment aside before repeating setup. Verify with `quality-gate doctor` and the
[inventory](#runtime-inventory-command).

**Direct interpreter users:** finish all processes using an environment before replacement setup
or worktree removal. Inventory does not reserve the reported path. Removing the worktree removes
its default runtimes.

The policy cache and native tool caches keep their existing locations. Setting `XDG_CACHE_HOME`
alone does not move ordinary prepared runtimes. For deliberate isolation, pass the same
`--cache-dir` to sync, setup, doctor and inventory. This puts prepared runtimes under
`managed-runtimes/` in that cache, separated by checkout. The caller owns that cache's lifetime.
Installed-product qualification binds `QUALITY_GATE_ISOLATED_CHECKOUT` to the absolute resolved
source root alongside its temporary cache home so even commands without a cache option use the
isolated storage for that checkout.

## Retire the legacy cache

The engine never deletes legacy global runtimes. After all old-engine operations and users of
their interpreters have finished, you may manually remove only the old `runtimes/` directory
under `$XDG_CACHE_HOME/quality-gate/` (by default `~/.cache/quality-gate/`). Keep releases,
native tool caches and other entries. Older engines will need setup again after this removal.

## Schema 1

The command writes exactly one JSON object to stdout. Diagnostics for an unavailable result go to
stderr. Components remain in manifest order, including ready components when another component or
the selected policy is unavailable.

```json
{
  "schema": 1,
  "engine_version": "4.8.0",
  "root": "/absolute/repository/path",
  "policy": {
    "release": "v4.7.0",
    "available": true,
    "reason_code": null,
    "reason": null
  },
  "components": [
    {
      "name": "service",
      "path": "src/service",
      "python_version": "3.12",
      "available": true,
      "python_executable": "/absolute/cache/path/python",
      "reason_code": null,
      "reason": null
    }
  ],
  "error": null
}
```

For unavailable components, `python_executable` is `null`, and `reason_code` and `reason` are
non-empty strings. Defined component reason codes are `runtime_missing`, `runtime_stale`,
`runtime_state_corrupt`, `runtime_state_unreadable`, and `runtime_inputs_unavailable`. Policy reason
codes are `invalid_release`, `release_unavailable`, and `release_mismatch`. A repository-level
error uses an empty `components` array, `policy: null`, and an `error` object containing
`reason_code` and `reason`; current codes are `root_not_found`, `repository_not_found`,
`manifest_invalid`, and `inspection_failed`.
If the command cannot resolve the current directory, `root` is `null`. It cannot report an absolute
path without querying that directory again.

Exit code `0` means the selected policy is verified and every declared Python runtime is ready.
Exit code `2` means at least one prerequisite is unavailable or the repository could not be
inspected. Partial inventories still use exit code `2` and include every component that could be
read. Argparse uses its standard exit code `2` for invalid command-line arguments; such a parsing
failure does not emit a result object. `--help` is handled by argparse and has no side effects.

Consumers must require a Quality Gate engine release that supports `runtimes --json` with schema
1. `engine_version` identifies that engine, independently of the manifest's policy release; do not
infer support from the policy version alone.

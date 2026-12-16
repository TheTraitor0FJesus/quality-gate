# Quality Gate

## Task routes

Before acting, read the matching guidance:

- From the repository root, read `quality-gate --help` before choosing a Gate command and its
  subcommand `--help` before first use. Prefer the CLI over manual installation. For interpreter selection, use
  `quality-gate --root <repository> runtimes --json`.
- Unfamiliar code: [architecture](docs/architecture.md).
- Cleanup, deadlines, telemetry, native hooks or caches: [internal contracts](docs/internal-contracts.md).
- Manifest fields: [manifest reference](docs/manifest.md).
- Python ownership or analyzer selection: [scope contract](docs/consumer-setup.md#account-for-python-analysis-files).
- Runner, shared tool policy, manifest contract or reusable quality CI changes:
  [policy change guide](docs/quality-policy-changes.md).
- Commit-hook verification or recovery: [operations](docs/operations.md).
- Behavioral verification or CI test routes: [testing](docs/testing.md).
- PR preparation, public contract changes or release setup: [release contract](docs/release.md).
- Shared publication, consumer wiring or recovery: [publisher interface](docs/publication.md).
- Domain terminology: [glossary](GLOSSARY.md).

## Repository rules

- Keep `quality-gate.toml` component, test-path and development-requirements declarations aligned
  with Python additions, moves and removals in the same change.
- Keep Ruff/mypy policy and quality CI shared in Quality Gate; use those sources rather than
  consumer-local overrides or duplicate quality jobs.
- Update the architecture map when code changes invalidate its navigation.
- Record escaped defects using the [lesson format](docs/lessons.md).
- Wait for full test runs to finish without progress polling or intermediate log inspection,
  unless explicitly requested. Inspect retained artifacts after failure.
- Fix unhandled thread exceptions, unraisable exceptions and unawaited coroutines at their source;
  never hide them with warning filters or deleted, skipped, xfailed or weakened tests.

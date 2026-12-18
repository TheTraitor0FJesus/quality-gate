# Quality Gate

Quality Gate is a Python 3.11+ CLI that applies one quality contract in local Git
hooks and GitHub CI. It checks staged content with tools from an immutable policy
release. In v5, pytest runs independently. See [independent testing](docs/testing.md).

## First check

Quality Gate supports Linux x86-64 execution, including WSL and Linux containers.
Native Windows and macOS are unsupported; ARM64 distribution is not currently supported.
On Linux x86-64, start with Git and Python 3.11+ with venv and ensurepip. Use a
[provider release](https://github.com/TheTraitor0FJesus/quality-gate/releases) that lists
`quality-gate.pyz` alongside the Linux ZIP. Download the zipapp over HTTPS from the exact
immutable release. Compare its SHA-256 with the digest shown by GitHub for that asset;
stop if the digest is missing or differs. Do not use a checksum from inside the download.

```text
sha256sum quality-gate.pyz
```

Only after verification, run from the download directory:

```text
python3 -IS quality-gate.pyz
export PATH="$HOME/.local/bin:$PATH"
quality-gate install
```

Keep that PATH setting in your shell profile if needed. Run this bootstrap once when
migrating from a launcher without self-update. After that, [install](docs/cli.md#install)
updates both the launcher and the engine. Repeat bootstrap only for repairs.
Ensure each component's Python version is available before setup.

1. Copy the [manifest template](templates/quality-gate.toml) to your repository root.
   Replace `REVIEW_REQUIRED`, select domains, and declare component and test paths.
   Ignore `/temp/` in your repository.
2. From that repository root, prepare the release and runtimes:

   ```text
   quality-gate --help
   quality-gate setup --help
   quality-gate setup
   quality-gate doctor --help
   quality-gate doctor
   ```

3. Stage your files and run the [check command](docs/cli.md#check):

   ```text
   git add <changed-paths>
   quality-gate check --help
   quality-gate check
   ```

Exit code 0 means the required quality checks succeeded. It does not establish that
behavioral tests passed. For unavailable prerequisites, follow
[recovery](docs/operations.md#interpret-and-recover-an-unavailable-result).

## Add CI

Follow [consumer setup](docs/consumer-setup.md#add-quality-gate) to copy the workflow
caller and pin a compatible full provider SHA. On a default-target PR, the shared
workflow verifies quality and behavior separately on the proposed merge. The required
`Quality Gate` aggregate enforces the [selected checks](docs/testing.md#when-python-can-be-reused). Local hook installation belongs to the host
configuration. See [hook boundaries](docs/internal-contracts.md#native-hooks).

## Find documentation

| Need | Start here |
| --- | --- |
| Understand engine, policy, candidates and results | [Concepts](docs/concepts.md) and [glossary](GLOSSARY.md) |
| Find a command or option | [CLI reference](docs/cli.md) |
| Call package exports from Python | [Python package reference](docs/python-api.md) |
| Configure or update a consumer | [Consumer setup](docs/consumer-setup.md) and [manifest reference](docs/manifest.md) |
| Recover a local check or inspect timings | [Operations](docs/operations.md) |
| Integrate working-tree feedback | [Edit interfaces](docs/cli.md#working-tree-interfaces) |
| Find code owners and guarantees | [Architecture](docs/architecture.md) and [internal contracts](docs/internal-contracts.md) |
| Change shared policy | [Policy change guide](docs/quality-policy-changes.md) |
| Verify behavior | [Independent testing](docs/testing.md) |
| Prepare or recover publication | [Release procedure](docs/release.md), [publisher interface](docs/publication.md), [recovery](docs/publication-recovery.md) |
| Understand automation | [Integrations](docs/integrations.md) |

Agents begin at [AGENTS.md](AGENTS.md). The Python component lives in
[quality_gate/](quality_gate/), release adapters in [scripts/](scripts/), and tests in
[tests/](tests/).

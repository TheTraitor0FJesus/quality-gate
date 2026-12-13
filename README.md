# Quality Gate

Quality Gate is a Python 3.11+ CLI that applies one quality contract in local Git
hooks and GitHub CI. It checks staged content with tools from an immutable policy
release. In v5, pytest runs independently. See [independent testing](docs/testing.md).

## First check

Start with Git, an installed Quality Gate CLI, the Python versions declared by your
components and a published platform archive from the
[release assets](https://github.com/TheTraitor0FJesus/quality-gate/releases).
This quick start assumes your environment has installed the CLI.

1. Copy the [manifest template](templates/quality-gate.toml) to your repository root.
   Replace `REVIEW_REQUIRED`, select domains, and declare component and test paths.
   Ignore `/temp/` in your repository.
2. From that repository root, prepare the release and runtimes:

   ```text
   quality-gate --help
   quality-gate validate --help
   quality-gate validate
   quality-gate sync --help
   quality-gate sync --source <platform-release-archive> --version <policy-release>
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
| Record a defect that escaped Gate | [Lessons](docs/lessons.md) |
| Understand automation | [Integrations](docs/integrations.md) |

Agents begin at [AGENTS.md](AGENTS.md). The Python component lives in
[quality_gate/](quality_gate/), release adapters in [scripts/](scripts/), and tests in
[tests/](tests/).

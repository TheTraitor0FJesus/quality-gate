# Manifest reference

The repository-root `quality-gate.toml` selects the shared contract. See
[engine and policy selection](concepts.md#engine-and-policy-selection) for its role.
The [template](../templates/quality-gate.toml) gives the supported declaration shape;
[contracts.py](../quality_gate/core/contracts.py) and its input validators enforce it.
Paths are repository-relative unless a field below states otherwise. Unknown fields
and unsupported policy-gated fields are rejected. Validate after editing.

## quality

`schema` must be 2. `policy_release` selects an exact immutable release. It does not
select the CI workflow SHA. Adopt both through [consumer setup](consumer-setup.md).

## repository

| Field | Meaning |
| --- | --- |
| `name` | Nonempty repository identity |
| `domains` | Include `repository`; add `python` and `web` for declared components |
| `required_documents` | Required repository-relative files |
| `limits.max_blob_size_mib` | Maximum tracked blob size in MiB |
| `defaults.command_timeout_seconds` | Per-command limit |
| `defaults.test_timeout_seconds` | Declared test timeout, separate from Gate execution in v5 |
| `defaults.gate_timeout_seconds` | Aggregate Gate work limit |

## python

Each `[[python]]` table describes one component.

| Field | Meaning |
| --- | --- |
| `name`, `path` | Component identity and production directory |
| `python_version` | Required interpreter version |
| `dependency_inputs` | Dependency declarations used for runtime identity |
| `test_paths` | Test selections owned by the component |
| `tests_applicable` | Explicit test applicability |
| `tests_reason` | Required nonempty reason only when tests do not apply |
| `timeout_seconds` | Component command timeout |
| `typecheck` | Optional mypy selection, defaults to true; requires policy v3.1.0+ |
| `stub_roots` | Component-relative local stub directories; requires v3.2.0+ |
| `source_roots` | Repository-relative source/stub directories; requires v4.6.0+ |
| `analysis_paths` | Additional owned Python path globs; requires engine support |
| `environment_examples` | Dotenv examples compared with literal Python environment reads |

When tests apply, declare at least one test path and omit the reason. Otherwise
use an empty test-path list and a reason. Disabling type checking provides no typing
evidence and leaves other checks enabled. See [readiness](concepts.md#readiness-and-verification).

The [ownership contract](consumer-setup.md#account-for-python-analysis-files) owns
selection, ambiguity and exclusions. Each environment-example table has `name`,
`example` and `sources`; its [analysis contract](consumer-setup.md#compare-environment-examples-with-python-reads)
owns recognized reads, failures and exact waiver targets.

## python_scope_exclusions

Top-level `[[python_scope_exclusions]]` tables have unique lowercase `name`, nonempty
`paths` globs and a `reason`. Exclusions apply before ownership and provide no analysis
evidence. Place these top-level tables before component declarations. See
[ownership](consumer-setup.md#account-for-python-analysis-files).

## web

Each `[[web]]` table has `name`, repository-relative `root`, and root-relative
`javascript`, `css` and `exclude` patterns. Generated and vendor files remain included
unless explicitly excluded. Shared Biome policy owns lint and formatting.

Optional `web.limits` values are KiB:

| Field | Default |
| --- | ---: |
| `javascript_file_kib` | 100 |
| `css_file_kib` | 50 |
| `javascript_total_kib` | 250 |
| `css_total_kib` | 100 |

## supplemental_tests

Each top-level `[[supplemental_tests]]` table has a unique `name`, `runner = "node-test"`
and nonempty safe `targets` paths/globs. Limits are 32 declarations, 32 patterns per
declaration, 1,024 matches per target, 4,096 total matches and 256 KiB of path names.
Gate validates declarations but never executes them. Repository CI or a supported
independent executor owns execution. Unsupported runners cannot establish full
verification. See [independent testing](testing.md).

## waivers

Each top-level `[[waivers]]` table identifies `kind`, exact `check_id`, exact `target`,
`reason`, `approved_by`, `reviewed_on` and `expires_on`. Secret waivers also bind a
`fingerprint`. Kinds are `standard` and `secret`. Dates bound the
exception's validity. Wildcard exemptions and unavailable-verification waivers are
not supported. See [verification meaning](concepts.md#readiness-and-verification)
and the [validator](../quality_gate/core/contracts.py) for exact kind/check compatibility.

## documentation

Policy v5.2.0 or newer accepts the optional `documentation` table. Its public surface declarations,
example tools, renderer heading IDs and publication inventory are defined in the
[documentation check contract](documentation-checks.md). Use project-specific discovery from
source and existing prepared tooling; Quality Gate owns the shared comparisons and results.
Unknown fields and invalid or incomplete declarations are rejected.

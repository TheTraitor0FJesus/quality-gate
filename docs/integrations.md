# Repository integrations

This page describes versioned automation. Repository settings, App installations and
live acceptance must be inspected separately; checked-in files do not prove them.
See [release activation](concepts.md#evidence-and-release-activation).

## Linux host adapters

Host deployment is separate from [bootstrap](../README.md#first-check). Invoke the installed
provider launcher directly for managed repositories: `quality-gate --root ROOT check` with
the actual Git index environment, or [runtimes --json](runtimes.md) for read-only inspection.
Preserve timeouts, streams and status. Never search for wheels, import checkout code, install
dependencies or download releases from hooks. A missing launcher blocks managed verification.

## Dependabot updates

[Dependabot configuration](../.github/dependabot.yml) selects dependency ecosystems
and schedules. Unchanged-version bot PRs need no release declaration or PR-body mutation.
The [release-intent contract](publication.md#release-intent) treats their version metadata
in the same way as other PRs.

The [protected auto-merge controller](../.github/workflows/dependabot-auto-merge.yml)
checks the bot, same-repository head/base, draft state and current head. It clears
stale authorization before classifying the complete dependency update set.
Verified minor/patch sets qualify, including security fixes. Major, mixed or
unclassified sets remain manual and trigger an owner review request.

Before enabling squash auto-merge, the controller requires strict up-to-date
`Quality Gate` rules and binds the mutation to the expected head SHA. GitHub still
enforces required checks and reviews. The controller checks out no PR code.
Its current route uses the repository App, without a separate alerts token.

The controller uses `pull_request_target`. GitHub's [workflow execution policy](https://docs.github.com/en/actions/how-tos/administer/control-workflow-execution)
blocks this event by default in public repositories, so an administrator must allow
it. Scope the policy to only `.github/workflows/dependabot-auto-merge.yml`, and set the permitted event list
to only `pull_request_target`. Do not target all workflows or add this event to a
broader event allowlist. Repository, organization and enterprise policies layer, so
any applicable higher-level event restriction must also permit this event for this
workflow path. If an applicable policy restricts actors too, allow `dependabot[bot]`
for this workflow.

The controller checks the PR author login and bot type in its job condition before
any runner starts. It also requires a same-repository head and
base. Other PRs can leave a skipped run in Actions history, without starting a job,
failing a check or sending a failure notification. These automation jobs are not
required status checks; `Quality Gate` remains the required check.

## Release rollout

After verified publication, [provider rollout](../.github/workflows/release-rollout.yml)
handles provider activation and [consumer rollout](../.github/workflows/consumer-release-rollout.yml)
handles other entries in the [registry](../.github/quality-gate-consumers.json).
Use the registry for current membership rather than a copied repository count.

Rollout opens or refreshes a human-reviewed PR for the compatible policy/workflow
pair. It does not merge that PR or push to a default branch. Each consumer job has
its own token; one target's failure does not cancel the others. See
[consumer updates and recovery](consumer-setup.md#update-or-roll-back-a-consumer)
for branch refresh, conflict handling and manual dispatch.

## App permissions

The workflows use `QUALITY_GATE_ROLLOUT_APP_CLIENT_ID` and
`QUALITY_GATE_ROLLOUT_APP_PRIVATE_KEY`. The App needs Contents and Pull requests
write permissions on its selected repositories. Consumer workflow updates also
need Workflows write permission. Verify installation scope and token grants before
activation; a configured secret name alone proves neither.

## Repository enforcement

Versioned workflows cannot establish a hosting plan's protection capabilities or
the current ruleset. Where strict required checks are available, require the
`Quality Gate` aggregate on the current candidate. Without server enforcement,
the owner must inspect Actions before merging. Local hooks can be bypassed with
`git push --no-verify`, a changed hooks path or an unconfigured machine.

## Review services

No CodeRabbit configuration is tracked in this candidate. This repository therefore
does not specify its review language, PR-body editing behavior or installation scope.
Do not infer live service settings from historical task reports. This page makes no
claim of completed installed acceptance for review services or rollout events.

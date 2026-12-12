# Publisher recovery

## Envelope retention, completion, and recovery

Preparation retains the original merged candidate before product builds or release writes.
Recover from that candidate, never the source of a later unrelated merge. Candidate schema 2
binds the exact predecessor and source version transition without retaining PR prose. Editing
a title or body before or after a build does not require restoring text or repeating that build.
A completed matching release can be read back without temporary Actions artifacts.

Historical schema 1 envelopes and receipts keep their original contract. Their PR body must still
match the retained original declaration. Recover them with the original pinned workflow and helper;
do not convert their envelopes, receipts or authorization to schema 2. Updated tooling also validates
schema 1 under its original checks. A current run may not reinterpret an old receipt or infer a new
writer proof. Keep all original candidate, producer and provider identities during recovery.

If the original candidate or evidence is missing or expired, use an available rerun of the original
workflow or prepare a new reviewed release PR once the unresolved release state is repaired.
An unchanged-version merge is never an implicit retry. An unresolved unpublished version blocks a
new bump until the original release has been recovered or the owner resolves its state.

For transient failures, rerun the failed jobs in the original workflow. For repaired tooling, dispatch
from the default branch only when the original run cannot safely be rerun and no earlier image write
left a version tag without a trusted draft receipt:

```shell
gh workflow run release.yml --ref <default-branch> -f pr_number=<original-merged-pr>
```

If a version tag exists without a trusted writer receipt, stop for owner recovery. The publisher must
not infer its digest from the tag or image contents, and a new dispatch would run the image writer
again.

### Historical 403 requiring Workflows: write

Use this route only when the publisher job alone failed because GitHub requires `Workflows: write` to
create the historical tag. The original product source and successful build, producer, and writer
evidence must still be available and unambiguous. Check `v<version>` with an authenticated maintainer
Git client. If the tag is absent, create and push only that tag at the retained candidate's exact
`source_sha`:

```shell
git tag -a v<version> <source-sha> -m "Release v<version>"
git push origin refs/tags/v<version>
```

Then rerun only the failed **Publish release** job in the original Actions run. Do not dispatch a new
run or rerun the image writer. Stop and ask the owner to recover if another job failed, required
evidence or logs are unavailable, a publisher-only rerun is unavailable, or the tag exists at a
different source. Keep the candidate and do not change token permissions.

A matching completed release is read back before rebuild and can be verified after temporary Actions
artifacts expire. Publication does not move tags or replace existing assets. The release body retains
the completed candidate and delivery receipt for later verification.

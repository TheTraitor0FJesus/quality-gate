# Pin immutable policy releases and reusable workflows separately

Consumers need a stable quality contract even while the provider evolves. Select an
immutable policy release in the manifest and a compatible reusable workflow by its
full provider commit SHA, so publication or a local CLI upgrade does not silently
change a consumer's selected rules or CI implementation.

## Considered Options

A floating policy or workflow reference would apply provider changes without a
consumer pin update. That loses the explicit adoption boundary. The two pins select
different artifacts; changing either alone does not establish a compatible pair.

## Consequences

Consumers adopt or roll back the compatible pair in one reviewed change. This adds
coordination to updates and preserves older inventories, rather than modifying an
already selected release. Local CLI maintenance, policy preparation and consumer
activation remain separate operations.

This records the design introduced by
[immutable distribution](https://github.com/TheTraitor0FJesus/quality-gate/commit/58eacc566f3d263ad5392da3a1a8cf2b48af6b75)
and [pinned CI](https://github.com/TheTraitor0FJesus/quality-gate/commit/2fdd9df0223f9f6a4ce45a244e6642b80088ee25).
It does not assert that every alternative above was discussed at that time.
The current adoption contract lives in [consumer setup](../consumer-setup.md#update-or-roll-back-a-consumer).
Implementation belongs to [distribution](../../quality_gate/environments/distribution.py) and the
[reusable workflow](../../.github/workflows/quality.yml), with regression coverage in
[distribution tests](../../tests/test_distribution_runtime.py).

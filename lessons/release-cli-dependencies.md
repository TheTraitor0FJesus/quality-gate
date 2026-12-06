---
id: release-cli-dependencies
status: learned
incident: Release v5.2.0 qualification failed on Windows and Linux when two installed-CLI tests could not import markdown_it.
expected_layer: independent.pytest
miss_cause: The isolated CLI fixture installed the selected wheel with --no-deps; PR tests selected the older published wheel without the new import.
adaptation: Resolve installed-CLI dependencies offline from the selected release inventory, or the complete locally built wheel directory for source tests.
evidence: tests/test_ci_workflow.py reproduced both failures with the source v5.2.0 wheel and passed after dependency installation was restored.
---

# Isolated release CLI dependencies

Release run 47641140535 passed the self-hosted audit but failed full pytest on both
platforms. The isolated test environment contained the engine wheel without its
runtime dependencies. Installing without dependencies hid this fixture defect while
the PR route selected the published v5.1.0 wheel.

The release route now resolves dependencies with --no-index from its selected archive.
Source builds prepare dependency wheels alongside the engine before the same offline
installation. Missing dependencies remain installation failures rather than skipped tests.

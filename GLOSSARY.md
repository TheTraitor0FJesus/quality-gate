# Quality Gate

Quality Gate applies a shared quality contract to repositories. These terms distinguish
its executable package, selected rules, checked content and verification results.

## Language

**Engine**:
The executable Quality Gate package that implements commands and check orchestration.
_Avoid_: Policy version when referring to the installed CLI.

**Policy release**:
An immutable versioned inventory of the **Engine**, tool artifacts and shared rules
selected by a repository manifest.
_Avoid_: Floating policy.

**Workflow pin**:
The full provider commit SHA selecting a reusable CI workflow, independently of the
manifest's **Policy release**.

**Consumer**:
A repository that selects a **Policy release** and uses the shared quality contract.

**Provider**:
The Quality Gate repository that publishes **Policy releases** and reusable workflows.

**Staged candidate**:
The Git-index paths, modes and content that a local Gate check verifies.
_Avoid_: Working tree when referring to staged checks.

**Prepared runtime**:
A component's Python environment whose identity matches its declared dependencies and
selected **Policy release**.

**Verification evidence**:
A recorded result bound to the identity of the checked content and its execution context.
_Avoid_: Pass token, cached approval.

**Escaped defect**:
A defect that reached the default branch although Quality Gate should have caught it.

**Lesson**:
A reviewable record of an **Escaped defect**, its missed check, adaptation and
**Verification evidence**.

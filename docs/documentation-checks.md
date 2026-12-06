# Documentation checks

Quality Gate checks links in the staged candidate and compares declared product documentation
with source discovery and static tooling. Public Reference entries remain handwritten. The Gate
does not judge prose, conceptual completeness, reading order or the relevance of a redirect's
surviving parent. Review those properties when adopting or changing documentation.

## Select the applicable checks

`repository.documentation.links` checks internal Markdown files and fragments, including source
paths, reference links, explicit anchors and duplicate heading slugs. CommonMark parsing covers
multiline links and links inside containers. It ignores code and HTML
comments. Relative targets must exist at their actual candidate paths. The default does not
append Markdown extensions or replace directories with index pages. External URLs are outside this
offline check. GitHub heading IDs are the default;
declare a renderer integration when the site uses different IDs. Existing required-document and
component-path checks continue to apply independently.

The optional `documentation` table requires policy `v5.2.0` or newer. It selects source discovery,
example checking, renderer IDs and publication compatibility independently. A site with no public API
can declare examples, renderers or publication without a `surfaces` list. Each declared public surface needs source discovery, manual
Reference paths and Learn paths. Guides and quick starts are optional selections. Agent-only
instructions and private symbols stay outside these selections. Without a declaration the specialized
checks return `not_applicable`, which is not evidence that a repository has no public interfaces.
The owner must account for all applicable public interfaces during adoption review.

For a declared surface, missing discovery, incomplete input selections, unknown example languages
or unavailable static tools block immediately. There is no warning period. Declared surfaces require
example verification configuration even if the scope has no programming fences. Publication checking
applies when `documentation.publication` is declared in the candidate or its trusted published
release. Removing the declaration cannot disable existing URL compatibility. Internal Markdown
without a published contract needs no redirect system. When the candidate has no publication
declaration, a release predating `quality-gate.toml` is also not applicable. Git read failures
remain nonpassing.

```toml
[[documentation.surfaces]]
name = "sdk"
discovery = ["{python:sdk}", "tools/discover_api.py"]
learn = ["docs/learn/*.md"]
guides = ["docs/guides/*.md"]
quick_starts = ["docs/quick-start.md"]
reference = ["docs/reference/*.md"]

[documentation.examples]
paths = ["docs/**/*.md"]
excluded_fences = ["bash", "text", "output", "pseudocode"]

[[documentation.examples.languages]]
name = "py"
fences = ["python", "py"]
command = ["{python:sdk}", "tools/check_example.py", "{file}"]
timeout_seconds = 45
```

All paths are relative to the candidate root. Every nonempty selection must match files; missing
selections are incomplete evidence. Layout and filenames are project choices. Commands are argument
arrays, run without a shell from the candidate root, with the Gate's sanitized environment and
shared process supervision and deadline. Commands must work offline, produce bounded output and
avoid modifying tracked inputs. They are trusted project integrations, not a sandbox for hostile code.
Do not pass secrets or use production services.

`{python:sdk}` as the executable selects the exact prepared runtime of Python component `sdk`.
Unknown or unavailable runtimes do not fall back to system Python. Other executable names resolve
through the sanitized PATH; install required non-Python tooling in the existing project setup route.
No universal language or framework discovery adapter is supplied.

## Compare source discovery with manual Reference

`repository.documentation.reference` owns coverage, signature equality and deterministic cross-links.
Discovery writes a JSON list or an object containing `interfaces`. Every item has nonempty `id`,
`name`, `kind` strings and a boolean `public`. Public items also require `anchor` and
`documented_signatures`; optional `signature`
is the canonical source signature, and optional `mentions` lists unambiguous inline-code names.
The default mention is `name`. IDs must be unique, including private records. Mention aliases must
identify one public interface per surface. Use qualified names for same-name interfaces.

```json
{"interfaces":[{"id":"pkg::Thing","name":"Thing","kind":"named-export","public":true,
"anchor":"Thing","signature":"(value: str) -> Thing",
"documented_signatures":["(value: str) -> Thing"],"mentions":["Thing","pkg.Thing"]}]}
```

The adapter must derive this data from authoritative exports, parser registrations, route schemas
or other source declarations. A second handwritten catalog cannot establish coverage. Private
records are excluded from manual coverage and public mention checks. For `named-export`, the
anchor must equal the export name. Other kinds use the adapter's stable anchor.

The adapter must also parse actual declarations in the selected Reference content and return
their canonical signatures in `documented_signatures`. Compare every declaration with its source
signature, including declarations inside fenced examples. Do not copy metadata comments into
this list. An empty list explicitly classifies an entry with no documented declaration. Missing
classification, unsupported syntax or missing source context must prevent a successful adapter
result. The list is limited to 128 signatures per public item. Gate requires source `signature`
when this list is nonempty and compares every value exactly.

Place one metadata line before each manual entry, followed by its heading and optional explicit
HTML anchor. Supply `signature` only when the entry documents one, using the discovery tool's
canonical signature format. Equality is exact; a compatible call site is insufficient evidence.

```markdown
<!-- quality-gate:reference {"id":"pkg::Thing","anchor":"Thing","signature":"(value: str) -> Thing"} -->
<a id="Thing"></a>
## Thing

[Purpose](concepts.md#engine-and-policy-selection)
```

The metadata, entry heading and unique anchor must identify the same section.
Each metadata line needs its own heading before the next metadata line. An explicit anchor
may precede its heading after the metadata, or appear within that section. An anchor attached to
another section, or repeated anywhere in the file, fails. Missing, stale or duplicate entries fail.
Every Reference entry must link,
within its heading section, to a marked Learn concept heading. Mark a concept immediately before
its heading with `<!-- quality-gate:concept {"id":"usage"} -->`. Concept IDs must be unique within
the surface. Use stable, unambiguous headings or explicit `{#id}` anchors.

Every identifiable inline-code public-interface mention in selected Learn, Guides and quick starts,
including repeats, must link to the matching Reference entry. Both inline and full reference-style
links, including shortcut links, are supported. Private names and unselected agent documents do not acquire this rule.
Review concept links from Guides and quick starts manually; no concept dependency inventory is required.

Discovery is limited to 4,096 records and 1 MiB JSON output. Each selection is limited to 512 files.
Findings retain the first 20 items and report omitted failures. Unavailable discovery is `unchecked`;
an observed mismatch is `failed`. Both block acceptance.

## Check complete programming examples

`repository.documentation.examples` extracts every fenced and indented code block in the declared paths. If `paths`
is empty, it uses all surface selections. It retains code inside folded HTML details. Each fence
must name a configured language or an explicit excluded classification. Supported exclusions are
`shell`, `sh`, `bash`, `zsh`, `powershell`, `ps1`, `text`, `plaintext`, `output`, `console` and
`pseudocode`. Unknown or unclassified blocks are `unchecked`. Indented blocks lack a language
classification, so convert programming examples to classified fences before acceptance.

Each language command receives exactly one `{file}` placeholder containing the actual extracted
block. `{root}` in its arguments expands to the candidate root. The language `name` is its temporary
file extension. The checker must supply required imports and project context, then invoke a compiler,
type checker or equivalent static tool. It must not replace the example with an unrelated stub or
execute its code. Use separate complete blocks or a source region when setup is required.

A fence such as `python include=examples/client.py#client` checks the actual named region of that
candidate source file. Delimit it with `# quality-gate-region: client` and
`# quality-gate-region-end: client`. `//` and HTML-comment marker forms are supported too. Each region
needs exactly one start and end. The include path is relative to the repository root.
An include fence must have an empty body. A nonempty body fails because it could display code
different from the included region that the static tool checks.

Tool failure to launch or timeout is `unchecked`; a nonzero static-check result is `failed`.
No code blocks in a complete declared scope is explicitly `not_applicable`. A static pass
does not establish behavior. Existing [independent testing](testing.md) remains required;
Gate never runs pytest or arbitrary documentation snippets.

## Use renderer heading IDs

```toml
[[documentation.links.renderers]]
name = "site"
paths = ["docs/**/*.md"]
command = ["{python:sdk}", "tools/heading_ids.py"]
```

The command returns `{"schema":1,"anchors":{"docs/guide.md":["renderer-heading"]}}`.
It must cover exactly its selected files and include heading IDs and explicit anchors as rendered.
Selections cannot overlap. Missing, invalid or duplicate IDs make the link check `unchecked`.
The Reference check uses these same IDs. For rendered Learn and Reference files, also return a `headings` map
from every actual heading's one-based source line to its rendered ID, for example
`{"headings":{"docs/guide.md":{"3":"renderer-heading"}}}` alongside `schema` and `anchors`.
Each mapped ID must appear in that file's anchors. Missing or inconsistent bindings block concept
or Reference entry verification. Unselected files retain default Markdown semantics.

## Preserve published URLs offline

```toml
[documentation.publication]
inventory = "docs/site-urls.json"
command = ["{python:sdk}", "tools/render_urls.py"]
tag_prefix = "v"
```

`repository.documentation.publication` regenerates the inventory and compares it exactly with the
checked-in candidate inventory. The renderer must derive URLs and compatibility routes from the
actual publication configuration. It returns schema 1 with a nonempty `version`, `pages` containing
unique local absolute `url` paths and `anchors` lists, and optional `redirects` and `aliases` maps.

```json
{"schema":1,"version":"2.0.0","pages":[{"url":"/v2/guide","anchors":["start"]}],
"redirects":{"/v1/guide":"/v2/guide"},"aliases":{"/v1/guide#old":"/v2/guide#start"}}
```

The trusted baseline comes from the highest numeric `vMAJOR.MINOR.PATCH` release tag reachable
from repository HEAD. Prerelease and other tag names are excluded. The optional `tag_prefix` field
accepts only `v`; the candidate cannot select an older release. Release tags must identify immutable,
already published documentation. Gate reads the baseline inventory path from `quality-gate.toml`
at that tag, then reads the inventory blob from the same tag. Candidate declarations and file edits
cannot replace either source. A candidate may move its regenerated inventory while the baseline
continues to use the published path.
Provision complete history and tags before running Gate, including in CI; static verification never
fetches. Missing release tags, a missing published inventory declaration or an unreadable baseline
are `unchecked`, including during first adoption. Prepare the trusted publication before acceptance.

Moved pages need redirects. Moved or removed anchors need aliases unless a page redirect preserves
the same anchor. Deleted content can alias to a surviving parent page. The publication mechanism must
implement fragment aliases in the rendered site because HTTP servers do not receive fragments.
Existing compatibility sources must remain present. Finite redirect and alias chains must resolve
to a surviving page or anchor. Invalid destinations, loops and stale candidate inventories fail. The inventory is limited to 20,000 pages and 40,000 routes.

## Adopt and verify

After the provider release is published, update the consumer's policy and workflow pins together
through [consumer setup](consumer-setup.md). Declare applicable public surfaces, implement source
discovery and static tooling, and update the documentation in that same adoption change. A published
site also needs the prior immutable inventory available locally. There is no separate grace period
or consumer-local implementation of these comparisons.

Run manifest validation, prepare existing runtimes, stage the intended files and run the existing
check or audit route. Local hooks and reusable CI report the same check IDs through ordinary Gate
results. Keep behavioral tests separate. Fixture coverage includes Python AST discovery, manual
Reference comparisons, static Python compilation, renderer IDs, staged/index mismatches and Git-tag
publication inventories. These fixtures do not qualify arbitrary compilers, languages or site engines.

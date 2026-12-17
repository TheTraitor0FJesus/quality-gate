# Ruff stable-rule dispositions

This inventory comes from the ruff rule --all --output-format json catalog shipped with Ruff 0.16.4, pinned by quality_gate/core/release_contract.py. It covers all 812 stable rule codes. The same catalog contains 139 preview and 18 removed rules; lint.preview = false keeps preview rules disabled.

quality_gate/policy/ruff.toml is authoritative for enabled rules. Its global `select` lists exact stable rule IDs; it uses no family prefixes that could enable an unreviewed rule after a pin update. Enabled means the stable code is selected globally; Excluded means it is not selected. Per-file ignores remain separate and are limited to the four test-only Bandit exceptions in that policy.

The rule-policy test compares every code in this table with the pinned Ruff catalog, rejects duplicate or non-code selectors, and checks that the enabled set equals the exact IDs in the policy. A Ruff pin change therefore requires an inventory review.

The policy enables 397 of the 812 stable rules. Each row's rationale applies to every exact rule ID in its final column.

| Disposition | Ruff linter | Rationale | Exact rule IDs |
| --- | --- | --- | --- |
| Enabled | Pyflakes | Finds undefined or unused names, invalid imports, and unreachable code with low false-positive risk. | `F401` `F402` `F403` `F404` `F405` `F406` `F407` `F501` `F502` `F503` `F504` `F505` `F506` `F507` `F508` `F509` `F521` `F522` `F523` `F524` `F525` `F541` `F601` `F602` `F621` `F622` `F631` `F632` `F633` `F634` `F701` `F702` `F704` `F706` `F707` `F722` `F811` `F821` `F822` `F823` `F841` `F842` `F901` |
| Enabled | Pylint | Caps branch count alongside McCabe complexity and statement budgets. | `PLR0912` |
| Enabled | Pylint | Caps function statement count at the explicitly configured maintainability budget. | `PLR0915` |
| Enabled | Pylint | Checks type-variable and slot contracts and prevents nondeterministic set iteration. | `PLC0131` `PLC0132` `PLC0205` `PLC0208` |
| Enabled | Pylint | Finds invalid special-method contracts, malformed formatting, and definite runtime or type-variable errors. | `PLE0100` `PLE0101` `PLE0115` `PLE0116` `PLE0117` `PLE0118` `PLE0237` `PLE0241` `PLE0302` `PLE0303` `PLE0304` `PLE0305` `PLE0307` `PLE0308` `PLE0309` `PLE0604` `PLE0605` `PLE0643` `PLE0704` `PLE1132` `PLE1142` `PLE1205` `PLE1206` `PLE1300` `PLE1307` `PLE1310` `PLE1507` `PLE1519` `PLE1520` `PLE1700` `PLE2502` `PLE2510` `PLE2512` `PLE2513` `PLE2514` `PLE2515` |
| Enabled | Pylint | Finds suspicious exception, subprocess, state, and control-flow behavior; pure syntax rewrites are excluded. | `PLW0120` `PLW0127` `PLW0128` `PLW0129` `PLW0131` `PLW0133` `PLW0177` `PLW0211` `PLW0245` `PLW0406` `PLW0602` `PLW0603` `PLW0604` `PLW0642` `PLW0711` `PLW1501` `PLW1507` `PLW1508` `PLW1509` `PLW1510` `PLW1641` `PLW2101` `PLW2901` |
| Enabled | Pylint | Names domain values used in comparisons so their meaning is reviewable. | `PLR2004` |
| Enabled | Ruff-specific rules | Keeps Ruff's high-signal runtime, typing, metadata, and suppression checks selected against the pinned catalog. | `RUF006` `RUF008` `RUF009` `RUF012` `RUF016` `RUF017` `RUF018` `RUF024` `RUF032` `RUF040` `RUF043` `RUF048` `RUF049` `RUF053` `RUF059` `RUF060` `RUF063` `RUF064` `RUF068` `RUF100` `RUF101` `RUF102` `RUF103` `RUF104` `RUF200` |
| Enabled | eradicate | Finds commented-out code that can become stale or misleading. | `ERA001` |
| Enabled | flake8-2020 | Uses version-aware comparisons that remain correct beyond Python 3.9 and 3.10. | `YTT101` `YTT102` `YTT103` `YTT201` `YTT202` `YTT203` `YTT204` `YTT301` `YTT302` `YTT303` |
| Enabled | flake8-annotations | Keeps function signatures explicit for the shared type-analysis contract. | `ANN001` `ANN002` `ANN003` `ANN201` `ANN202` `ANN204` `ANN205` `ANN206` `ANN401` |
| Enabled | flake8-async | Prevents blocking calls and broken cancellation or timeout behavior in async code. | `ASYNC100` `ASYNC105` `ASYNC109` `ASYNC110` `ASYNC115` `ASYNC116` `ASYNC210` `ASYNC212` `ASYNC220` `ASYNC221` `ASYNC222` `ASYNC230` `ASYNC240` `ASYNC250` `ASYNC251` |
| Enabled | flake8-bandit | Checks security-sensitive process, serialization, cryptography, network, and secret-handling sinks. | `S101` `S102` `S105` `S106` `S107` `S108` `S110` `S112` `S113` `S201` `S202` `S301` `S302` `S303` `S304` `S305` `S306` `S307` `S308` `S312` `S313` `S314` `S315` `S316` `S317` `S318` `S319` `S321` `S323` `S324` `S501` `S502` `S503` `S504` `S505` `S506` `S507` `S508` `S509` `S601` `S602` `S604` `S605` `S608` `S609` `S610` `S611` `S612` `S701` `S702` `S704` |
| Enabled | flake8-blind-except | Requires broad exception catches to be narrowed or justified at their exact boundary. | `BLE001` |
| Enabled | flake8-bugbear | Catches common Python correctness and resource-lifetime defects. | `B002` `B003` `B004` `B005` `B006` `B007` `B008` `B009` `B010` `B011` `B012` `B013` `B014` `B015` `B016` `B017` `B018` `B019` `B020` `B021` `B022` `B023` `B024` `B025` `B026` `B027` `B028` `B029` `B030` `B031` `B032` `B033` `B034` `B035` `B039` `B904` `B905` `B911` `B912` |
| Enabled | flake8-builtins | Prevents names from hiding built-ins or standard modules; callback argument names are handled separately. | `A001` `A003` `A004` `A005` `A006` |
| Enabled | flake8-datetimez | Requires timezone-aware datetimes for instants; local calendar-date rules are handled separately. | `DTZ001` `DTZ002` `DTZ003` `DTZ004` `DTZ005` `DTZ006` `DTZ007` `DTZ901` |
| Enabled | flake8-debugger | Prevents debugger breakpoints from shipping in owned Python files. | `T100` |
| Enabled | flake8-executable | Flags executable Python files that have no interpreter declaration. | `EXE002` |
| Enabled | flake8-logging | Keeps exception logging tied to a real exception context and avoids false exception metadata. | `LOG004` `LOG007` `LOG014` |
| Enabled | flake8-logging-format | Catches invalid logging fields and exception-reporting mistakes; interpolation style stays formatter-owned. | `G010` `G101` `G201` `G202` |
| Enabled | flake8-pie | Catches duplicate declarations and redundant operations, including repeated string-prefix checks. | `PIE790` `PIE794` `PIE796` `PIE800` `PIE804` `PIE810` |
| Enabled | flake8-print | Prevents unstructured direct output from shared CLI components. | `T201` `T203` |
| Enabled | flake8-pytest-style | Keeps exception and warning tests specific, single-purpose, and free of ineffective test markers. | `PT010` `PT011` `PT012` `PT014` `PT015` `PT017` `PT020` `PT024` `PT025` `PT026` `PT027` `PT028` `PT030` `PT031` |
| Enabled | flake8-return | Catches missing return paths and unreachable branches without prescribing return-value spelling. | `RET502` `RET503` `RET506` `RET507` `RET508` |
| Enabled | isort | Keeps imports valid and consistently grouped; the first-party package is declared explicitly. | `I001` `I002` |
| Enabled | mccabe | Enforces the explicit maximum-complexity budget of 10. | `C901` |
| Enabled | pep8-naming | Enforces the project's established naming contract for Python modules and APIs. | `N801` `N802` `N803` `N804` `N805` `N806` `N807` `N811` `N812` `N813` `N814` `N815` `N816` `N817` `N818` `N999` |
| Enabled | pycodestyle | Invalid escape sequences can become runtime warnings or change string contents. | `W605` |
| Enabled | pycodestyle | Rejects syntax and whitespace defects under the shared 100-column, tab-indented Python format. | `E101` `E401` `E402` `E501` `E701` `E702` `E703` `E711` `E712` `E713` `E714` `E721` `E722` `E731` `E741` `E742` `E743` `E902` |
| Enabled | pygrep-hooks | Requires specific suppression codes and flags stale suppressions and uncalled mocks. | `PGH003` `PGH004` `PGH005` |
| Enabled | pyupgrade | Uses syntax supported by the declared Python 3.11 floor and removes obsolete forms. | `UP001` `UP003` `UP004` `UP005` `UP006` `UP007` `UP008` `UP009` `UP010` `UP011` `UP012` `UP013` `UP014` `UP015` `UP017` `UP018` `UP019` `UP020` `UP021` `UP022` `UP023` `UP024` `UP025` `UP026` `UP028` `UP029` `UP030` `UP031` `UP032` `UP033` `UP034` `UP035` `UP036` `UP037` `UP039` `UP040` `UP041` `UP042` `UP043` `UP044` `UP045` `UP046` `UP047` `UP049` `UP050` |
| Enabled | tryceratops | Preserves exception identity and traceback on re-raise and removes immediately redundant handlers. | `TRY201` `TRY203` |
| Excluded | Airflow | Framework and data-library rules should be enabled only where that dependency and ownership are declared. | `AIR001` `AIR002` `AIR301` `AIR302` `AIR303` `AIR311` `AIR312` |
| Excluded | FastAPI | Framework and data-library checks belong only where that dependency and ownership are declared. | `FAST001` `FAST002` `FAST003` |
| Excluded | NumPy-specific rules | Framework and data-library checks belong only where that dependency and ownership are declared. | `NPY001` `NPY002` `NPY003` `NPY201` |
| Excluded | Perflint | These are micro-optimizations; no workload measurement justifies a shared requirement. | `PERF101` `PERF102` `PERF203` `PERF401` `PERF402` `PERF403` |
| Excluded | Pylint | Remaining rules prescribe import placement, naming, or micro-optimizations that need local architecture or runtime evidence. | `PLC0105` `PLC0206` `PLC0207` `PLC0414` `PLC0415` `PLC1802` `PLC2401` `PLC2403` `PLC3002` |
| Excluded | Pylint | The pinned default flags 24 functions with deliberate guard-return paths; return count adds no invariant beyond selected complexity, branch, and statement budgets. | `PLR0911` |
| Excluded | Pylint | This rule needs framework-, packaging-, or workflow-specific evidence before it belongs in the shared policy. | `PLW0108` `PLW3301` |
| Excluded | Pylint | Unconfigured argument/count thresholds or syntax rewrites add no independent contract beyond selected maintainability budgets. | `PLR0124` `PLR0133` `PLR0206` `PLR0402` `PLR0913` `PLR0917` `PLR1704` `PLR1708` `PLR1711` `PLR1714` `PLR1716` `PLR1722` `PLR1730` `PLR1733` `PLR1736` `PLR2044` `PLR5501` |
| Excluded | Ruff-specific rules | Confusable-character warnings are noisy in multilingual product text, comments, and docstrings. | `RUF001` `RUF002` `RUF003` |
| Excluded | Ruff-specific rules | Overlaps the existing typed-component contract without enforcing a separate runtime invariant. | `RUF013` `RUF020` |
| Excluded | Ruff-specific rules | Requests syntax, ordering, or micro-optimization changes without a separate fleet safety or correctness invariant. | `RUF005` `RUF007` `RUF010` `RUF015` `RUF019` `RUF021` `RUF022` `RUF023` `RUF026` `RUF028` `RUF030` `RUF033` `RUF034` `RUF036` `RUF037` `RUF041` `RUF046` `RUF051` `RUF057` `RUF058` `RUF061` |
| Excluded | flake8-bandit | Argument-list and PATH-resolved launches are valid when shell expansion and untrusted input are absent; injection checks remain active. | `S603` `S606` `S607` |
| Excluded | flake8-bandit | Binding to all interfaces is required for some deployments and needs deployment context. | `S104` |
| Excluded | flake8-bandit | Ordinary executable permissions such as 0o755 are not a security defect by themselves. | `S103` |
| Excluded | flake8-bandit | Randomness requirements depend on whether a use is security-sensitive. | `S311` |
| Excluded | flake8-bandit | URL scheme safety depends on data flow and approved schemes. | `S310` |
| Excluded | flake8-boolean-trap | Boolean parameter design depends on public API semantics and cannot be decided mechanically. | `FBT001` `FBT002` `FBT003` |
| Excluded | flake8-builtins | Callback and public function argument names can be externally fixed by their protocol. | `A002` |
| Excluded | flake8-commas | The configured formatter owns this formatting choice. | `COM812` `COM818` `COM819` |
| Excluded | flake8-comprehensions | Comprehension rewrites are style or micro-optimization changes without a measured hotspot. | `C400` `C401` `C402` `C403` `C404` `C405` `C406` `C408` `C409` `C410` `C411` `C413` `C414` `C415` `C416` `C417` `C418` `C419` `C420` |
| Excluded | flake8-copyright | Copyright-header policy is legal and repository-specific, not a Ruff correctness contract. | `CPY001` |
| Excluded | flake8-datetimez | These APIs represent local calendar dates; forcing UTC would change their meaning. | `DTZ011` `DTZ012` |
| Excluded | flake8-django | Framework and data-library rules should be enabled only where that dependency and ownership are declared. | `DJ001` `DJ003` `DJ006` `DJ007` `DJ008` `DJ012` `DJ013` |
| Excluded | flake8-errmsg | Can shorten tracebacks by moving messages into variables, but only changes diagnostic presentation; keep this readability convention local. | `EM101` `EM102` `EM103` |
| Excluded | flake8-executable | Shebang and executable-bit choices depend on the target operating system and launcher contract. | `EXE001` `EXE003` `EXE004` `EXE005` |
| Excluded | flake8-fixme | Comment vocabulary and ownership policy belongs to the project workflow, not a global code rule. | `FIX001` `FIX002` `FIX003` `FIX004` |
| Excluded | flake8-future-annotations | Future-annotation changes can alter runtime annotation introspection. | `FA100` `FA102` |
| Excluded | flake8-gettext | Translation extraction checks require an owned gettext workflow. | `INT001` `INT002` `INT003` |
| Excluded | flake8-implicit-str-concat | Controls implicit and explicit string-concatenation style, which has no shared runtime invariant. | `ISC001` `ISC002` `ISC003` `ISC004` |
| Excluded | flake8-import-conventions | Import aliases are readability and dependency-specific conventions, not shared runtime contracts. | `ICN001` `ICN002` `ICN003` |
| Excluded | flake8-logging | Logger naming and root-logger configuration are application conventions, not shared correctness invariants. | `LOG001` `LOG002` `LOG009` `LOG015` |
| Excluded | flake8-logging-format | Logging interpolation and message syntax are formatting choices; contextual exception checks remain enabled. | `G001` `G002` `G003` `G004` |
| Excluded | flake8-no-pep420 | Namespace-package versus regular-package behavior is a packaging decision. | `INP001` |
| Excluded | flake8-pie | These remaining rules request lambda or range syntax changes without a correctness or measured performance need. | `PIE807` `PIE808` |
| Excluded | flake8-pyi | These rules apply only to stub files; re-evaluate them when the owned source set adds .pyi files. | `PYI001` `PYI002` `PYI003` `PYI004` `PYI005` `PYI006` `PYI007` `PYI008` `PYI009` `PYI010` `PYI011` `PYI012` `PYI013` `PYI014` `PYI015` `PYI016` `PYI017` `PYI018` `PYI019` `PYI020` `PYI021` `PYI024` `PYI025` `PYI026` `PYI029` `PYI030` `PYI032` `PYI033` `PYI034` `PYI035` `PYI036` `PYI041` `PYI042` `PYI043` `PYI044` `PYI045` `PYI046` `PYI047` `PYI048` `PYI049` `PYI050` `PYI051` `PYI052` `PYI053` `PYI054` `PYI055` `PYI056` `PYI057` `PYI058` `PYI059` `PYI061` `PYI062` `PYI063` `PYI064` `PYI066` |
| Excluded | flake8-pytest-style | Decorator, fixture, parametrization, and assertion spelling conventions do not independently improve test correctness. | `PT001` `PT002` `PT003` `PT006` `PT007` `PT008` `PT009` `PT013` `PT016` `PT019` `PT021` `PT022` `PT023` |
| Excluded | flake8-pytest-style | Splitting compound assertions can change short-circuit evaluation and adds no independent failure contract. | `PT018` |
| Excluded | flake8-quotes | The configured formatter owns this formatting choice. | `Q000` `Q001` `Q002` `Q003` `Q004` |
| Excluded | flake8-raise | Parentheses around a raised exception do not change behavior. | `RSE102` |
| Excluded | flake8-return | Explicit None spelling, assignment removal, and else removal are style choices or readability trade-offs. | `RET501` `RET504` `RET505` |
| Excluded | flake8-self | Private-member access is needed by focused tests and is not a shared API boundary. | `SLF001` |
| Excluded | flake8-simplify | Syntax simplifications can change evaluation order and readability without adding a correctness invariant. | `SIM101` `SIM102` `SIM103` `SIM105` `SIM107` `SIM108` `SIM109` `SIM110` `SIM112` `SIM113` `SIM114` `SIM115` `SIM116` `SIM117` `SIM118` `SIM201` `SIM202` `SIM208` `SIM210` `SIM211` `SIM212` `SIM220` `SIM221` `SIM222` `SIM223` `SIM300` `SIM401` `SIM905` `SIM910` `SIM911` |
| Excluded | flake8-slots | Adding slots changes object layout and attribute behavior. | `SLOT000` `SLOT001` `SLOT002` |
| Excluded | flake8-tidy-imports | Import boundaries and relative-import policy are architecture decisions owned by each component. | `TID251` `TID252` `TID253` |
| Excluded | flake8-todos | Comment vocabulary and ownership policy belongs to the project workflow, not a global code rule. | `TD001` `TD002` `TD003` `TD004` `TD005` `TD006` `TD007` |
| Excluded | flake8-type-checking | Moving imports under TYPE_CHECKING can change module attributes and runtime import side effects. | `TC001` `TC002` `TC003` `TC004` `TC005` `TC006` `TC007` `TC010` |
| Excluded | flake8-unused-arguments | Framework and callback signatures may require intentionally unused parameters. | `ARG001` `ARG002` `ARG003` `ARG004` `ARG005` |
| Excluded | flake8-use-pathlib | Pathlib rewrites can change filesystem API details and error behavior; no repository-wide safety gain is established. | `PTH100` `PTH101` `PTH102` `PTH103` `PTH104` `PTH105` `PTH106` `PTH107` `PTH108` `PTH109` `PTH110` `PTH111` `PTH112` `PTH113` `PTH114` `PTH115` `PTH116` `PTH117` `PTH118` `PTH119` `PTH120` `PTH121` `PTH122` `PTH123` `PTH124` `PTH201` `PTH202` `PTH203` `PTH204` `PTH205` `PTH206` `PTH207` `PTH208` `PTH210` `PTH211` |
| Excluded | flynt | Modern syntax rewrites are style or micro-optimization choices with no separate correctness gain. | `FLY002` |
| Excluded | pandas-vet | Framework and data-library rules should be enabled only where that dependency and ownership are declared. | `PD002` `PD003` `PD004` `PD007` `PD008` `PD009` `PD010` `PD011` `PD012` `PD013` `PD015` `PD101` |
| Excluded | pycodestyle | The shared formatter explicitly uses tab indentation. | `W191` |
| Excluded | pycodestyle | Whitespace and documentation line wrapping are owned by the formatter and documentation style. | `W291` `W292` `W293` `W505` |
| Excluded | pydocstyle | Docstring layout and wording conventions are not part of the shared Python runtime contract. | `D100` `D101` `D102` `D103` `D104` `D105` `D106` `D107` `D200` `D201` `D202` `D203` `D204` `D205` `D206` `D207` `D208` `D209` `D210` `D211` `D212` `D213` `D214` `D215` `D300` `D301` `D400` `D401` `D402` `D403` `D404` `D405` `D406` `D407` `D408` `D409` `D410` `D411` `D412` `D413` `D414` `D415` `D416` `D417` `D418` `D419` |
| Excluded | refurb | Modern syntax rewrites are style or micro-optimization choices with no separate correctness gain. | `FURB105` `FURB110` `FURB116` `FURB122` `FURB129` `FURB132` `FURB136` `FURB157` `FURB161` `FURB162` `FURB163` `FURB164` `FURB166` `FURB167` `FURB168` `FURB169` `FURB171` `FURB177` `FURB181` `FURB187` `FURB188` `FURB192` |
| Excluded | tryceratops | Changing ValueError to TypeError changes the public exception contract. | `TRY004` |
| Excluded | tryceratops | Changing logging level or exception text can alter operational output and traceback exposure. | `TRY400` `TRY401` |
| Excluded | tryceratops | Custom exception conventions and control-flow rewrites are API or behavior decisions. | `TRY002` `TRY003` `TRY300` `TRY301` |

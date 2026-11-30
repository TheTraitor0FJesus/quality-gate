# Настройка и установка Python Quality для Codex

Команды выполняйте из корня checkout Quality Gate. Для установки нужны Codex, Git и Python 3.11 или новее.

## Выпуски и подготовка репозитория

Provider v4.6.0 поддерживает объявленные в манифесте `source_roots` для исходников соседних каталогов. Хук сверяет полный состав каталогов и `.py`/`.pyi` во всех объявленных корнях, включая локальные stubs, а также актуальность `py.typed` и конфигурации. Изменение этих файлов требует новой проверки.

Настройка установки Codex и настройка целевого репозитория отвечают за разные вещи:

- `provider_release` выбирает опубликованный выпуск Quality Gate, который реализует интерфейсы edit-проверок. Он общий для репозиториев, обслуживаемых этой установкой Codex.
- `baseline_release` выбирает закреплённый policy для baseline-механизмов и совместимости интерфейсов.
- `quality.policy_release` в `quality-gate.toml` выбирает policy конкретного репозитория для штатных команд Quality Gate. Обновление provider или локального release cache не меняет это поле.
- `baseline_python` и `baseline_python_version` задают интерпретатор Ruff для этой установки Codex. Они не подменяют версии Python, объявленные компонентами проекта.

Покажите текущие параметры:

```powershell
python -B codex_hooks/_shared/quality_settings.py show
```

Меняйте параметры только поддерживаемой операцией `update`, а не прямой правкой JSON. Например, чтобы выбрать точный опубликованный provider, сохранив остальные поля:

```powershell
$codexRoot = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $env:USERPROFILE '.codex' }
$settingsPath = Join-Path $codexRoot 'hooks/_shared/python-quality.json'
$settingsScript = 'codex_hooks/_shared/quality_settings.py'
$selection = (Get-Content -LiteralPath $settingsPath -Raw | ConvertFrom-Json -AsHashtable).current
$selection.provider_release = Read-Host 'Точный тег опубликованного выпуска, например v4.2.1'
$selection | ConvertTo-Json -Compress -Depth 5 | python -B $settingsScript --file $settingsPath update
python -B $settingsScript show
```

После публикации Quality Gate процедура `post-release-quality-gate` выбирает проверенный тег в `provider_release`, если выпуск поддерживает интерфейсы включённых edit-проверок. Сначала процедура проверяет и устанавливает asset в локальный release cache, затем меняет selector через `quality_settings.py update`, сохраняя остальные параметры. Этот выбор общий для всех репозиториев активной установки Codex и не меняет их `quality.policy_release`. Смена только версии provider не требует повторной регистрации, потому что обработчики читают настройки при запуске и используют исходники из checkout. Если изменились сами файлы `codex_hooks/`, обновите регистрацию по инструкции в [руководстве по установке](INSTALLATION.md).

Для каждого целевого репозитория с манифестом объявите Python-компоненты и зависимости, нужные инструментам. Затем из корня этого репозитория выполните `quality-gate sync`, `quality-gate setup` и `quality-gate doctor`. `setup` готовит только компоненты этого репозитория. При изменении зависимостей повторите подготовку и диагностику. Изменения содержимого stubs и полей `stub_roots`/`source_roots` требуют повторной edit-проверки; сами по себе они не меняют fingerprint managed runtime и не требуют нового `setup`. Хук во время правки ничего не скачивает и не устанавливает.

Чтобы временно отключить Types во всех репозиториях этой установки Codex, загрузите текущий объект `current`, удалите только `types` из `$selection.enabled` и передайте объект в `quality_settings.py --file $settingsPath update` тем же способом, что в примере выше. Сохраните остальные поля. Чтобы включить Types снова, прочитайте актуальный объект, выберите совместимый точный `provider_release`, добавьте `types` и снова выполните `update`. Команда `rollback` настроек восстанавливает предыдущее целое состояние, поэтому после смены выпуска проверьте, что она не вернула старый provider. `typecheck = false` действует только на один компонент одного репозитория.

При `types` компонент должен быть доступен для mypy. Укажите в `dependency_inputs` файлы зависимостей с импортируемыми пакетами и файлами описания типов. Если пакет не содержит описаний типов, подготовьте совместимый пакет заглушек. Поле `stub_roots` для локальных `.pyi` допустимо только в выпуске, который реализует этот контракт. Поддержка в исходниках checkout и нижняя граница версии policy сами по себе не доказывают поддержку опубликованным движком. Проверяйте манифест выбранным выпуском через `quality-gate validate` перед подготовкой runtime. Поддерживаемый `typecheck = false` отключает Types только для объявленного компонента; отсутствующее поле означает включённую проверку в policy `v3.1.0` и новее, старые policy могут отвергать поле. `doctor: ready` подтверждает runtime, но не наличие типов для каждого импорта. Причина `unchecked/dependencies` указывает на отсутствующий типовой контекст.

Без манифеста Types использует корневую `.venv` без system-site-packages. Подготовьте в ней зависимости, stubs и версию mypy, которую требует policy. Глобальные системные пакеты не заменяют эту `.venv`.

## Установка и восстановление Python Quality

Запустите команды из корня checkout:

```powershell
python -B codex_hooks/python_quality/install_python_quality.py status
python -B codex_hooks/python_quality/install_python_quality.py prepare
python -B codex_hooks/python_quality/install_python_quality.py activate
python -B codex_hooks/python_quality/install_python_quality.py rollback
```

`status` показывает состояние квитанции, а не проверяет актуальность исходников и реальную доставку событий. `prepare` создаёт или сверяет управляемые регистрации и локальные файлы состояния. `activate` проверяет именно выбранные механизмы и включает установку. Если выбран `types`, передайте `--typing-probe-root <абсолютный-путь>` к заранее подготовленному проекту с корректным `probe.py`; activation probe действительно запускает проверку и ничего не устанавливает. `rollback` отменяет собственную фоновую работу, очищает список включённых механизмов и удаляет шесть групп Python Quality, сохраняя чужие регистрации.

Изменения установщика в `hooks.json` выполняются под общей блокировкой. По умолчанию ожидание блокировки ограничено 10 секундами; значение можно изменить полем `install_lock_wait_seconds` объекта `current` в `hooks/_shared/python-quality.json`. Допустимый диапазон — от 0.1 до 120 секунд. Если блокировка не освободится вовремя, установщик завершится до записи `hooks.json`.

Если изменились исходники после установки, последовательно выполните `rollback`, `prepare`, восстановите нужный список механизмов поддерживаемым `update`, затем `activate`. При переносе активного checkout выполните из нового корня:

```powershell
python -B codex_hooks/python_quality/install_python_quality.py relocate
```

`relocate` обновляет пути в принадлежащих хуку регистрациях и квитанции. Она сохраняет выбранные механизмы и посторонние регистрации. Если `status` сообщает `active`, но событие даёт `Restore hook prerequisites`, проверьте соответствие исходников квитанции и повторите подготовку установки после отката.

## Post-edit для apply_patch

Регистрация Post-edit независима от шести групп Python Quality. Её установщик добавляет только обработчик `PostToolUse` с matcher-ом `apply_patch`:

```powershell
python -B codex_hooks/python_quality/install_post_edit_hook.py status
python -B codex_hooks/python_quality/install_post_edit_hook.py install
python -B codex_hooks/python_quality/install_post_edit_hook.py uninstall
```

При активном Python Quality обработчик передаёт изменённые пути общему координатору. Когда Python Quality не активен, применяется запасной обработчик: `ruff check --fix`, `ruff format` для изменённых `.py` и встроенный поиск секретов по поддерживаемым файлам. При `CODEX_POST_EDIT_HEAVY_SECURITY=1` он дополнительно запускает Semgrep и detect-secrets. Fallback не запускает Integrity или Types. Ошибки Ruff и безопасности в этом режиме возвращаются блокирующим ответом после правки; правка уже произошла и автоматически не отменяется. Post-edit не запускает тесты проекта. `uninstall` удаляет только свою регистрацию PostToolUse.


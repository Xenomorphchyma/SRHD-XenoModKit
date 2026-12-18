# Команды SRHD ModKit 0.10.2

Все команды выполнять из `<MODKIT_ROOT>` — корня репозитория с `srhd.py`. Пути с пробелами заключать в кавычки. Добавлять `--json` для машинного разбора: код `0` означает успех, `2` — найденные блокирующие проблемы, `3` — не выполнившуюся audit-проверку, `1` — прочую операционную ошибку.

## Аудит и релиз

```powershell
python -B srhd.py audit "<MOD>" --profile dev --json
python -B srhd.py audit "<MOD>" --profile release --json
python -B srhd.py release check "<MOD>" --prefix OtherMods/MyMod --json
python -B srhd.py release build "<MOD>" "<RELEASES>/MyMod.zip" --prefix OtherMods/MyMod --json
python -B srhd.py release build "<MOD>" "<RELEASES>/MyMod-bin.zip" --prefix OtherMods/MyMod --strip-sources --json
python -B srhd.py release plan "<MOD>" "<GAME>/Mods" --prefix OtherMods/MyMod --json
python -B srhd.py release deploy "<MOD>" "<GAME>/Mods" --prefix OtherMods/MyMod --dry-run --json
python -B srhd.py release deploy "<MOD>" "<GAME>/Mods" --prefix OtherMods/MyMod --overwrite --json
python -B srhd.py release upgrade-check "<OLD_MOD>" "<NEW_MOD>" --json
```

`--prefix` задаёт точный путь относительно `Mods` и корень ZIP; без него
используется имя папки мода. Дополнения: `--warnings-as-errors`, `--require-complete`, `--allow CODE`,
`--allow CODE:GLOB`, `--exclude GLOB`, `--overwrite`. Служебные JSON создаются
рядом с ZIP. `release build --strip-sources` исключает верхнеуровневые
`SOURCE`/`SOURCES`, RSON/RSM/SVR и известные служебные текстовые исходники.

`release deploy` публикует точную игровую папку под корнем второго аргумента.
Исходники исключаются по умолчанию; `--include-sources` оставляет их для
отладочной копии. При повторном вызове требуется `--overwrite`: новая папка
сначала собирается и проверяется по SHA-256, затем целиком заменяет старую без
слияния. При ошибке прежняя папка восстанавливается. `ModCFG.txt` не меняется.

`release plan` и `deploy --dry-run` не изменяют цель и перечисляют `added`,
`changed`, `removed`, `identical`, `excluded`, точный destination и полный
audit. Для оставшейся после сбоя транзакции:

```powershell
python -B srhd.py doctor deployments "<GAME>/Mods" --json
python -B srhd.py release rollback "<GAME>/Mods/OtherMods/MyMod" --json
python -B srhd.py release cleanup-transactions "<GAME>/Mods" --json
python -B srhd.py release cleanup-transactions "<GAME>/Mods" --apply --json
```

`cleanup-transactions` без `--apply` только строит план. Резервная копия не
удаляется с обычным `--apply`; `--force` использовать лишь после осознанного
отказа от восстановления. Оставшийся после аварии lock также требует
`--apply --force` и не удаляется, пока PID активен или его завершение не доказано.

## Декларативный проект

Если рядом есть `srhd-modkit.toml`, предпочитать единый project workflow:

```powershell
python -B srhd.py project init "<WORK>/ExistingMod" --json
python -B srhd.py project plan --variant release --json
python -B srhd.py project doctor --json
python -B srhd.py project validate --json
python -B srhd.py project build --variant release --json
python -B srhd.py project deploy --variant earth-test --target game --dry-run --json
python -B srhd.py project publish --variant release --json
python -B srhd.py project clean --json
```

Общий TOML описывает `mod_root`, prefix, DAT/RSON/RSM/copy-артефакты,
варианты, overlays и publish. Локальные абсолютные пути должны находиться в
непубликуемом `srhd-modkit.local.toml`. Кэш включён по умолчанию и безопасен
только при совпадении хэшей входов, параметров и инструментов; восстановленный
результат всё равно проходит полный аудит. Старые ключи ограничиваются тремя
ревизиями на артефакт/вариант, 256 записями и 2 ГиБ суммарно; ключи текущей
сборки защищены. `cache.maintenance` в JSON показывает фактическую очистку.
`--no-cache` отключает его для одного запуска. Подробная схема:
`<MODKIT_ROOT>/PROJECTS_RU.md`.

`project init` не угадывает неоднозначные связи. Найденные `.csproj`,
`.vcxproj`, CMake/SLN, DLL и EXE оформляются как `external_builds`; режим
`unconfigured` блокирует сборку до явного подтверждения prebuilt outputs.
`project plan` не компилирует и показывает причины cache miss и итоговые файлы.
`project deploy --dry-run` не меняет целевую папку, но выполняет проектную
сборку и может обновить `.srhd-build`/`.srhd-cache`. `project clean` без
`--apply` является только dry-run; `--build` и `--cache` включаются явно.

## Меню XenoNativeLoader 0.8.4

```powershell
python -B srhd.py native init "<WORK>/Demo" --id Demo --settings
python -B srhd.py native log "<GAME>/XenoNative.log" --json
```

Режим каждого ключа проверяйте по `settings_policy`. Встраивание `XENO_DEFAULT_INI` работает при `project build` на Windows для автоматических DLL. См. `NATIVE_LOADER_RU.md`.

## XenoNativeLoader Host API V1 (0.6.5+, проверено 0.8.0)

```powershell
python -B srhd.py native init "<WORK>/MyNativeMod" --id MyNativeRuntime --json
powershell -File "<WORK>/MyNativeMod/SOURCE/Native/build.ps1"
python -B srhd.py native inspect "<WORK>/MyNativeMod/Native/MyNativeRuntime.XenoPlugin.dll" --json
python -B srhd.py native validate "<WORK>/MyNativeMod" --json
```

Loader необязателен и не включён в ModKit. Проверенная версия 0.8.0 и реальные
примеры automatic/manifest-плагинов доступны в
`https://github.com/Xenomorphchyma/XenoMods`.

Проверка не загружает DLL: доказываются discovery, INI, безопасные пути, x86
PE32 и ABI exports. Runtime ID, capabilities и хуки оставлять Loader/игре.
`script lint-runtime <MOD>` дополнительно замыкает литеральные ImportedFunction
через Main.dat ScriptLibs, ScriptName binding, arity и точный PE export.

## Языки и машинные схемы

```powershell
python -B srhd.py lang extract "<MOD>/CFG/Rus/Lang.dat" "<WORK>/Rus.txt"
python -B srhd.py lang build "<WORK>/Rus.txt" "<OUT>/Lang.dat"
python -B srhd.py lang diff "<WORK>/Rus.txt" "<WORK>/Eng.txt" --json
python -B srhd.py lang coverage "<MOD>" --base Rus --json
python -B srhd.py schema list --json
python -B srhd.py schema show srhd-modkit-audit-v1
python -B srhd.py schema validate "<WORK>/audit.json" --json
```

`lang coverage` следует языкам из ModuleInfo и проверяет отсутствующие ключи,
пустые значения и code stubs. JSON Schema поставляются внутри wheel и не
требуют `jsonschema` либо другого Python-пакета.

## DAT / BlockPar

```powershell
python -B srhd.py dat tree "<WORK>/Main.dat" --json
python -B srhd.py dat get "<WORK>/Main.dat" Data/Script --json
python -B srhd.py dat decode "<WORK>/Main.dat" "<TEMP>/Main.txt"
python -B srhd.py dat encode "<TEMP>/Main.txt" "<OUT>/Main.dat"
python -B srhd.py dat set "<WORK>/Main.dat" "<OUT>/Main.dat" --node Data/SE/Ship --key Cost --value 1500
python -B srhd.py dat patch "<WORK>/Main.dat" "<OUT>/Main.dat" "<WORK>/patch.json"
python -B srhd.py dat validate "<OUT>/Main.dat" --json
```

Для создания отсутствующего параметра добавлять `--create`; для всех одноимённых — `--all`. Путь повторного узла задавать как `Name[2]`.

## Скрипты

```powershell
python -B srhd.py script audit-mod "<MOD>" --json
python -B srhd.py script lint-runtime "<MOD>" --strict --json
python -B srhd.py script info "<WORK>/Script.rson" --json
python -B srhd.py script validate "<WORK>/Script.rson" --json
python -B srhd.py script search "<WORK>/Script.rson" ScriptRun --json
python -B srhd.py script set-code "<WORK>/Script.rson" "<OUT>/Script.rson" --id 42 --field Code --code-file "<WORK>/code.txt"
python -B srhd.py script set-code "<WORK>/Script.rson" "<OUT>/Script.rson" --id 17 --field OnActCode --code-file "<WORK>/player-buy.txt"
python -B srhd.py script set-events "<WORK>/Script.rson" "<OUT>/Script.rson" --id 17 --event t_OnEnteringForm
python -B srhd.py script build "<OUT>/Script.rson" --scr "<OUT>/Script.scr" --lang "<OUT>/Lang.txt"
python -B srhd.py script build "<OUT>/Script.rson" --scr "<OUT>/Script.scr" --lang "<OUT>/Lang.dat"
python -B srhd.py script build "<OUT>/Recovered.rson" --scr "<OUT>/Recovered.scr" --lang "<OUT>/Recovered.lang.txt" --lang-dat "<OUT>/Lang.dat" --lang-base "<WORK>/KnownGood/Lang.dat"
python -B srhd.py script decompile "<WORK>/Script.scr" "<OUT>/Script.rson" --lang-dat "<WORK>/Lang.dat" --json
python -B srhd.py script decompile "<WORK>/Script.scr" "<OUT>/Script.rson" --lang-dat "<WORK>/Lang.dat" --fallback-without-lang --json
python -B srhd.py script decompile "<WORK>/Script.scr" "<OUT>/Script.rson" --deep-roundtrip --json
python -B srhd.py script compare-scr "<WORK>/Original.scr" "<WORK>/Patched.scr" --json
python -B srhd.py script compare-storage "<WORK>/Old.rson" "<WORK>/New.rson" --json
python -B srhd.py script inspect-scr "<OUT>/Script.scr" --json
```

Также доступны `set-field`, `clone-object`, `add-link`, `delete-link`, `delete-object`, `register` и `convert`. Перед точечным изменением смотреть `python -B srhd.py script <command> --help`.

Небольшой проект RScript использует 60-секундное окно без подтверждённого прогресса и общий предел от 600 секунд; крупный получает адаптивно больше времени по размеру, объектам и строкам кода. Положительный параметр timeout задаёт явный общий предел; ноль у `build --timeout`, обоих таймаутов `decompile` и одноимённых параметров `compare-scr` отключает оба ограничения. Непроверенный RSON сохранять только отдельным явным `--keep-unverified`; штатный output остаётся fail-closed.

`script build --lang *.txt` сохраняет проверенный сырой UTF-16LE-фрагмент
RScript `number=value`. Путь `--lang *.dat` либо отдельный `--lang-dat` означает
игровой BlockPar DAT: полный/пустой фрагмент оборачивается и проверяется,
`incomplete` после декомпиляции без диалогов требует `--lang-base`. База должна
содержать `Script/<ScriptName>` и все используемые ключи; в этом режиме она
сохраняется побайтно. `invalid` с `�`, control или не-CP1251 текстом блокирует
SCR и язык даже при exit code RScript 0.
Если headless-контроллер завершил RScript уже после появления файлов,
`script build` дополнительно требует проверенный `SCR → RSON → SCR` и совпадение
структуры с исходным RSON; provisional output без этого не публикуется.

`script build --allow CODE[:GLOB]` подавляет только точный runtime-код и
сохраняет его в JSON как `suppressed`; общего выключателя lint нет. В проекте
существующее `allow` применяется и к RSON-компиляции, и к release-аудиту.
`TVar` с `Var.Type="Array"` создаёт массив без повторного `newarray`.
Явное удаление служебного элемента через `ArrayDelete(array, 0)` позволяет
обход с нуля до следующего сброса; это не доказывает непустоту массива.

`--fallback-without-lang` использовать только осознанно после диагностики ошибки
импорта: RSON будет проверен round-trip, но текст диалогов из Lang.dat потерян,
а fallback останется в JSON. `script validate` блокирует неправильную форму
`TItem`, пятый `TGroup`, а также `TGroup` без исходящих связей к `TPlanet` и
`TState`, и противоречия структуры диалогов до запуска RScript.
`script lint-runtime` дополнительно блокирует сырые `Item` в общих
TVar/массивах, сырые `Planet`/`Star`/`Ship` в долгоживущих TVar, разгрузку с
`ShipOut` в одном прямом пути и удаление текущего `GroupShip` при прямом обходе.
Исправлять код сохранением `Id(object)`, миграционным обнулением старой ссылки,
подтверждёнными `IdToPlanet`/`IdToShip`, границей хода после `OrderTakeOff` и
отдельным обратным обходом изменяемой группы. `IdToStar` не является встроенной
функцией игры: нужен локальный ограниченный обход `GalaxyStars()`/`GalaxyStar(i)`
либо сохранённая планета. Голый вызов блокируется как
`runtime-unsupported-engine-call`. Уменьшение индекса прямого цикла не считается
защитой; после обратного удаления завершать обработчик до следующего
`GroupCount` той же группы.

Lint также сверяет имена вызовов с API SRHD 2.1.2500, TVar, локальными объявлениями и
явными импортами; проверяет one-based динамические массивы после `newarray(1)`
или `ArrayClear`, Item-anchor у `RndObject`, повторное detach/unlink/free,
поздний hyperspace-guard после изменения приказа и повторное чтение изменённой
группы. Дополнительно блокируются `ShipStar` до доказательства normal-space и
завершённого взлёта, разыменование raw handle из `ShipGetBad`, вызов
`ShipIsTakeoff` для элемента `StarShips` без `ShipTypeN < t_RC`, persistent
`Array*` без `newarray` или графового `Var.Type="Array"`, разреженные ID объектов RSON и повторные локальные
объявления в одном runtime scope. Объектные вызовы за `&&`/`||` не считаются
защищёнными; guard нужно закончить отдельным оператором. Сравнение SCR включает
persistent-схему сохранения и смысловую карту диалогов. Предупреждения
`runtime-cleanup-without-turn-gate` и `runtime-stale-shipgetbad-follow` являются
intent-sensitive и блокируют только при `--strict`/`--warnings-as-errors`.
Для `StarRuins` и произвольного индекса `GalaxyStar` требуется null-guard.
Прямой обход `0 <= i < GalaxyStars()` без изменения `i` поддержан внутри цикла; повторный `ShipTypeN` после
типизированного `StarRuins(star, 'TYPE')` не нужен.

Для fixed `newarray(N)` допустимы индексы `0..N-1`; запасной слот не является
общим требованием. Ошибки выдаются только при доказанном выходе за границу или
нетипизированном чтении. `runtime-persistent-fixed-array-terminal-slot` — узкое
предупреждение для чтения `N-1` из другой функции реального межходового
Turn-графа; оно не блокирует обычный workflow без `--strict`.
`runtime-hot-growing-membership-scan` предупреждает о третьем мировом
множителе: например, BFS по звёздам с вложенным перебором кандидатов и линейным
поиском по растущей очереди. Плоский `S×S` допустим. Стоимость цикла
`GalaxyStars()` внутри пользовательского helper переносится по call graph;
скрытый `O(S²)` выводится как info, а верхняя оценка `O(S³)` — как warning с
вычисленным путём от `Turn`. Без `--strict` это не блокирует выпуск.
`Dist` также разыменовывает звёзды. Отдельный guard может быть доказан через
безопасный пользовательский predicate; `!object || object == other` допустим,
поскольку второй операнд только сравнивает handles. Отчёт показывает первое
незащищённое разыменование origin и не размножает каскадные сообщения.

`runtime-shipowner-class-discriminator-mismatch` блокирует `ShipOwner` со
специальным владельцем `5..7` для корабля, доказанного как `t_Ranger`; для
боевой стороны используйте `ShipStanding`. `runtime-nested-localization-wrapper`
агрегирует одинаково вложенные `CT(CT(...))` и `DAnswer(DAnswer(...))` до
компиляции, не затрагивая штатное `DAnswer(CT(...))`.

`runtime-custom-faction-emblem-unregistered` отличает точное встроенное
`SubFactionFixedStanding` от пользовательского литерала `ShipCustomFaction`.
Для пользовательской фракции должна существовать штатная эмблема 2.1.2500 либо
каталог мода должен зарегистрировать непустой `Data/Race/Emblem/2<фракция>` в
Main.dat; прямая и вложенная BlockPar-формы поддерживаются. Без Main.dat
отдельный RSON получает предупреждение, с Main.dat достижимый setter без
эмблемы становится блокирующей ошибкой.

## Ресурсы

```powershell
python -B srhd.py formats "<MOD>" --json
python -B srhd.py resource info "<WORK>/anim.gai" --json
python -B srhd.py resource verify "<WORK>/image.gi" --json
python -B srhd.py resource list "<WORK>/resources.pkg" --json
python -B srhd.py resource verify "<WORK>/resources.pkg" --json
python -B srhd.py resource extract "<WORK>/resources.pkg" "<TEMP>/unpacked"
python -B srhd.py resource build-gai "<TEMP>/frames" -o "<OUT>/anim.gai" --template "<WORK>/anim.gai"
python -B srhd.py resource build-pkg "<TEMP>/tree" "<OUT>/resources.pkg" --folder Mods --folder Section --folder ModName
python -B srhd.py convert gi-png "<WORK>/Images" -o "<TEMP>/PNG"
python -B srhd.py convert png-gi "<TEMP>/PNG" -o "<OUT>/Images" --mode 0_32
```

`build-pkg` по умолчанию использует подтверждённые штатными пакетами ZL02-блоки
по 64 КиБ и не принимает более крупные. `resource verify` возвращает ненулевой
код и `pkg-zl02-chunk-exceeds-game-compatible-size`, если старый или сторонний
PKG структурно распаковывается, но содержит неподтверждённую игровым reader
разбивку. Это не переименовывается в повреждение данных: JSON отдельно хранит
`structurally_valid`, `roundtrip_valid` и `game_runtime_compatibility`.

Для назначения `<MOD>/DATA/ItemsUseless` использовать `--mode 2`, если редкий
формат не подтверждён игровым тестом. Другой режим не блокируется, но
`ConversionItem.recommendations` и CLI сообщат
`gi-items-useless-mode-2-recommended`. `resource info/verify --json` для
декодируемого GI содержит объективную `alpha_geometry`.

GI/PNG преобразуются собственным кодеком ModKit без RangerTools и Pillow.
`0_32` точен по RGBA; `0_16` и `2` используют подтверждённое квантование.
GI типов `1/3/4` и нулевой холст остаются read-only/passthrough с `unsupported`.

HAI поддерживает только `info`, `list` и `verify`. Альтернативный PKG может получить `unsupported`; не преобразовывать его автоматически.

## Текстовые квесты

```powershell
python -B srhd.py quest info "<WORK>/Quest.qmm" --json
python -B srhd.py quest validate "<WORK>/Quest.qmm" --json
python -B srhd.py quest roundtrip "<WORK>/Quest.qmm" --json
python -B srhd.py quest export-json "<WORK>/Quest.qmm" "<OUT>/Quest.json"
python -B srhd.py quest build "<OUT>/Quest.json" "<OUT>/Quest.edited.qmm" --json
```

QM 2/3/4 и QMM 6/7 читаются нативно. `quest build` пишет QMM 7 во временный
файл, перечитывает его и публикует только при смысловом совпадении. Не заменять
существующий output без явного разрешения. Форматная проверка не заменяет
прохождение квеста в игре.
`quest info --json` содержит `location_images`, `locations_without_images` и
`image_usage`. Полный `audit --profile release` отдельно проверяет
`quest-cards`, `quest-media`, соответствие `Bm.PQI.*`, лишние ассеты,
рекомендуемые `343x394 RGB`, `Length`, `Dif`, `hardness` и ожидаемые песочные
часы. Реальный рендер и визуальная семантика статически не доказываются.

## Совместимость и служебные операции

```powershell
python -B srhd.py compat "<GAME>/Mods/ModCFG.txt" --mods-root "<GAME>/Mods" --json
python -B srhd.py modcfg "<GAME>/Mods/ModCFG.txt" --mods-root "<GAME>/Mods" --json
python -B srhd.py stage "<MODS>/Original" "<WORK>/Copy" --json
python -B srhd.py compare "<MODS>/Old" "<MODS>/New" --json
python -B srhd.py manifest "<MOD>" -o "<OUT>/MyMod.manifest.json"
python -B srhd.py doctor processes --json
python -B srhd.py doctor processes --terminate --json
python -B srhd.py doctor deployments "<GAME>/Mods" --json
```

`compat` не изменяет `ModCFG.txt`. В `srhd-modkit-modset-v1` поле
`configured_order` означает исходную позицию CurrentMod, `order` — стабильный
порядок по возрастанию `effective_priority`; отсутствующий Priority равен `0`,
а исходный список разрешает равенство. Поле `order_policy` фиксирует эти правила
машиночитаемо. Владельцы collision расположены в том же эффективном порядке,
но `resolution: unknown` сохраняется для недоказанной семантики наложения.

`stage` требует отсутствующую папку назначения и проверяет каждый скопированный файл по SHA-256.

## Python API

Основные экспорты: `audit_mod`, `audit_collection`, `build_release`, `plan_deploy`, `deploy_mod`, `load_project`, `build_project`, `deploy_project`, `publish_project`, `inspect_deployments`, `rollback_deployment`, `cleanup_deployments`, `analyze_modset`, `build_gai`, `build_pkg`, `Toolchain`, `load_blockpar`, `compare_storage_schemas`, `dialog_semantic_map`, `RgbaImage`, `inspect_gi`, `read_gi`, `write_gi`, `read_png`, `write_png`, `verify_gi`, `inspect_gai`, `inspect_hai`, `inspect_pkg`, `inspect_quest`, `verify_quest`, `export_quest_json`, `build_quest_from_json`, `inspect_hidden_processes`, `terminate_hidden_processes`. Новые JSON-схемы: `srhd-modkit-project-v1`, `srhd-modkit-project-build-v1`, `srhd-modkit-project-deploy-v1`, `srhd-modkit-project-publish-v1`, `srhd-modkit-deploy-plan-v1` и `srhd-modkit-deploy-transaction-v1`.

## Rangers.exe: сборки и хуки (`exe`)

- `exe identify <exe|папка>...` — сборка, профиль кода (legacy $O- / optimized $O+), SHA-256, дата в PE.
- `exe probe <exe|папка>... --source <runtime_scan.cpp>` или `--hooks hooks.json` — какие сигнатуры плагина находятся в каких EXE; `...Optimized...` = $O+.
- `exe port <old.exe> <new.exe>... --va 0x...` — перенос места хука: тот же профиль даёт точный адрес и сигнатуру, другой профиль — кандидатов.
- `exe sig <exe> --va 0x...` — кратчайшая уникальная сигнатура с маской адресов по `.reloc` (текст и C-массив).
- `--name <функция> --symbols native_ranges.json` вместо `--va`, если есть карта функций этого EXE. EXE не запускается и не меняется.

# XenoNativeLoader и SRHD ModKit

Поддерживаемый контракт: **XenoNativeLoader 0.6.5+**, C ABI Host API V1;
базовый шаблон проверен в игре с **0.8.0**. Меню требует **0.8.4**. Loader и готовые реальные примеры
модов публикуются отдельно в
**[XenoMods](https://github.com/Xenomorphchyma/XenoMods)** и не являются
обязательной зависимостью самого ModKit.
ModKit работает с нативной частью конкретного мода и не устанавливает общие
`dsound.dll`, `XenoCore.dll` или `XenoNative.ini` рядом с `Rangers.exe`.

## Быстрый старт

```powershell
python -B srhd.py native init D:\Work\MyNativeMod --id MyNativeRuntime --json
powershell -File D:\Work\MyNativeMod\SOURCE\Native\build.ps1
python -B srhd.py native validate D:\Work\MyNativeMod --json
python -B srhd.py project build D:\Work --json
```

`native init` создаёт `ModuleInfo.txt`, automatic INI, SDK header, минимальный
C++ plugin, `.def`, MSVC x86 build script и `srhd-modkit.toml`. Для владения
генератором галактики используется явный `--capability galaxy-generator`.

## Настройки в меню

Базовый шаблон доступен без дополнительных флагов. Для нового проекта с меню в отдельном каталоге выполните

```powershell
python -B srhd.py native init D:\Work\Demo\DemoMod --id Demo --settings
powershell -File D:\Work\Demo\DemoMod\SOURCE\Native\build.ps1
python -B srhd.py native validate D:\Work\Demo\DemoMod --json
python -B srhd.py project build D:\Work\Demo --json
python -B srhd.py native inspect D:\Work\Demo\.srhd-build\release\OtherMods\DemoMod\Native\Demo.XenoPlugin.dll
```

`--settings` добавляет Host API V1, SettingsV1 и тест отката. В консоли MSVC x86 выполните

```bat
cd /d D:\Work\Demo\DemoMod\SOURCE\Native\Demo
cl /nologo /std:c++17 /utf-8 /EHsc /W4 /WX /DXENO_SETTINGS_TEST Demo.cpp /Fe:settings-test.exe
settings-test.exe
```

Тест вызывает обработчик настроек, проверяет границы, применение и откат.
С загрузчиком 0.8.4 шаблон проверен на стенде. Работу самого мода нужно проверить в игре.

| Параметр | Когда применяется | Как реализовать |
|---|---|---|
| `Rules.Chance`, `Rules.Delay` | При нажатии «Применить» | Загрузить через `configGetInt`, указать те же границы в `Bind` и брать актуальные данные при каждом расчёте |
| `Rules.StartingCredits` | При создании следующей партии | Вызвать `request.NewGameOnly(L"Rules", L"StartingCredits")` перед `Bind` |
| `General.InstallHooks` | При запуске | Описать переключатель через `Describe(0,1,Restart)` и дать причину в `RequireRestart` |
| Неизвестный ключ | При запуске | Оставить `Restart` до проверки всех мест чтения значения |

`XenoDraftV1` хранит черновик для главного потока. `Query` описывает ключ, `Begin` копирует рабочий набор,
`Set` меняет копию, `Check` проверяет сочетание значений. Для фоновых читателей нужна синхронизация.
После проверки загрузчик записывает INI. `Publish` заменяет рабочие данные, `Rollback` возвращает прежние при отказе следующего мода.
Если есть правка с перезапуском, после подтверждения загрузчик проверяет изменённые параметры `Live` и сохраняет файлы без публикации в старом процессе.
Для DLL без `XenoPlugin_SettingsV1` сохраняется режим с перезапуском.

### Только для новой игры

В шаблоне `native init --settings` автор отмечает стартовый капитал через
`request.NewGameOnly(L"Rules", L"StartingCredits");`. При наведении на параметр
XenoCore показывает, что он действует только на новую партию. Решение о перезапуске
принимается отдельно. Для `Live` укажите границы через `Bind`. Для параметра,
который читается только при запуске, поставьте пометку перед `RequireRestart`.
Предыдущие версии SettingsV1 с более коротким запросом пропустят пометку.

Флаг сообщает игроку о поведении мода. Код мода сам должен использовать
значение только при создании партии. Настройки, влияющие на будущие события
уже загруженной партии, оставляйте без пометки.

Для исходного шаблона `native validate` распознаёт прямые вызовы `NewGameOnly`
с буквальными именами и возвращает подсказку `new_game_only_hint` в JSON.
Фактический ответ загруженного плагина проверяйте через `native log`.

### Встроенные значения

В варианте `[variants.release]` проекта с меню установлено `embed_native_defaults = true`.
При сборке на Windows ModKit встраивает одноимённый INI каждой автоматической DLL в ресурс `RCDATA / XENO_DEFAULT_INI`.
После проверки данных и экспортов отдельный INI удаляется только из временной копии проекта.
Подписывайте DLL после встраивания. Для проектов с манифестом и старых загрузчиков оставьте отдельный INI и выключенную опцию.
Без `--settings` встраивание по умолчанию выключено.

Загрузчик создаёт соседний INI при обнаружении плагина активного мода в `Mods/<категория>/<мод>/Native/`, включая вложенные папки.
При обновлении он дописывает недостающие ключи. Для сброса выбранного мода меню читает исходные значения из ресурса.
Диапазон для старого обработчика можно задать строкой `; -10..10` непосредственно над параметром.
Укажите `; @bool` строкой над переключателем. Отдельное значение 0 или 1 не определяет тип.
Для обычных чисел укажите диапазон. Статическая проверка использует подсказки INI и встроенный шаблон.
В исходном проекте с SettingsV1 она также распознаёт простые вызовы `request.Bind` с буквальными
именами и числовыми границами в `SOURCE/Native/<имя>/<имя>.cpp`. Вычисляемые границы могут
остаться неизвестны. В игре загрузчик получает окончательное описание через `Query`.

Меню помечает некорректные значения известных параметров. Исправьте число вручную или
используйте «Сбросить», затем подтвердите запись. Неоднозначные списки вроде `1;2;3`
без явного типа пропускаются. Для комментариев рекомендуем пробел перед `;` или `#`.
Черновик `XenoDraftV1` требует последовательности `Begin`, `Set`, `Check`, `Publish`.
После отказа повторите операцию с `Begin`. Откат возможен только после успешной публикации.

`native validate` проверяет файлы и выключенных модулей. Поле `host_api_minimum` относится
к ABI, `base_template_tested_version` — к проверке базового примера в игре, `settings_version`
и `embedded_ini_version` — к функциям 0.8.4. Установка внешнего INI рядом с DLL не понижает
заявленные требования встроенного шаблона. ModKit распознаёт также штатное расположение
`XenoHangarPaging.Runtime.dll` с `XENO_MANIFEST_INI` без записи на диск.

`project deploy --dry-run` показывает имена сохраняемых и удаляемых INI. Подробнее о
защите пользовательских настроек в [описании проектов](PROJECTS_RU.md).

### Проверка решения в игре

Откройте «Настройки модов», затем прочитайте журнал из папки игры

```powershell
python -B srhd.py native log "D:\Games\SRHD\XenoNative.log"
python -B srhd.py native log "D:\Games\SRHD\XenoNative.log" --session 20261219-123456-1000 --json
```

Без `--session` берётся последний сеанс. В отчёте показаны ключи из `settings_policy` для последнего открытия меню и события сохранения за сеанс.
Строка `settings_new_game_only` добавляет в отчёт «Только для новой игры»
и поле `new_game_only` в JSON. Ключ также остаётся в `live` либо `restart`.
`settings_save=live` означает подтверждение от обработчиков. `settings_save=restart` означает запись перед перезапуском.
При `settings_rollback=failed` проверьте имя плагина или путь к резервной копии и восстановите файл перед повторной попыткой.
Отсутствие данных в старом журнале не определяет поведение плагина.

## Discovery

Рекомендуемая структура:

```text
MyMod/
  ModuleInfo.txt
  Native/
    MyNativeRuntime.XenoPlugin.dll
    MyNativeRuntime.XenoPlugin.ini
```

Используйте один из двух вариантов регистрации для каждой DLL, не оба сразу:

```text
Вариант automatic (рекомендуется):
  Native/MyRuntime.XenoPlugin.dll
  Native/MyRuntime.XenoPlugin.ini       [Plugin] Enabled=1, Dll=MyRuntime.XenoPlugin.dll

Вариант manifest:
  XenoNativePlugin.ini                  [Plugin] Enabled=1, Dll=Native\MyRuntime.dll
  Native/MyRuntime.dll
```

`XenoNativePlugin.ini` внутри `Native/` с тем же DLL не нужен, если уже есть
automatic INI; дубликаты дают повторное обнаружение или неверный относительный
путь `Native\Native\...`. JSON-отчёт `native validate` содержит схему в поле `layout`.

Поддерживаются корневой `XenoNativePlugin.ini` и несколько
`Native/**/*.XenoManifest.ini`:

```ini
[Plugin]
Enabled=1
Dll=MyMod.Runtime.dll
Config=MyMod.ini
Legacy=0
```

`*.XenoPlugin.ini` зарезервирован для personal config одноимённой automatic
DLL. Пути `Dll` и `Config` не могут выходить за корень мода. INI читаются как
UTF-8, UTF-16LE BOM или CP1251/ANSI; bool принимает `1/0`, `true/false`,
`yes/no`, `on/off`.

## Граница статической проверки

`native inspect/validate` собственной библиотекой читают PE export directory и
проверяют x86 PE32, флаг DLL, `XenoPlugin_Query`, `XenoPlugin_Initialize`,
manifest, config, дубли discovery и пути. DLL при этом не загружается.

Вызов `XenoPlugin_Query` означал бы исполнение произвольного кода мода. Поэтому
ModKit не объявляет доказанными уникальный plugin ID, фактические
`exclusiveCapabilities`, сигнатуры конкретного `Rangers.exe` и успешность
хуков; JSON содержит `runtime_query_executed=false`. Эти свойства проверяет
XenoNativeLoader при старте игры. `DllMain`/Query должны быть без runtime-побочных
эффектов, а Initialize на неподдерживаемом EXE должен вернуть ошибку до частичной
мутации, чтобы Loader мог безопасно выбрать следующий capability-owner/fallback.

Регрессионный тест `test_native_scaffold_build_cache_and_release_with_real_msvc`
при наличии MSVC x86 и BlockPar создаёт новый scaffold, проверяет отказ при
отсутствующей DLL, собирает её и выполняет две проектные сборки с DAT-артефактом.
Он также проверяет cache hit, состав без исходников и одинаковый SHA-256 двух ZIP.
Кэш относится к DAT/SCR; нативная DLL остаётся явно подготовленным prebuilt-входом.
Без MSVC этот интеграционный тест пропускается, а статические PE/manifest-тесты
остаются доступными.

Если RScript обращается к плагину через `ImportedFunction`, native discovery и
PE-экспорт сами по себе недостаточны. В `CFG/Main.dat` нужны узел
`Data/ScriptLibs/<Library>`, `Path`, сигнатура каждой функции и параметр
`<ScriptName>=<Library>`. `script lint-runtime`, `script audit-mod`, project
build и release-аудит проверяют эту цепочку, включая число аргументов и точный
PE export, не загружая DLL.

### Функции, зарегистрированные самим legacy-плагином

Старые плагины могут добавлять функции непосредственно в таблицу RScript через
хуки Loader. Такие имена не обязаны быть PE-экспортами. ModKit поэтому ищет
точное совпадение вызываемого имени в ASCII/UTF-16 таблицах подключённой DLL.
Совпадение снимает ложную ошибку `runtime-unresolved-user-function`, но честно
выдаётся как `runtime-native-loader-function-unverified`: наличие строки ещё не
доказывает, что текущая версия Loader успешно установила хук. Если INI отключает
DLL, вызов остаётся блокирующей ошибкой.

Для современных и проверенных плагинов можно положить рядом с исходным DLL
машиночитаемый sidecar `*.XenoScriptApi.json`:

```json
{
  "schema": "srhd-modkit-native-script-api-v1",
  "dll": "Galaxy.XenoPlugin.dll",
  "functions": [
    {"name": "StarMapGetObjectCluster", "arity": 1}
  ]
}
```

Sidecar не исполняет DLL и не добавляется в игровой архив автоматически, если
лежит в `SOURCE/Native`. Для каждой функции можно указать несколько допустимых
арностей через массив `arity`; отсутствие арности оставляет только проверку
имени. Неверный манифест, отсутствующая DLL или несовпадение числа аргументов
блокируют аудит. Это позволяет описать такие вызовы, как
`StarMapGetObjectCluster(star)`, не маскируя настоящий `Not link var` при
отключённом или не загрузившемся Native Loader.

`srhd compat` использует для native-модов тот же эффективный порядок, что игра
и Loader: стабильную сортировку активных `CurrentMod` по возрастанию `Priority`
и проверку `Dependence`. Для каждой позиции отчёт показывает число найденных
плагинов. Совпадения runtime ID и эксклюзивных capabilities статически не
объявляются: для этого Loader должен безопасно вызвать Query при запуске игры.

## Проверка совместимости 0.8.0

Оба варианта scaffold `native init` (`--capability none` и `galaxy-generator`)
собраны MSVC как настоящие x86 PE32, прошли `native validate` и затем были
загружены настоящими `dsound.dll`/`XenoCore.dll` 0.8.0 в тестовой папке игры:
Loader нашёл их через `ModCFG.txt`, вызвал Query и Initialize, журнал показал
`plugin_load=loaded` и `capabilities=0x1` для генератора галактики. Теми же
статическими проверками без ошибок обработаны опубликованные нативные моды
XenoMods: XenoBigGalaxy, XenoCoalitionSupplyLines, XenoDomRangers и
XenoEquipmentInflation. Установку хуков в самом Rangers.exe проверяет только
запуск игры; найдутся ли сигнатуры плагина в конкретном EXE, заранее
показывает `exe probe --source <исходник>` (см. README_RU.md, раздел «Новый
Rangers.exe»).

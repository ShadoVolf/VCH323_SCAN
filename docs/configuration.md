# Конфигурация — settings.cfg

Файл `settings.cfg` создаётся при первом запуске рядом с exe (или
`webapp.py`) и **автоматически дополняется недостающими ключами** при
каждом старте — поведение перенято из TCH2200. Секретов, кроме пароля
подключения к MySQL, нет (NFR-06).

## Подключение к MySQL

```ini
host=указать_хост        ; сервер стенда (как в TCH2200)
port=3306
database=vch325          ; отдельная база, создаётся приложением
user=указать_пользователя
password=указать_пароль
charset=cp1251           ; кодовая страница как в TCH2200
```

Схема создаётся автоматически при первом старте (`db.MySQL.ensure_schema`,
DDL — [tools/create_tables.sql](../tools/create_tables.sql)); ручное
создание — тем же файлом через mysql-клиент.

## Локальный резерв SQLite (план v1.1)

```ini
sqlite_enabled=1          ; 0 — выключить резерв (не рекомендуется)
sqlite_path=.\vch325_local.db
sqlite_sync_batch=500    ; строк за пакет перезаписи в MySQL
```

## Автоматизация штатной программы

```ini
window_title_pattern=VCH325      ; заголовок окна ПО для поиска
start_label=Старт                ; подписи кнопок (RU/EN варианты
stop_label=Остановить            ;  задаёт vch_control)
click_timeout_s=3
```

## Режимы измерения (планировщик, этап 6)

```ini
default_mode=single        ; single | cycle | continuous
default_measure_s=3600     ; T — длительность замера, 1–86400 с
default_pause_s=0          ; P — пауза цикла, 0–86400 с
snapshot_interval_s=600    ; фиксация в непрерывном режиме
scheduler_autostart=0      ; 1 — автозапуск режима при старте приложения
scheduler_tick_s=0.2       ; шаг опроса фаз (замер/пауза)
```

## Захват скринов (этап 4)

```ini
screens_dir=.\screens
screenshot_interval_s=60
screenshot_ocr=0          ; OCR значений со скринов — выключен:
                           ;  значения берутся из CSV (FR-08)
```

## Мониторинг папки данных (этап 5)

```ini
data_dir=C:\VCH325\Data    ; папка данных ПО VCH325
archive_dir=.\archive     ; копии разобранных файлов
file_stable_s=3           ; дозревание: размер стабилен N секунд
```

## Запись в базу данных

```ini
full_spectra_to_db=0      ; полные кривые (7364 точки) в vch325_spectrum_full
samples_to_db=0           ; сырые отсчёты каналов в vch325_samples
cleanup_retention_days=90 ; хранение объёмных таблиц, 0 — не чистить
```

> Таблицы результатов измерения **v1.2** (`vch325_skdo_results` —
> СКДО 1/10/100 с по фильтрам; `vch325_fsh_results` — ФШ на отстройках
> 1…100 000 Гц; `vch325_measurements` — полные данные) пишутся всегда,
> независимо от этих ключей.

## Авторизация (как в TCH2200)

```ini
auth_users_table=пользователи
auth_roles_table=users_roles_id
auth_admin_role=Администратор
auth_operator_role=Оператор
auth_session_hours=12           ; срок cookie-сессии
auth_default_admin_password=сменить_при_первом_входе
```

## Веб-интерфейс

```ini
web_enabled=1
web_host=0.0.0.0        ; доступ из LAN
web_port=8000
```

## Порядок применения и правка

Ключи читаются при старте; смена значения — правка файла и
перезапуск. Незнакомые ключи сохраняются как есть. Пути относительно
местоположения exe (`.\screens` = рядом с exe).

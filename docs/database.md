# Схема базы данных vch325

Хранение двухуровневое: **локальный резерв SQLite** (`vch325_local.db`,
`local_db.py`) — истина при сбоях; **MySQL** (база `vch325`,
`db.py`) — основное хранилище. Каждая строка таблицы данных несёт
`sqlite_rowid` (уникальный ключ строки резерва): `INSERT IGNORE`
защищает от дублей при перезаписи, `REPLACE INTO` (--full) перезаписывает
значения MySQL значениями резерва.

## Таблицы данных (этапы 5 и 7)

| Таблица | Содержимое |
|---|---|
| `vch325_sessions` | сессии: режим (single/cycle/continuous), T, P, оператор, заметка |
| `vch325_events` | журнал: уровень, источник, сообщение |
| `vch325_screenshots` | скрины окна и графики: путь, вид |
| `vch325_spectrum_keypoints` | спектр на 7 стандартных частотах (FR-08) |
| `vch325_spectrum_full` | полные кривые спектра (по ключу `full_spectra_to_db`) |
| `vch325_skdo_points` | СКДО по сетке окон 1–1024 с |
| `vch325_samples` | сырые отсчёты каналов (по ключу `samples_to_db`) |
| `vch325_files` | журнал обработки файлов (без дублей: имя+размер) |

## Таблицы результатов измерения (план v1.2)

| Таблица | Срез |
|---|---|
| `vch325_skdo_results` | СКДО и кросс-СКДО по фильтрам `ch0`/`ch1`/`cross`, окна осреднения **1, 10, 100 с** |
| `vch325_fsh_results` | фазовые шумы дБ/Гц трёх кривых на отстройках **1, 10, 100, 1 000, 10 000, 100 000 Гц** |
| `vch325_measurements` | **полные данные**: спектр (вся сетка), отсчёты каналов, СКДО/кросс по всем окнам |

## Скрины-блобы и срезы данных измерения

| Таблица | Содержимое |
|---|---|
| `vch325_screenshot_blobs` | PNG-блобы скринов (MEDIUMBLOB): пишутся при каждом снимке при доступной MySQL, таблица создаётся при первом обращении; локально PNG всегда лежит в `screens/` |
| `vch325_measurement_snapshots` | срез данных измерения каждые `measurement_interval_s`: последний отсчёт каналов ch0/ch1, среднее последних 100, всего отсчётов, статус окна ПО |

Срезы пишутся в резерв SQLite всегда и в MySQL напрямую при доступности
(ключ `sqlite_rowid` — перезапись `db_sync.py` не дублирует строки);
блобы скринов при недоступной MySQL остаются локальными файлами
`screens/дата/…png` — путь записи учтён в `vch325_screenshots`.

```sql
-- пример: последний срез данных измерения
SELECT ts, ch0_last, ch0_mean, ch0_count, ch1_last, vch_running
FROM vch325_measurement_snapshots ORDER BY id DESC LIMIT 1;
```

```sql
-- пример: результаты СКДО последней сессии
SELECT filter, tau_s, value FROM vch325_skdo_results
WHERE session_id = (SELECT MAX(id) FROM vch325_sessions)
ORDER BY filter, tau_s;

-- ФШ на отстройках для кривой ИС
SELECT offset_hz, level_db FROM vch325_fsh_results
WHERE curve = 'DUT' ORDER BY offset_hz;
```

## Пользователи и роли (авторизация, этап 7)

| Таблица | Назначение |
|---|---|
| `пользователи` | Login (уникальный), Password (SHA-256 с солью), Role, FullName |
| `users_roles_id` | роли «Администратор», «Оператор» |

## Политика хранения (раздел 7)

`keypoints`, события, метаданные — постоянно; полные кривые и сырые
отсчёты (`vch325_spectrum_full`, `vch325_samples`) удаляются по истечении
`cleanup_retention_days` (90) — retention-очистка раз в сутки + кнопка
Администратора. Таблицы v1.2 — компактные срезы, хранятся постоянно.

Полный DDL: [tools/create_tables.sql](../tools/create_tables.sql);
схема создаётся автоматически при первом старте (`ensure_schema`).

## Перезапись SQLite → MySQL

```bash
python db_sync.py             # инкрементально: только новые строки
python db_sync.py --full      # REPLACE INTO: MySQL = резерв
```

`POST /api/db/sync` — то же из веб-интерфейса. Подробности:
[sqlite_local_backup.md](sqlite_local_backup.md).

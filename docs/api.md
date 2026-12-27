# REST API VCH325-WEB

Базовый адрес: `http://<станция>:18000`. Формат — JSON; ошибки —
HTTP-коды 4xx/5xx с понятным `detail` на русском.

## Проверка живости

```bash
curl http://localhost:18000/healthz
# {"ok": true, "app": "VCH325-WEB", "version": "1.0.0"}
```

## Управление измерением (этапы 6 и 8)

### Запуск замера

```bash
curl -X POST http://localhost:18000/api/scheduler/start \
  -H "Content-Type: application/json" \
  -d '{"mode": "cycle", "measure_s": 600, "pause_s": 60, "cycles": 10}'
```

* `mode` — `single` | `cycle` | `continuous`;
* `measure_s` (T) — 1–86 400 с; `pause_s` (P) — 0–86 400 с;
* `cycles` — число циклов (необязательно; отсутствует — «до Стопа»).

Ответ — состояние планировщика. Ошибки: `422` — параметры вне
диапазона; `409` — замер уже активен.

### Остановка

```bash
curl -X POST http://localhost:18000/api/scheduler/stop
```

Работает в любом режиме и любой фазе; `409` — замер не активен.

### Состояние планировщика

```bash
curl http://localhost:18000/api/scheduler/status
# {"available": true, "active": true, "mode": "cycle", "phase": "measure",
#  "measure_s": 600, "pause_s": 60, "cycles": 10, "cycle_count": 3,
#  "remain_s": 214, "session_id": 17}
```

## Состояние прибора и скрины

```bash
curl http://localhost:18000/api/vch/status        # окно, идёт измерение
curl -X POST http://localhost:18000/api/screenshots/now   # скрин сейчас
curl http://localhost:18000/api/screenshots      # последние PNG
curl http://localhost:18000/api/screenshots/last # метаданные + признак блоба
```

Последний скрин — PNG-байты: `GET /api/screenshots/last/image` — из
таблицы `vch325_screenshot_blobs` MySQL при доступности, иначе локальный
файл `screens/` (используется панелью и `/live`):

```bash
curl http://localhost:18000/api/screenshots/last/image --output last.png
```

Скрины пишутся в MySQL блобами при каждом снимке (таблица создаётся при
отсутствии); при недоступной БД PNG остаётся локальным файлом.

## Срезы данных измерения (каждые N минут)

```bash
curl http://localhost:18000/api/measurements
# {"state": {"enabled": true, "interval_s": 300, "running": true,
#  "written": 12, "in_db": 12, "failed": 0, "txt_dir": "C:\\VCH325\\TXT"},
#  "last": {"ts": "2026-12-27 10:05:00", "ch0_last": -150.1,
#  "ch0_mean": -149.8, "ch0_count": 25975, "ch1_last": ..., ...,
#  "vch_running": 1, "vch_elapsed_s": 3600}}
```

Срез (последний отсчёт каналов ch0/ch1, среднее последних 100, всего
отсчётов, статус окна ПО) пишется каждые `measurement_interval_s` в
отдельную таблицу `vch325_measurement_snapshots`: резерв SQLite — всегда,
MySQL — при доступности (таблица создаётся при отсутствии).

## Настройки БД и расположения файлов (страница /settings)

```bash
curl http://localhost:18000/api/settings
# {"db": {"host": "...", "port": "3306", "password_set": true,
#  "ok": true, "message": "подключение установлено"},
#  "paths": {"data_dir": "C:\\VCH325\\Data", "dat_dir": "C:\\VCH325\\DAT",
#  "txt_dir": "C:\\VCH325\\TXT", "screens_dir": ".\\screens", ...},
#  "dirs_exist": {...}, "intervals": {"screenshot_interval_min": 1,
#  "measurement_interval_min": 5}, "rotate_files_on_start": true}
```

Сохранение (запись в `settings.cfg` и применение без перезапуска —
фоновые потоки пересоздаются, активное измерение не прерывается):

```bash
curl -X POST http://localhost:18000/api/settings \
  -H "Content-Type: application/json" \
  -d '{"host": "db.example", "port": "3306", "user": "vch",
       "password": "...", "database": "vch325",
       "dat_dir": "C:\\VCH325\\DAT", "txt_dir": "C:\\VCH325\\TXT",
       "screenshot_interval_min": 1, "measurement_interval_min": 5,
       "rotate_files_on_start": true}'
```

Интервалы передаются в минутах и переводятся в секунды; пустой `password`
— прежний не меняется. Проверка предложенных параметров MySQL без
сохранения: `POST /api/settings/test-db`. HTML-страница с индикацией
(состояние MySQL, наличие папок): `GET /settings`.

## Сессии и результаты (этап 8)

```bash
curl "http://localhost:18000/api/sessions?from=2026-12-01&to=2026-12-26&page=1"
curl http://localhost:18000/api/sessions/17/values
# {"skdo": [{"filter": "ch0", "tau_s": 1, "value": 1.2e-11}, ...],
#  "fsh": [{"curve": "DUT", "offset_hz": 100, "level_db": -140.5}, ...],
#  "measurements": [...], "screenshots": [...]}
```

Экспорт CSV сессии (utf-8-sig): `GET /sessions/{id}/export.csv`.
PNG-графики сессии: `GET /sessions/{id}/plot/{spectrum|skdo|readouts}`.
Графики по последним файлам: `GET /plots/{spectrum|skdo|readouts}`.

## База данных

```bash
curl http://localhost:18000/api/db/status          # MySQL и SQLite
curl -X POST http://localhost:18000/api/db/sync \
  -H "Content-Type: application/json" -d '{"full": false}'   # перезапись
curl -X POST http://localhost:18000/api/db/cleanup  # Администратор: retention
```

## Авторизация (этап 7)

```bash
curl -X POST http://localhost:18000/api/login \
  -H "Content-Type: application/json" \
  -d '{"login": "admin", "password": "..."}' -c cookies.txt
curl http://localhost:18000/api/me -b cookies.txt
curl -X POST http://localhost:18000/api/logout -b cookies.txt
```

Cookie `vch325_session` — HttpOnly, 12 ч. Ошибки: `401` — неверная пара,
`429` — лимит попыток (5 подряд, минутная пауза), `503` — MySQL недоступна.

## Мониторинг папки данных

```bash
curl http://localhost:18000/api/files
# {"state": {"running": true, "data_dir": "C:\\VCH325\\Data",
#  "dirs": [{"label": "dat", "path": "C:\\VCH325\\DAT"},
#           {"label": "txt", "path": "C:\\VCH325\\TXT"}], ...},
#  "files": [{"name": "251226ch0.txt", "kind": "ch0", "status": "ok"}, ...]}
```

Папки наблюдения: `dat_dir` (файлы `.dat`/`.inf`/`.csv`) и `txt_dir`
(файлы каналов `ch0/ch1.txt`) — разные директории; пустые значения —
общая `data_dir`. Перед стартом замера файлы данных переименовываются
с суффиксом времени (`rotate_files_on_start`): прибор дописывает в них
при остановке/старте, ротация даёт ему свежие файлы.

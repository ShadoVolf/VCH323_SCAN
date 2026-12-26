# REST API VCH325-WEB

Базовый адрес: `http://<станция>:8000`. Формат — JSON; ошибки —
HTTP-коды 4xx/5xx с понятным `detail` на русском.

## Проверка живости

```bash
curl http://localhost:8000/healthz
# {"ok": true, "app": "VCH325-WEB", "version": "1.0.0"}
```

## Управление измерением (этапы 6 и 8)

### Запуск замера

```bash
curl -X POST http://localhost:8000/api/scheduler/start \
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
curl -X POST http://localhost:8000/api/scheduler/stop
```

Работает в любом режиме и любой фазе; `409` — замер не активен.

### Состояние планировщика

```bash
curl http://localhost:8000/api/scheduler/status
# {"available": true, "active": true, "mode": "cycle", "phase": "measure",
#  "measure_s": 600, "pause_s": 60, "cycles": 10, "cycle_count": 3,
#  "remain_s": 214, "session_id": 17}
```

## Состояние прибора и скрины

```bash
curl http://localhost:8000/api/vch/status        # окно, идёт измерение
curl -X POST http://localhost:8000/api/screenshots/now   # скрин сейчас
curl http://localhost:8000/api/screenshots      # последние PNG
```

## Сессии и результаты (этап 8)

```bash
curl "http://localhost:8000/api/sessions?from=2026-12-01&to=2026-12-26&page=1"
curl http://localhost:8000/api/sessions/17/values
# {"skdo": [{"filter": "ch0", "tau_s": 1, "value": 1.2e-11}, ...],
#  "fsh": [{"curve": "DUT", "offset_hz": 100, "level_db": -140.5}, ...],
#  "measurements": [...], "screenshots": [...]}
```

Экспорт CSV сессии (utf-8-sig): `GET /sessions/{id}/export.csv`.
PNG-графики сессии: `GET /sessions/{id}/plot/{spectrum|skdo|readouts}`.
Графики по последним файлам: `GET /plots/{spectrum|skdo|readouts}`.

## База данных

```bash
curl http://localhost:8000/api/db/status          # MySQL и SQLite
curl -X POST http://localhost:8000/api/db/sync \
  -H "Content-Type: application/json" -d '{"full": false}'   # перезапись
curl -X POST http://localhost:8000/api/db/cleanup  # Администратор: retention
```

## Авторизация (этап 7)

```bash
curl -X POST http://localhost:8000/api/login \
  -H "Content-Type: application/json" \
  -d '{"login": "admin", "password": "..."}' -c cookies.txt
curl http://localhost:8000/api/me -b cookies.txt
curl -X POST http://localhost:8000/api/logout -b cookies.txt
```

Cookie `vch325_session` — HttpOnly, 12 ч. Ошибки: `401` — неверная пара,
`429` — лимит попыток (5 подряд, минутная пауза), `503` — MySQL недоступна.

## Мониторинг папки данных

```bash
curl http://localhost:8000/api/files
# {"state": {"running": true, "data_dir": "C:\\VCH325\\Data", ...},
#  "files": [{"name": "251226ch0.txt", "kind": "ch0", "status": "ok"}, ...]}
```

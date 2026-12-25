"""Команда перезаписи локальной базы SQLite в MySQL (задача 7.7, план v1.1).

SQLite — локальный резерв результатов измерений (local_db.py): данные
копятся в нём независимо от доступности сервера. Эта команда переносит
их в основную базу MySQL по требованию оператора:

    python db_sync.py             инкрементально: только строки, которых
                                   ещё нет в MySQL (INSERT IGNORE — дублей
                                   не бывает даже при повторном запуске)
    python db_sync.py --full      полная перезапись: все строки резерва
                                   через REPLACE INTO (строки MySQL
                                   перезаписываются значениями из резерва)
    python db_sync.py --dry-run   показать объём переноса, ничего не делая
    python db_sync.py --tables vch325_events,vch325_files
                                   только указанные таблицы

Тот же запуск выполняется кнопкой на панели веб-интерфейса
(POST /api/db/sync). Прогресс сохраняется курсорами в таблице
vch325_sync_state: обрыв связи не теряет уже перенесённые пакеты.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import config_loader  # noqa: E402
import db  # noqa: E402
import local_db  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="db_sync.py",
        description="Перезапись локального резерва SQLite в MySQL (VCH325-WEB)")
    parser.add_argument("--config", default=None, metavar="FILE",
                        help="путь к settings.cfg (по умолчанию — рядом с webapp.py)")
    parser.add_argument("--full", action="store_true",
                        help="полная перезапись (REPLACE INTO); по умолчанию — "
                             "инкрементальная (INSERT IGNORE, только новое)")
    parser.add_argument("--dry-run", action="store_true",
                        help="показать объём переноса без записи в MySQL")
    parser.add_argument("--tables", default=None, metavar="T1,T2",
                        help="ограничить перезапись указанными таблицами")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = _build_parser().parse_args(argv)

    settings = config_loader.load_settings(args.config) if args.config \
        else config_loader.load_settings(str(Path(__file__).resolve().parent
                                             / "settings.cfg"))
    if not config_loader.get_bool(settings, "sqlite_enabled", True):
        print("Локальный резерв SQLite выключен (sqlite_enabled=0) — "
              "перезапись не требуется.")
        return 2

    base_dir = str(Path(args.config).resolve().parent) if args.config else None
    try:
        local = local_db.open_local_db(settings, base_dir=base_dir)
    except local_db.LocalDBError as exc:
        print(f"ОШИБКА: {exc}")
        return 2
    if local is None:  # защитная ветка: ключ мог измениться между проверками
        print("Локальный резерв выключен.")
        return 2

    tables: List[str] = ([t.strip() for t in args.tables.split(",")
                          if t.strip()] if args.tables
                         else list(local_db.SYNC_TABLES))
    unknown = [t for t in tables if t not in local_db.TABLE_COLUMNS]
    if unknown:
        print(f"ОШИБКА: неизвестные таблицы: {', '.join(unknown)}")
        local.close()
        return 2

    mode = "полная перезапись (--full)" if args.full else "инкрементальная"
    print(f"Локальный резерв: {local.path}")
    print(f"Режим: {mode}")
    print("Таблицы и объём переноса:")
    total = 0
    for table in tables:
        amount = (local.count(table) if args.full
                  else local.unsynced_count(table))
        total += amount
        print(f"  {table:30s} {amount:8d}")
    print(f"  {'ИТОГО':30s} {total:8d}")

    if args.dry_run:
        print("Просмотр (--dry-run): запись в MySQL не выполнялась.")
        local.close()
        return 0
    if total == 0 and not args.full:
        print("Новых строк нет — перезапись не требуется.")
        local.close()
        return 0

    if not config_loader.db_configured(settings):
        print("ОШИБКА: MySQL не настроена — заполните host, user и password "
              "в settings.cfg (раздел 6 плана). Данные сохранены в локальном "
              "резерве и будут перенесены после настройки сервера.")
        local.close()
        return 1

    my = db.MySQL(settings)
    try:
        my.connect()
        my.ensure_schema()
        report = db.sync_from_sqlite(
            local, my,
            batch=config_loader.get_int(settings, "sqlite_sync_batch", 500),
            full=args.full, tables=tables)
    except db.MySQLUnavailableError as exc:
        print(f"ОШИБКА: {exc}")
        print("Данные сохранены в локальном резерве и будут перенесены "
              "при повторном запуске команды.")
        my.close()
        local.close()
        return 1
    my.close()

    print("Отчёт о перезаписи:")
    for table, info in report["tables"].items():  # type: ignore[union-attr]
        print(f"  {table:30s} перенесено {info['pushed']:8d}")
    print(f"Всего перенесено строк: {report['total_pushed']} "
          f"({report['mode']}).")
    try:
        local.add_event(
            "INFO", "db_sync",
            f"Перезапись SQLite→MySQL ({report['mode']}): "
            f"{report['total_pushed']} строк")
    except local_db.LocalDBError:
        pass
    local.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

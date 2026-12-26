"""Тесты retention-очистки — этап 7, задача 3 (таблица 21).

Очистка удаляет строки старше cleanup_retention_days из объёмных
таблиц (vch325_spectrum_full, vch325_samples); keypoints, события
и метаданные не трогаются (раздел 7 плана). MySQL подменяется моком:
проверяются DELETE с правильным cutoff, commit и отчёт.
"""
from datetime import datetime, timedelta

import pytest

import db


class RetentionCursor:
    """Мок курсора: пишет выполненные DELETE, возвращает rowcount."""

    def __init__(self, deleted_per_call):
        self._deleted = iter(deleted_per_call)
        self.log = []
        self.rowcount = 0

    def execute(self, sql, params=()):
        if sql.startswith("DELETE"):
            self.rowcount = next(self._deleted)
            self.log.append((sql, params))
        self.rowcount = self.rowcount
        return None

    def close(self):
        pass


class RetentionMySQL:
    """Мок db.MySQL: cursor() возвращает RetentionCursor."""

    def __init__(self, deleted=(0, 0)):
        self.cur = RetentionCursor(deleted)
        self._conn = self
        self.committed = 0
        self.rollbacks = 0

    def cursor(self):
        return self.cur

    def commit(self):
        self.committed += 1

    def rollback(self):
        self.rollbacks += 1


def test_cleanup_deletes_old_rows():
    """Две таблицы, DELETE со срезом cleanup_retention_days, commit."""
    my = RetentionMySQL(deleted=(3, 10))
    report = db.cleanup_expired(my, retention_days=90)
    assert report["error"] is None
    assert report["deleted"] == 13
    assert report["tables"] == {"vch325_spectrum_full": 3,
                                "vch325_samples": 10}
    assert my.committed == 1
    # cutoff в DELETE — ровно 90 дней назад (формат даты MySQL)
    sql, params = my.cur.log[0]
    assert sql == "DELETE FROM `vch325_spectrum_full` WHERE ts < %s"
    cutoff = datetime.strptime(params[0], "%Y-%m-%d %H:%M:%S")
    assert abs((datetime.now() - cutoff) - timedelta(days=90)) < \
        timedelta(minutes=1)


def test_cleanup_zero_days_disabled():
    """cleanup_retention_days<=0 — очистка выключена, ничего не выполняется."""
    my = RetentionMySQL()
    report = db.cleanup_expired(my, retention_days=0)
    assert report["error"] is None and report["deleted"] == 0
    assert my.cur.log == []            # DELETE не выполнялись


def test_cleanup_failure_rolled_back_reported():
    """Ошибка DELETE: rollback, ошибка в отчёте (NFR-03)."""
    class Failing(RetentionMySQL):
        def cursor(self):
            cur = super().cursor()
            orig = cur.execute

            def execute(sql, params=()):
                if sql.startswith("DELETE"):
                    raise RuntimeError("таблица повреждена")
                return orig(sql, params)
            cur.execute = execute
            return cur

    my = Failing(deleted=(0, 0))
    report = db.cleanup_expired(my, retention_days=90)
    assert report["error"] and "не выполнена" in str(report["error"])
    assert my.rollbacks == 1


def test_retention_tables_only_volume():
    """Очищаются только объёмные таблицы (раздел 7: полн. кривые, отсчёты)."""
    assert set(db.RETENTION_TABLES) == {"vch325_spectrum_full",
                                        "vch325_samples"}

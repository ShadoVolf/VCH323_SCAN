-- VCH325-WEB — схема базы vch325 (раздел 7 плана разработки, план v1.1).
--
-- Автосоздаётся приложением при первом запуске (db.MySQL.ensure_schema);
-- этот файл — для ручного создания и проверки (этап 7, задача 1).
-- Каждая таблица данных содержит столбец sqlite_rowid — уникальный ключ
-- строки локального резерва SQLite (план v1.1): INSERT IGNORE защищает от
-- дублей при перезаписи, REPLACE INTO (--full) перезаписывает строки MySQL
-- значениями из резерва. Таблица vch325_sync_state живёт только в SQLite
-- (курсоры переноса) и здесь не создаётся.

CREATE DATABASE IF NOT EXISTS vch325 DEFAULT CHARACTER SET cp1251;

USE vch325;

CREATE TABLE IF NOT EXISTS vch325_sessions (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    started_at   DATETIME NOT NULL,
    stopped_at   DATETIME NULL,
    mode         VARCHAR(16) NOT NULL,
    measure_s    INT NULL,
    pause_s      INT NULL,
    operator     VARCHAR(64) NULL,
    note         TEXT NULL,
    sqlite_rowid BIGINT NULL,
    UNIQUE KEY uq_sqlite_rowid (sqlite_rowid),
    KEY idx_sessions_started (started_at)
) ENGINE=InnoDB DEFAULT CHARSET=cp1251;

CREATE TABLE IF NOT EXISTS vch325_events (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id   BIGINT NULL,
    ts           DATETIME NOT NULL,
    level        VARCHAR(8) NOT NULL,
    source       VARCHAR(32) NOT NULL,
    message      TEXT NOT NULL,
    sqlite_rowid BIGINT NULL,
    UNIQUE KEY uq_sqlite_rowid (sqlite_rowid),
    KEY idx_events_session (session_id, ts)
) ENGINE=InnoDB DEFAULT CHARSET=cp1251;

CREATE TABLE IF NOT EXISTS vch325_screenshots (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id   BIGINT NULL,
    ts           DATETIME NOT NULL,
    kind         VARCHAR(16) NOT NULL,
    path         VARCHAR(512) NOT NULL,
    sqlite_rowid BIGINT NULL,
    UNIQUE KEY uq_sqlite_rowid (sqlite_rowid),
    KEY idx_screens_session (session_id, ts)
) ENGINE=InnoDB DEFAULT CHARSET=cp1251;

CREATE TABLE IF NOT EXISTS vch325_spectrum_keypoints (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id   BIGINT NULL,
    ts           DATETIME NOT NULL,
    curve        VARCHAR(16) NOT NULL,
    f_hz         DOUBLE NOT NULL,
    level_db     DOUBLE NOT NULL,
    sqlite_rowid BIGINT NULL,
    UNIQUE KEY uq_sqlite_rowid (sqlite_rowid),
    KEY idx_keypoints_session (session_id, curve)
) ENGINE=InnoDB DEFAULT CHARSET=cp1251;

CREATE TABLE IF NOT EXISTS vch325_spectrum_full (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id   BIGINT NULL,
    ts           DATETIME NOT NULL,
    curve        VARCHAR(16) NOT NULL,
    f_hz         DOUBLE NOT NULL,
    level_db     DOUBLE NOT NULL,
    sqlite_rowid BIGINT NULL,
    UNIQUE KEY uq_sqlite_rowid (sqlite_rowid),
    KEY idx_full_session (session_id, curve)
) ENGINE=InnoDB DEFAULT CHARSET=cp1251;

CREATE TABLE IF NOT EXISTS vch325_skdo_points (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id   BIGINT NULL,
    ts           DATETIME NOT NULL,
    kind         VARCHAR(16) NOT NULL,
    curve        VARCHAR(16) NOT NULL,
    tau_s        DOUBLE NOT NULL,
    value        DOUBLE NOT NULL,
    sqlite_rowid BIGINT NULL,
    UNIQUE KEY uq_sqlite_rowid (sqlite_rowid),
    KEY idx_skdo_session (session_id, kind)
) ENGINE=InnoDB DEFAULT CHARSET=cp1251;

CREATE TABLE IF NOT EXISTS vch325_samples (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id   BIGINT NULL,
    channel      TINYINT NOT NULL,
    idx          BIGINT NOT NULL,
    value        DOUBLE NOT NULL,
    sqlite_rowid BIGINT NULL,
    UNIQUE KEY uq_sqlite_rowid (sqlite_rowid),
    KEY idx_samples_session (session_id, channel, idx)
) ENGINE=InnoDB DEFAULT CHARSET=cp1251;

CREATE TABLE IF NOT EXISTS vch325_files (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id   BIGINT NULL,
    name         VARCHAR(256) NOT NULL,
    kind         VARCHAR(8) NOT NULL,
    size         BIGINT NULL,
    mtime        DATETIME NULL,
    processed_at DATETIME NOT NULL,
    sqlite_rowid BIGINT NULL,
    UNIQUE KEY uq_sqlite_rowid (sqlite_rowid),
    KEY idx_files_name (name)
) ENGINE=InnoDB DEFAULT CHARSET=cp1251;

-- Таблицы результатов измерения (план v1.2): СКДО по фильтрам,
-- фазовые шумы на отстройках, полные данные — переносятся из резерва
-- SQLite перезаписью db_sync.py / POST /api/db/sync (INSERT IGNORE).
CREATE TABLE IF NOT EXISTS vch325_skdo_results (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id   BIGINT NULL,
    ts           DATETIME NOT NULL,
    filter       VARCHAR(8) NOT NULL,      -- ch0 | ch1 | cross
    tau_s        DOUBLE NOT NULL,          -- окно осреднения: 1 | 10 | 100 с
    value        DOUBLE NOT NULL,
    sqlite_rowid BIGINT NULL,
    UNIQUE KEY uq_sqlite_rowid (sqlite_rowid),
    KEY idx_skdo_results_session (session_id, filter, tau_s)
) ENGINE=InnoDB DEFAULT CHARSET=cp1251;

CREATE TABLE IF NOT EXISTS vch325_fsh_results (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id   BIGINT NULL,
    ts           DATETIME NOT NULL,
    curve        VARCHAR(16) NOT NULL,      -- REF1-DUT | REF2-DUT | DUT
    offset_hz    DOUBLE NOT NULL,           -- 1 … 100000 Гц
    level_db     DOUBLE NOT NULL,
    sqlite_rowid BIGINT NULL,
    UNIQUE KEY uq_sqlite_rowid (sqlite_rowid),
    KEY idx_fsh_results_session (session_id, curve, offset_hz)
) ENGINE=InnoDB DEFAULT CHARSET=cp1251;

CREATE TABLE IF NOT EXISTS vch325_measurements (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id   BIGINT NULL,
    ts           DATETIME NOT NULL,
    kind         VARCHAR(16) NOT NULL,     -- spectrum | sample | skdo
    label        VARCHAR(16) NOT NULL,     -- кривая/канал/кросс-пара
    x            DOUBLE NOT NULL,           -- частота Гц | индекс | окно с
    y            DOUBLE NOT NULL,           -- дБ/Гц | значение | отклонение
    sqlite_rowid BIGINT NULL,
    UNIQUE KEY uq_sqlite_rowid (sqlite_rowid),
    KEY idx_measurements_session (session_id, kind, label)
) ENGINE=InnoDB DEFAULT CHARSET=cp1251;

-- PNG-блобы скринов: пишутся фоновым захватом при доступной MySQL
-- (db.store_screenshot_blob, таблица создаётся при первом обращении);
-- локально PNG всегда лежит в screens_dir (NFR-03).
CREATE TABLE IF NOT EXISTS vch325_screenshot_blobs (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id   BIGINT NULL,
    ts           DATETIME NOT NULL,
    kind         VARCHAR(16) NOT NULL,     -- window | plot
    path         VARCHAR(512) NULL,         -- относительный путь локального PNG
    png          MEDIUMBLOB NOT NULL,
    size_bytes   INT NOT NULL,
    KEY idx_blobs_ts (ts)
) ENGINE=InnoDB DEFAULT CHARSET=cp1251;

-- Срезы данных измерения каждые measurement_interval_s: последний отсчёт
-- каналов ch0/ch1 (файлы каналов — txt_dir), среднее последних 100, всего
-- отсчётов и статус окна ПО. Резерв SQLite — всегда; прямая запись в MySQL
-- при доступности и перенос db_sync позже (ключ sqlite_rowid — без дублей).
CREATE TABLE IF NOT EXISTS vch325_measurement_snapshots (
    id            BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id    BIGINT NULL,
    ts            DATETIME NOT NULL,
    ch0_last      DOUBLE NULL,
    ch0_mean      DOUBLE NULL,
    ch0_count     BIGINT NULL,
    ch1_last      DOUBLE NULL,
    ch1_mean      DOUBLE NULL,
    ch1_count     BIGINT NULL,
    vch_running   TINYINT NULL,            -- 1/0/NULL — окно ПО не прочитано
    vch_elapsed_s BIGINT NULL,
    sqlite_rowid  BIGINT NULL,
    UNIQUE KEY uq_sqlite_rowid (sqlite_rowid),
    KEY idx_snapshots_ts (ts)
) ENGINE=InnoDB DEFAULT CHARSET=cp1251;

-- Учётные записи и роли — как в TCH2200 (авторизация, этап 7, задачи 4–5).
CREATE TABLE IF NOT EXISTS пользователи (
    ID       INT AUTO_INCREMENT PRIMARY KEY,
    Login    VARCHAR(64) NOT NULL UNIQUE,
    Password VARCHAR(255) NOT NULL,
    Role     INT NOT NULL,
    FullName VARCHAR(128) NULL
) ENGINE=InnoDB DEFAULT CHARSET=cp1251;

CREATE TABLE IF NOT EXISTS users_roles_id (
    ID   INT AUTO_INCREMENT PRIMARY KEY,
    Name VARCHAR(64) NOT NULL UNIQUE
) ENGINE=InnoDB DEFAULT CHARSET=cp1251;

"""SQLite 持久化；每次连接启用外键，发布进程与界面通过数据库交换状态。"""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
 id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, ip TEXT NOT NULL UNIQUE,
 model TEXT NOT NULL CHECK(model='AM521'), project TEXT NOT NULL,
 workshop TEXT NOT NULL, current_version TEXT NOT NULL DEFAULT '',
 target_version TEXT NOT NULL DEFAULT '', online INTEGER,
 updated_at TEXT NOT NULL, maintenance INTEGER NOT NULL DEFAULT 0,
 parameters TEXT NOT NULL, mock_online INTEGER NOT NULL DEFAULT 1,
 mock_fault TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS mock_runtime (
 device_id INTEGER PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
 version TEXT NOT NULL, parameters TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS versions (
 id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, notes TEXT NOT NULL,
 author TEXT NOT NULL, created_at TEXT NOT NULL, source_path TEXT NOT NULL,
 source_sha TEXT NOT NULL, git_commit TEXT NOT NULL, mock_only INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS artifacts (
 version_id TEXT REFERENCES versions(id), model TEXT NOT NULL,
 path TEXT NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL,
 PRIMARY KEY(version_id,model)
);
CREATE TABLE IF NOT EXISTS batches (
 id TEXT PRIMARY KEY, version_id TEXT NOT NULL REFERENCES versions(id),
 kind TEXT NOT NULL, reason TEXT NOT NULL, operator TEXT NOT NULL,
 status TEXT NOT NULL, pause_requested INTEGER NOT NULL DEFAULT 0,
 created_at TEXT NOT NULL, environment TEXT NOT NULL CHECK(environment='mock')
);
CREATE TABLE IF NOT EXISTS tasks (
 id INTEGER PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES batches(id),
 device_id INTEGER NOT NULL REFERENCES devices(id), device_code TEXT NOT NULL,
 model TEXT NOT NULL, ip TEXT NOT NULL, previous_version TEXT NOT NULL,
 expected_parameters TEXT NOT NULL, artifact_sha TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'waiting', error TEXT NOT NULL DEFAULT '',
 updated_at TEXT NOT NULL, retry_of INTEGER REFERENCES tasks(id),
 UNIQUE(batch_id,device_id)
);
CREATE INDEX IF NOT EXISTS task_batch ON tasks(batch_id,status);
CREATE TABLE IF NOT EXISTS parameter_backups (
 task_id INTEGER PRIMARY KEY REFERENCES tasks(id), payload TEXT NOT NULL,
 sha256 TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
 id INTEGER PRIMARY KEY, batch_id TEXT REFERENCES batches(id), task_id INTEGER,
 level TEXT NOT NULL, message TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS program_backups (
 id TEXT PRIMARY KEY, device_id INTEGER REFERENCES devices(id) ON DELETE SET NULL,
 device_code TEXT NOT NULL, ip TEXT NOT NULL, model TEXT NOT NULL,
 environment TEXT NOT NULL CHECK(environment IN ('mock','production_readonly')),
 kind TEXT NOT NULL, operator TEXT NOT NULL, status TEXT NOT NULL,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 path TEXT NOT NULL DEFAULT '', sha256 TEXT NOT NULL DEFAULT '', size INTEGER NOT NULL DEFAULT 0,
 metadata TEXT NOT NULL DEFAULT '{}', error TEXT NOT NULL DEFAULT '', log TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_backup_per_device ON program_backups(device_id)
 WHERE status IN ('queued','running');
CREATE TRIGGER IF NOT EXISTS devices_am521_insert BEFORE INSERT ON devices
 WHEN NEW.model != 'AM521' BEGIN SELECT RAISE(ABORT, '仅支持 AM521'); END;
CREATE TRIGGER IF NOT EXISTS devices_am521_update BEFORE UPDATE OF model ON devices
 WHEN NEW.model != 'AM521' BEGIN SELECT RAISE(ABORT, '仅支持 AM521'); END;
"""


class Store:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "manager.sqlite3"
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1, 2, 3, 4):
                raise ValueError("数据库版本不受支持，请使用匹配的软件版本")
            db.executescript(SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            columns = {row[1] for row in db.execute("PRAGMA table_info(devices)")}
            for name, default in (
                ("current_source", "mock"),
                ("current_observation", ""),
                ("current_fingerprint", ""),
                ("runtime_project", ""),
            ):
                if name not in columns:
                    db.execute(f"ALTER TABLE devices ADD COLUMN {name} TEXT NOT NULL DEFAULT '{default}'")
            if version < 4:
                for table, fields in {
                    "devices": ("last_query_at", "query_error", "name", "remarks"),
                    "versions": ("filename", "plc_model", "review", "warnings"),
                    "tasks": ("actual_version", "started_at", "finished_at", "failure_stage", "run_state"),
                }.items():
                    existing = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
                    for field in fields:
                        if field not in existing:
                            db.execute(f"ALTER TABLE {table} ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
                # 旧采集标识留在备份清单，不能当作在线变量值。
                db.execute(
                    "UPDATE devices SET current_version='', online=NULL WHERE current_source='plc' OR current_version='模拟-'||substr(current_fingerprint,1,12)"
                )
                db.execute("PRAGMA user_version=4")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        try:
            with db:
                yield db
        finally:
            db.close()

    def rows(self, sql, args=()):
        with self.connect() as db:
            return [dict(row) for row in db.execute(sql, args).fetchall()]

    def one(self, sql, args=()):
        rows = self.rows(sql, args)
        if not rows:
            raise ValueError("记录不存在或已删除")
        return rows[0]

    def setting(self, key, default=""):
        rows = self.rows("SELECT value FROM settings WHERE key=?", (key,))
        return rows[0]["value"] if rows else default

    def set_setting(self, key, value):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))


def event(db, batch_id, task_id, message, level="INFO"):
    db.execute(
        "INSERT INTO events(batch_id,task_id,level,message,created_at) VALUES (?,?,?,?,?)",
        (batch_id, task_id, level, message, now()),
    )

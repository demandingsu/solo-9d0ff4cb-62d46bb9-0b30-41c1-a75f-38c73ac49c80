"""SQLite 连接、建表与写锁。

每个请求一条连接（WAL 模式），写事务用进程内写锁串行化，
保证“补遮挡框 + 停用旧裁图”在同一事务里原子完成。
"""
import sqlite3
import threading

from .config import DB_PATH, ensure_dirs

write_lock = threading.RLock()

SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS images (
        id         TEXT PRIMARY KEY,
        filename   TEXT NOT NULL,
        width      INTEGER NOT NULL,
        height     INTEGER NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS occlusions (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        image_id   TEXT NOT NULL REFERENCES images(id) ON DELETE CASCADE,
        x          INTEGER NOT NULL,
        y          INTEGER NOT NULL,
        width      INTEGER NOT NULL,
        height     INTEGER NOT NULL,
        color      TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS crops (
        id                TEXT PRIMARY KEY,
        image_id          TEXT NOT NULL REFERENCES images(id) ON DELETE CASCADE,
        x                 INTEGER NOT NULL,
        y                 INTEGER NOT NULL,
        width             INTEGER NOT NULL,
        height            INTEGER NOT NULL,
        out_width         INTEGER NOT NULL,
        out_height        INTEGER NOT NULL,
        file_path         TEXT NOT NULL,
        active            INTEGER NOT NULL DEFAULT 1,
        deactivated_at    TEXT,
        deactivate_reason TEXT,
        created_at        TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_occlusions_image ON occlusions(image_id)",
    "CREATE INDEX IF NOT EXISTS idx_crops_image ON crops(image_id, active)",
]


def init_db() -> None:
    ensure_dirs()
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        for stmt in SCHEMA:
            conn.execute(stmt)
        conn.commit()
    finally:
        conn.close()


def get_conn() -> sqlite3.Connection:
    # check_same_thread=False：同步路由由 FastAPI 线程池调度，
    # 连接本身仍是“每请求一条、不跨请求共享”，写事务再由 write_lock 串行化
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def get_db():
    """FastAPI 依赖：请求级连接，异常回滚、正常关闭。"""
    conn = get_conn()
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

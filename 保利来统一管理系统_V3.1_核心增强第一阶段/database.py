import sqlite3
from datetime import datetime
from config import DB_FILE

def db():
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_FILE, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def init_db():
    with db() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS settings(
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS categories(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            emoji TEXT DEFAULT '📦',
            sort_order INTEGER NOT NULL DEFAULT 0,
            enabled INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS products(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category_id INTEGER,
            name TEXT NOT NULL UNIQUE,
            payment_type TEXT DEFAULT '',
            amount_range TEXT DEFAULT '',
            upstream_rate REAL NOT NULL DEFAULT 0,
            profit REAL,
            description TEXT DEFAULT '',
            sort_order INTEGER NOT NULL DEFAULT 0,
            enabled INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS bot_groups(
            chat_id INTEGER PRIMARY KEY,
            title TEXT DEFAULT '',
            bot_type TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            bookkeeping_enabled INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS ledger(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            chat_title TEXT DEFAULT '',
            entry_type TEXT NOT NULL,
            fiat_amount REAL,
            rate REAL,
            usdt_amount REAL NOT NULL,
            raw_text TEXT DEFAULT '',
            operator_id INTEGER,
            operator_username TEXT DEFAULT '',
            operator_name TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            is_deleted INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS audit_logs(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor TEXT DEFAULT '',
            action TEXT NOT NULL,
            target TEXT DEFAULT '',
            detail TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS push_logs(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            target TEXT NOT NULL,
            content_type TEXT NOT NULL,
            success_count INTEGER NOT NULL DEFAULT 0,
            failed_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS ledger_revisions(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ledger_id INTEGER NOT NULL,
            action TEXT NOT NULL,
            old_data TEXT DEFAULT '',
            new_data TEXT DEFAULT '',
            operator_id INTEGER,
            operator_name TEXT DEFAULT '',
            reason TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS group_settings(
            chat_id INTEGER PRIMARY KEY,
            allow_negative INTEGER NOT NULL DEFAULT 0,
            duplicate_seconds INTEGER NOT NULL DEFAULT 15,
            large_debit_threshold REAL NOT NULL DEFAULT 5000,
            updated_at TEXT NOT NULL
        );
        """)
        defaults = {
            "channel_title": "🔥 最新通道产品",
            "global_profit": "0.2",
            "show_updated_at": "1",
            "daily_report_enabled": "0",
            "daily_report_chat_id": "",
            "daily_report_time": "23:59",
        }
        for k, v in defaults.items():
            conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))
        conn.commit()

def get_setting(key, default=""):
    with db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default

def set_setting(key, value):
    with db() as conn:
        conn.execute("""
            INSERT INTO settings(key,value) VALUES(?,?)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value
        """, (key, str(value)))
        conn.commit()

def audit(actor, action, target="", detail=""):
    with db() as conn:
        conn.execute("""
            INSERT INTO audit_logs(actor,action,target,detail,created_at)
            VALUES(?,?,?,?,?)
        """, (actor, action, target, detail, now_text()))
        conn.commit()
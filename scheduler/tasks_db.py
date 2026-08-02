# ~/hermes/scheduler/tasks_db.py
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

DB_PATH = Path.home() / "HermesData" / "state" / "tasks.sqlite"

def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                description TEXT NOT NULL,
                due_utc INTEGER NOT NULL,
                created_utc INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'  -- pending | sent | cancelled
            )
        """)

def add_task(description: str, due_utc: int) -> int:
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute(
            "INSERT INTO tasks (description, due_utc, created_utc) VALUES (?, ?, ?)",
            (description, due_utc, int(datetime.now(timezone.utc).timestamp())),
        )
        return cur.lastrowid

def list_pending() -> list[dict]:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM tasks WHERE status='pending' ORDER BY due_utc ASC"
        ).fetchall()
        return [dict(r) for r in rows]

def cancel_task(task_id: int) -> bool:
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute("UPDATE tasks SET status='cancelled' WHERE id=? AND status='pending'", (task_id,))
        return cur.rowcount > 0

def due_tasks(now_utc: int) -> list[dict]:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM tasks WHERE status='pending' AND due_utc <= ?", (now_utc,)
        ).fetchall()
        return [dict(r) for r in rows]

def mark_sent(task_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("UPDATE tasks SET status='sent' WHERE id=?", (task_id,))

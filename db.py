import json
import os
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

DB_PATH = os.getenv("DB_PATH", "orders.db")
# Время заказов пишем по часовому поясу магазина, а не сервера (на хостинге обычно UTC)
TZ = ZoneInfo(os.getenv("TZ_NAME", "America/Los_Angeles"))

FINAL_STATUSES = ("done", "canceled")

STATUSES = {
    "new": "🆕 New (Новый)",
    "accepted": "👨‍🍳 Preparing (Готовится)",
    "delivering": "🚚 On the way (В пути)",
    "done": "✅ Delivered (Доставлен)",
    "canceled": "❌ Canceled (Отменён)",
}


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS orders (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL,
                username    TEXT,
                name        TEXT NOT NULL,
                phone       TEXT NOT NULL,
                address     TEXT NOT NULL,
                comment     TEXT,
                items       TEXT NOT NULL,
                subtotal    INTEGER NOT NULL,
                delivery    INTEGER NOT NULL,
                total       INTEGER NOT NULL,
                status      TEXT NOT NULL DEFAULT 'new',
                created_at  TEXT NOT NULL
            )
            """
        )


def create_order(user_id, username, name, phone, address, comment, items, subtotal, delivery, total) -> int:
    """items — список словарей {name, price, qty}, сохраняем как снимок на момент заказа."""
    with _connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO orders (user_id, username, name, phone, address, comment,
                                items, subtotal, delivery, total, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (user_id, username, name, phone, address, comment,
             json.dumps(items, ensure_ascii=False), subtotal, delivery, total,
             datetime.now(TZ).strftime("%Y-%m-%d %H:%M")),
        )
        return cur.lastrowid


def get_order(order_id: int) -> dict | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    return _to_dict(row) if row else None


def user_orders(user_id: int, limit: int = 5) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM orders WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, limit)
        ).fetchall()
    return [_to_dict(r) for r in rows]


def active_orders(limit: int = 20) -> list[dict]:
    """Незакрытые заказы — для админа."""
    placeholders = ", ".join("?" for _ in FINAL_STATUSES)
    with _connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM orders WHERE status NOT IN ({placeholders}) ORDER BY id DESC LIMIT ?",
            (*FINAL_STATUSES, limit),
        ).fetchall()
    return [_to_dict(r) for r in rows]


def set_status(order_id: int, status: str) -> None:
    with _connect() as conn:
        conn.execute("UPDATE orders SET status = ? WHERE id = ?", (status, order_id))


def _to_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["items"] = json.loads(d["items"])
    return d

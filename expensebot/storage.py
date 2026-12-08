"""Every read and write of user data is scoped by user_id."""
import json
import sqlite3
from datetime import date

from .parsing import Expense, get_known_category

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(user_id INTEGER PRIMARY KEY, budget INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS expenses(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, paise INTEGER NOT NULL,
  merchant TEXT NOT NULL, category TEXT NOT NULL, day TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS by_user_day ON expenses(user_id, day);
CREATE TABLE IF NOT EXISTS seen(update_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS merchants(
  user_id INTEGER, name TEXT, category TEXT NOT NULL, PRIMARY KEY(user_id, name));
CREATE TABLE IF NOT EXISTS pending(
  update_id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, text TEXT NOT NULL, day TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS usage(user_id INTEGER, day TEXT, calls INTEGER, PRIMARY KEY(user_id, day));
CREATE TABLE IF NOT EXISTS budget_alerts(
  user_id INTEGER, month TEXT, pct INTEGER, PRIMARY KEY(user_id, month, pct));
CREATE TABLE IF NOT EXISTS cat_budgets(
  user_id INTEGER, category TEXT, paise INTEGER, PRIMARY KEY(user_id, category));
CREATE TABLE IF NOT EXISTS cat_alerts(
  user_id INTEGER, month TEXT, category TEXT, pct INTEGER,
  PRIMARY KEY(user_id, month, category, pct));
CREATE TABLE IF NOT EXISTS recurring(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
  paise INTEGER NOT NULL, merchant TEXT NOT NULL, category TEXT NOT NULL,
  day_of_month INTEGER NOT NULL, label TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS prefs(
  user_id INTEGER PRIMARY KEY, daily_summary INTEGER NOT NULL DEFAULT 0,
  monthend_summary INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS pending_confirm(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
  action TEXT NOT NULL, data TEXT NOT NULL, expires TEXT NOT NULL);
"""
DEFAULT_BUDGET = 20_000 * 100


class Store:
    def __init__(self, path: str = "expenses_multi.db"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(SCHEMA)

    def _one(self, sql: str, *args):
        return self.db.execute(sql, args).fetchone()

    def _write(self, sql: str, *args) -> int:
        with self.db:
            return self.db.execute(sql, args).rowcount

    def join(self, user_id: int) -> None:
        self._write("INSERT OR IGNORE INTO users VALUES(?,?)", user_id, DEFAULT_BUDGET)
        self._write("INSERT OR IGNORE INTO prefs VALUES(?,0,0)", user_id)

    def is_member(self, user_id: int) -> bool:
        return self._one("SELECT 1 FROM users WHERE user_id=?", user_id) is not None

    def member_count(self) -> int:
        return self._one("SELECT COUNT(*) FROM users")[0]

    def all_user_ids(self) -> list[int]:
        return [r[0] for r in self.db.execute("SELECT user_id FROM users").fetchall()]

    def delete_user(self, user_id: int) -> None:
        with self.db:
            for table in ("users", "expenses", "merchants", "pending",
                          "budget_alerts", "cat_budgets", "cat_alerts",
                          "recurring", "prefs", "pending_confirm"):
                self.db.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))
            # usage kept so rejoining doesn't reset daily limit

    def budget(self, user_id: int) -> int:
        row = self._one("SELECT budget FROM users WHERE user_id=?", user_id)
        return row[0] if row else DEFAULT_BUDGET

    def set_budget(self, user_id: int, paise: int) -> None:
        self._write("UPDATE users SET budget=? WHERE user_id=?", paise, user_id)

    def take_call(self, user_id: int, day: date, limit: int) -> bool:
        row = self._one("SELECT calls FROM usage WHERE user_id=? AND day=?", user_id, day.isoformat())
        calls = row[0] if row else 0
        if calls >= limit:
            return False
        self._write("INSERT OR REPLACE INTO usage VALUES(?,?,?)", user_id, day.isoformat(), calls + 1)
        return True

    def seen(self, update_id: int) -> bool:
        return self._one("SELECT 1 FROM seen WHERE update_id=?", update_id) is not None

    def mark_seen(self, update_id: int) -> None:
        self._write("INSERT OR IGNORE INTO seen VALUES(?)", update_id)

    def learned(self, user_id: int, merchant: str) -> str | None:
        row = self._one("SELECT category FROM merchants WHERE user_id=? AND name=?",
                        user_id, merchant.lower())
        return row[0] if row else None

    def add(self, user_id: int, update_id: int, expenses: list[Expense]) -> list[tuple[int, Expense]]:
        saved = []
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO seen VALUES(?)", (update_id,))
            self.db.execute("DELETE FROM pending WHERE update_id=?", (update_id,))
            for e in expenses:
                # priority: user override > known dict > LLM/fallback guess
                e.category = (self.learned(user_id, e.merchant)
                               or (get_known_category(e.merchant) if e.category == "Other" else None)
                               or e.category)
                cur = self.db.execute(
                    "INSERT INTO expenses(user_id,paise,merchant,category,day) VALUES(?,?,?,?,?)",
                    (user_id, e.paise, e.merchant, e.category, e.day.isoformat()))
                saved.append((cur.lastrowid, e))
        return saved

    def delete(self, user_id: int, expense_id: int) -> bool:
        return self._write("DELETE FROM expenses WHERE id=? AND user_id=?", expense_id, user_id) > 0

    def expense_by_id(self, user_id: int, expense_id: int) -> tuple | None:
        return self._one(
            "SELECT id,paise,merchant,category,day FROM expenses WHERE id=? AND user_id=?",
            expense_id, user_id)

    def update_expense(self, user_id: int, expense_id: int, field: str, value) -> bool:
        allowed = {"paise", "merchant", "category", "day"}
        if field not in allowed:
            return False
        return self._write(f"UPDATE expenses SET {field}=? WHERE id=? AND user_id=?",
                           value, expense_id, user_id) > 0

    def recategorise(self, user_id: int, expense_id: int, category: str) -> bool:
        row = self._one("SELECT merchant FROM expenses WHERE id=? AND user_id=?", expense_id, user_id)
        if not row:
            return False
        self._write("UPDATE expenses SET category=? WHERE id=? AND user_id=?",
                    category, expense_id, user_id)
        if row[0] != "Unknown":
            self._write("INSERT OR REPLACE INTO merchants VALUES(?,?,?)",
                        user_id, row[0].lower(), category)
        return True

    def rows(self, user_id: int, start: date, end: date, category: str | None = None) -> list[tuple]:
        return self.db.execute(
            "SELECT day,merchant,category,paise FROM expenses WHERE user_id=? AND day BETWEEN ? AND ? "
            "AND (? IS NULL OR category=?) ORDER BY day,id",
            (user_id, start.isoformat(), end.isoformat(), category, category)).fetchall()

    def rows_with_id(self, user_id: int, start: date, end: date) -> list[tuple]:
        return self.db.execute(
            "SELECT id,day,merchant,category,paise FROM expenses "
            "WHERE user_id=? AND day BETWEEN ? AND ? ORDER BY day DESC,id DESC",
            (user_id, start.isoformat(), end.isoformat())).fetchall()

    def queue(self, user_id: int, update_id: int, text: str, day: date) -> None:
        self._write("INSERT OR IGNORE INTO pending VALUES(?,?,?,?)",
                    update_id, user_id, text, day.isoformat())

    def pending(self, user_id: int | None = None) -> list[tuple[int, int, str, date]]:
        rows = self.db.execute("SELECT update_id,user_id,text,day FROM pending "
                               "WHERE (? IS NULL OR user_id=?) ORDER BY update_id", (user_id, user_id))
        return [(i, u, t, date.fromisoformat(d)) for i, u, t, d in rows]

    def unqueue(self, update_id: int) -> None:
        self._write("DELETE FROM pending WHERE update_id=?", update_id)

    # --- Budget alerts ---

    def alert_sent(self, user_id: int, month: str, pct: int) -> bool:
        return self._one("SELECT 1 FROM budget_alerts WHERE user_id=? AND month=? AND pct=?",
                         user_id, month, pct) is not None

    def mark_alert_sent(self, user_id: int, month: str, pct: int) -> None:
        self._write("INSERT OR IGNORE INTO budget_alerts VALUES(?,?,?)", user_id, month, pct)

    def cat_alert_sent(self, user_id: int, month: str, category: str, pct: int) -> bool:
        return self._one(
            "SELECT 1 FROM cat_alerts WHERE user_id=? AND month=? AND category=? AND pct=?",
            user_id, month, category, pct) is not None

    def mark_cat_alert_sent(self, user_id: int, month: str, category: str, pct: int) -> None:
        self._write("INSERT OR IGNORE INTO cat_alerts VALUES(?,?,?,?)",
                    user_id, month, category, pct)

    # --- Per-category budgets ---

    def cat_budget(self, user_id: int, category: str) -> int | None:
        row = self._one("SELECT paise FROM cat_budgets WHERE user_id=? AND category=?",
                        user_id, category)
        return row[0] if row else None

    def set_cat_budget(self, user_id: int, category: str, paise: int) -> None:
        self._write("INSERT OR REPLACE INTO cat_budgets VALUES(?,?,?)", user_id, category, paise)

    def remove_cat_budget(self, user_id: int, category: str) -> bool:
        return self._write("DELETE FROM cat_budgets WHERE user_id=? AND category=?",
                           user_id, category) > 0

    def all_cat_budgets(self, user_id: int) -> list[tuple[str, int]]:
        return self.db.execute(
            "SELECT category, paise FROM cat_budgets WHERE user_id=? ORDER BY category",
            (user_id,)).fetchall()

    # --- Recurring expenses ---

    def add_recurring(self, user_id: int, paise: int, merchant: str,
                      category: str, day_of_month: int, label: str) -> int:
        with self.db:
            cur = self.db.execute(
                "INSERT INTO recurring(user_id,paise,merchant,category,day_of_month,label) "
                "VALUES(?,?,?,?,?,?)",
                (user_id, paise, merchant, category, day_of_month, label))
            return cur.lastrowid

    def list_recurring(self, user_id: int) -> list[tuple]:
        return self.db.execute(
            "SELECT id,paise,merchant,category,day_of_month,label FROM recurring "
            "WHERE user_id=? ORDER BY day_of_month,id", (user_id,)).fetchall()

    def get_recurring(self, user_id: int, rec_id: int) -> tuple | None:
        return self._one(
            "SELECT id,paise,merchant,category,day_of_month,label FROM recurring "
            "WHERE id=? AND user_id=?", rec_id, user_id)

    def remove_recurring(self, user_id: int, rec_id: int) -> bool:
        return self._write("DELETE FROM recurring WHERE id=? AND user_id=?",
                           rec_id, user_id) > 0

    def all_recurring(self) -> list[tuple]:
        return self.db.execute(
            "SELECT id,user_id,paise,merchant,category,day_of_month,label FROM recurring").fetchall()

    # --- User preferences ---

    def get_prefs(self, user_id: int) -> dict:
        row = self._one("SELECT daily_summary,monthend_summary FROM prefs WHERE user_id=?", user_id)
        if row:
            return {"daily_summary": bool(row[0]), "monthend_summary": bool(row[1])}
        return {"daily_summary": False, "monthend_summary": False}

    def set_pref(self, user_id: int, key: str, value: bool) -> None:
        self._write("INSERT OR IGNORE INTO prefs VALUES(?,0,0)", user_id)
        col = "daily_summary" if key == "daily_summary" else "monthend_summary"
        self._write(f"UPDATE prefs SET {col}=? WHERE user_id=?", int(value), user_id)

    def users_with_pref(self, key: str) -> list[int]:
        col = "daily_summary" if key == "daily_summary" else "monthend_summary"
        return [r[0] for r in self.db.execute(
            f"SELECT user_id FROM prefs WHERE {col}=1").fetchall()]

    # --- Pending confirmations (recurring, voice, photo) ---

    def add_pending_confirm(self, user_id: int, action: str, data: dict, expires: str) -> int:
        with self.db:
            cur = self.db.execute(
                "INSERT INTO pending_confirm(user_id,action,data,expires) VALUES(?,?,?,?)",
                (user_id, action, json.dumps(data), expires))
            return cur.lastrowid

    def get_pending_confirm(self, confirm_id: int, user_id: int) -> tuple | None:
        return self._one(
            "SELECT id,action,data FROM pending_confirm WHERE id=? AND user_id=?",
            confirm_id, user_id)

    def delete_pending_confirm(self, confirm_id: int) -> None:
        self._write("DELETE FROM pending_confirm WHERE id=?", confirm_id)

    def expire_pending_confirms(self, now: str) -> None:
        self._write("DELETE FROM pending_confirm WHERE expires<?", now)

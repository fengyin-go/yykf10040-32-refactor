"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            # 通用键值表：存放跨模块的不可变读数（对账账页、外端放行回执等），
            # 与模块记录表分开，避免通用工作台的筛选/分页被业务台账污染。
            db.execute(
                "CREATE TABLE IF NOT EXISTS key_values "
                "(scope TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, "
                "PRIMARY KEY (scope, key))"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, module):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = self.read(db, module)
            token = self.active.set((db, module, records))
            try:
                yield
                db.execute(
                    "UPDATE modules SET records=? WHERE name=?",
                    (json.dumps(records, ensure_ascii=False), module),
                )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def rows(self, module):
        active = self.active.get()
        if active:
            db, current, records = active
            return records if module == current else self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def kv_get(self, scope, key, default=None):
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT value FROM key_values WHERE scope=? AND key=?", (scope, key)
            ).fetchone()
        return json.loads(row[0]) if row else default

    def kv_all(self, scope):
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT key, value FROM key_values WHERE scope=? ORDER BY key", (scope,)
            ).fetchall()
        return [(key, json.loads(value)) for key, value in rows]

    def kv_put(self, scope, key, value):
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO key_values VALUES (?,?,?) "
                "ON CONFLICT(scope, key) DO UPDATE SET value=excluded.value",
                (scope, key, json.dumps(value, ensure_ascii=False)),
            )

    def kv_put_if_absent(self, scope, key, value):
        """原子写入：键已存在时不覆盖，返回 True 表示本次新写入、False 表示早已存在。"""
        with closing(self.connect()) as db, db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO key_values VALUES (?,?,?)",
                (scope, key, json.dumps(value, ensure_ascii=False)),
            )
            return cursor.rowcount == 1

    def kv_delete(self, scope, key):
        with closing(self.connect()) as db, db:
            db.execute(
                "DELETE FROM key_values WHERE scope=? AND key=?", (scope, key)
            )

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()

"""班级成绩快照。仅在查分完整后写入，读取需要管理员授权。"""
from contextlib import closing, contextmanager
import hmac
import json
import os
import secrets
import sqlite3

DATABASE = os.path.join(os.environ.get("STATE_DIRECTORY", "/var/lib/pigai-scores"), "class.sqlite3")


@contextmanager
def database():
    with closing(sqlite3.connect(DATABASE)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, secret BLOB NOT NULL)")
        db.execute("""CREATE TABLE IF NOT EXISTS students (
            member BLOB PRIMARY KEY, name TEXT NOT NULL, records TEXT NOT NULL,
            updated INTEGER NOT NULL)""")
        yield db


def update(username, name, records):
    # 以登录账号的带密钥摘要关联更新，不用姓名做主键，允许同名。
    with database() as db:
        db.execute("INSERT OR IGNORE INTO settings VALUES (1, ?)", (secrets.token_bytes(32),))
        secret = db.execute("SELECT secret FROM settings WHERE id=1").fetchone()[0]
        member = hmac.digest(secret, username.strip().casefold().encode(), "sha256")
        if not records:
            return False
        snapshot = [{"date": r["date"], "score": r["score"]} for r in records]
        db.execute("""INSERT INTO students VALUES (?, ?, ?, unixepoch())
                      ON CONFLICT(member) DO UPDATE SET name=excluded.name,
                      records=excluded.records, updated=excluded.updated""",
                   (member, name, json.dumps(snapshot, separators=(",", ":"), allow_nan=False)))
        return True


def roster():
    with database() as db:
        rows = db.execute("SELECT name, records, updated FROM students ORDER BY rowid")
        return [{"name": name, "records": json.loads(records), "updated": updated} for name, records, updated in rows]

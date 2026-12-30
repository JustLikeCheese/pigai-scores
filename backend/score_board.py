"""班级名单和成绩。仅接受完整的首次提交，管理员查看时不返回学号。"""
from contextlib import closing, contextmanager
import hmac
import json
import os
import re
import secrets
import sqlite3

DATABASE = os.path.join(os.environ.get("STATE_DIRECTORY", "/var/lib/pigai-scores"), "class.sqlite3")


class AlreadySubmitted(Exception):
    pass


@contextmanager
def database():
    with closing(sqlite3.connect(DATABASE)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, secret BLOB NOT NULL)")
        db.execute("""CREATE TABLE IF NOT EXISTS classmates (
            student_id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL,
            suffix TEXT GENERATED ALWAYS AS (substr(student_id, -2)) VIRTUAL UNIQUE)""")
        db.execute("""CREATE TABLE IF NOT EXISTS students (
            member BLOB PRIMARY KEY, name TEXT NOT NULL, records TEXT NOT NULL,
            updated INTEGER NOT NULL)""")
        yield db


def import_class(rows):
    """只在服务器初始化名单。同一名单可重复导入，拒绝覆盖已有不同班级。"""
    if not rows or any(not re.fullmatch(r"[0-9]{2,32}", number) or not name.strip()
                       or not name.isprintable() or len(name) > 64 for number, name in rows):
        raise ValueError("学号或姓名格式不正确")
    if len({number[-2:] for number, _ in rows}) != len(rows):
        raise ValueError("学号后两位有重复")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT student_id, name FROM classmates").fetchall()
        if old and dict(old) != dict(rows):
            raise ValueError("服务器已有不同名单，未作变更")
        names = [name for _, name in rows]
        if any(names.count(name) != 1 for name, in db.execute("SELECT name FROM students")):
            raise ValueError("已有成绩无法唯一匹配名单，未作变更")
        if not old:
            db.executemany("INSERT INTO classmates(student_id, name) VALUES (?, ?)", rows)
        db.execute("INSERT OR IGNORE INTO settings VALUES (1, ?)", (secrets.token_bytes(32),))


def identify(phone, suffix):
    with database() as db:
        setting = db.execute("SELECT secret FROM settings WHERE id=1").fetchone()
        if not setting:
            raise sqlite3.DatabaseError("班级名单未初始化")
        member = hmac.digest(setting[0], phone.encode(), "sha256")
        if db.execute("SELECT 1 FROM students WHERE member=?", (member,)).fetchone():
            raise AlreadySubmitted
        row = db.execute("SELECT name FROM classmates WHERE suffix=?", (suffix,)).fetchone()
        return member, row[0] if row else None


def submit(member, name, records):
    if not records:
        return
    snapshot = [{"date": r["date"], "score": r["score"]} for r in records]
    with database() as db:
        inserted = db.execute("""INSERT INTO students(member, name, records, updated)
                                 VALUES (?, ?, ?, unixepoch()) ON CONFLICT(member) DO NOTHING""",
                              (member, name, json.dumps(snapshot, separators=(",", ":"), allow_nan=False)))
        if not inserted.rowcount:
            raise AlreadySubmitted


def roster():
    with database() as db:
        rows = db.execute("SELECT name, records, updated FROM students ORDER BY rowid")
        return [{"name": name, "records": json.loads(records), "updated": updated} for name, records, updated in rows]


if __name__ == "__main__":
    import csv
    import sys

    try:
        entries = list(csv.reader(sys.stdin, strict=True))
        import_class(entries)
    except (ValueError, csv.Error, sqlite3.Error):
        sys.exit("名单导入失败，请检查两列数据、尾号唯一性和已有班级。")
    print(f"已核对班级名单，共 {len(entries)} 人。")

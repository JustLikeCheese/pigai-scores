"""班级名单和成绩。仅管理员可以读取全班学号和成绩。"""
from contextlib import closing, contextmanager
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import sqlite3
import tempfile
import time

DATABASE = os.path.join(os.environ.get("STATE_DIRECTORY", "/var/lib/pigai-scores"), "class.sqlite3")


class AlreadySubmitted(Exception):
    pass


class StudentAlreadySubmitted(Exception):
    pass


def _restrict(db, access):
    # 业务连接只开放固定操作。名单初始化只从服务器命令行执行。
    if access == "import":
        return
    if access == "read":
        db.execute("PRAGMA query_only = ON")

    def authorize(action, table, detail, schema, source):
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_TRANSACTION):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and detail in ("unixepoch", "substr"):
            return sqlite3.SQLITE_OK
        if access == "submit" and action == sqlite3.SQLITE_INSERT and table == "students":
            return sqlite3.SQLITE_OK
        if access in ("submit", "status") and table == "login_failures" and action in (
                sqlite3.SQLITE_INSERT, sqlite3.SQLITE_DELETE):
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    db.set_authorizer(authorize)


def _link_legacy(db):
    # 旧成绩仅有姓名。只回填在名单中能唯一匹配的记录。
    db.execute("""UPDATE students AS s SET suffix = (
                    SELECT min(suffix) FROM classmates WHERE name = s.name HAVING count(*) = 1
                  ) WHERE suffix IS NULL""")


@contextmanager
def database(access="read"):
    with closing(sqlite3.connect(DATABASE)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA trusted_schema = OFF")
        db.execute("PRAGMA recursive_triggers = ON")
        db.execute("PRAGMA synchronous = EXTRA")
        db.execute("CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, secret BLOB NOT NULL)")
        db.execute("""CREATE TABLE IF NOT EXISTS classmates (
            student_id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL,
            suffix TEXT GENERATED ALWAYS AS (substr(student_id, -2)) VIRTUAL UNIQUE)""")
        db.execute("""CREATE TABLE IF NOT EXISTS login_failures (
            suffix TEXT PRIMARY KEY NOT NULL REFERENCES classmates(suffix))""")
        db.execute("""CREATE TABLE IF NOT EXISTS students (
            member BLOB PRIMARY KEY, name TEXT NOT NULL, records TEXT NOT NULL,
            updated INTEGER NOT NULL, suffix TEXT REFERENCES classmates(suffix))""")
        columns = "SELECT 1 FROM pragma_table_info('students') WHERE name = 'suffix'"
        if not db.execute(columns).fetchone():
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(columns).fetchone():
                db.execute("ALTER TABLE students ADD COLUMN suffix TEXT REFERENCES classmates(suffix)")
                _link_legacy(db)
            db.commit()
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS student_submission ON students(suffix)")
        db.execute("""CREATE TRIGGER IF NOT EXISTS keep_scores BEFORE DELETE ON students
                      BEGIN SELECT RAISE(ABORT, 'immutable scores'); END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS freeze_scores
                      BEFORE UPDATE OF member, name, records, updated ON students
                      BEGIN SELECT RAISE(ABORT, 'immutable scores'); END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS freeze_identity BEFORE UPDATE OF suffix ON students
                      WHEN OLD.suffix IS NOT NULL BEGIN SELECT RAISE(ABORT, 'immutable identity'); END""")
        _restrict(db, access)
        yield db


def import_class(rows):
    """只在服务器初始化名单。同一名单可重复导入，拒绝覆盖已有不同班级。"""
    if not rows or any(not re.fullmatch(r"[0-9]{2,32}", number) or not name.strip()
                       or not name.isprintable() or len(name) > 64 for number, name in rows):
        raise ValueError("学号或姓名格式不正确")
    if len({number[-2:] for number, _ in rows}) != len(rows):
        raise ValueError("学号后两位有重复")
    with database("import") as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT student_id, name FROM classmates").fetchall()
        if old and dict(old) != dict(rows):
            raise ValueError("服务器已有不同名单，未作变更")
        names = [name for _, name in rows]
        if any(names.count(name) != 1 for name, in db.execute("SELECT name FROM students WHERE suffix IS NULL")):
            raise ValueError("已有成绩无法唯一匹配名单，未作变更")
        if not old:
            db.executemany("INSERT INTO classmates(student_id, name) VALUES (?, ?)", rows)
        _link_legacy(db)
        db.execute("INSERT OR IGNORE INTO settings VALUES (1, ?)", (secrets.token_bytes(32),))


def identify(phone, suffix):
    with database() as db:
        setting = db.execute("SELECT secret FROM settings WHERE id=1").fetchone()
        if not setting:
            raise sqlite3.DatabaseError("班级名单未初始化")
        member = hmac.digest(setting[0], phone.encode(), "sha256")
        if db.execute("SELECT 1 FROM students WHERE member=?", (member,)).fetchone():
            raise AlreadySubmitted
        if db.execute("SELECT 1 FROM students WHERE suffix=?", (suffix,)).fetchone():
            raise StudentAlreadySubmitted
        row = db.execute("SELECT name FROM classmates WHERE suffix=?", (suffix,)).fetchone()
        return member, row[0] if row else None


def mark_login(suffix, *, failed):
    # 未通过登录验证，只标记填写的学号。已提交的成绩永远优先。
    with database("status") as db:
        if failed:
            db.execute("""INSERT OR IGNORE INTO login_failures(suffix)
                          SELECT ? WHERE NOT EXISTS (SELECT 1 FROM students WHERE suffix=?)""",
                       (suffix, suffix))
        else:
            db.execute("DELETE FROM login_failures WHERE suffix=?", (suffix,))


def snapshot_database(db):
    folder = Path(DATABASE).parent / "snapshots"
    folder.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as staging:
        path = Path(staging) / "class.sqlite3"
        with closing(sqlite3.connect(path)) as backup:
            db.backup(backup)
            if backup.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise sqlite3.DatabaseError("成绩备份校验失败")
        if os.name == "posix":
            path.chmod(0o400)
        path.rename(folder / f"class-{time.time_ns()}-{secrets.token_hex(6)}.sqlite3")
        if os.name == "posix":
            fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)


def submit(member, name, suffix, records):
    if not records:
        return
    snapshot = [{"date": r["date"], "score": r["score"]} for r in records]
    with database("submit") as db:
        inserted = db.execute("""INSERT INTO students(member, name, suffix, records, updated)
                                 VALUES (?, ?, ?, ?, unixepoch()) ON CONFLICT DO NOTHING""",
                              (member, name, suffix, json.dumps(snapshot, separators=(",", ":"), allow_nan=False)))
        if not inserted.rowcount:
            if db.execute("SELECT 1 FROM students WHERE member=?", (member,)).fetchone():
                raise AlreadySubmitted
            raise StudentAlreadySubmitted
        db.execute("DELETE FROM login_failures WHERE suffix=?", (suffix,))
        db.commit()
        try:
            snapshot_database(db)
        except (OSError, sqlite3.Error):
            logging.error("成绩已入库，备份失败，请检查服务器存储和权限。")


def roster():
    with database() as db:
        # 以名单为准，每位同学一行。未交、查询失败均无成绩，不补零。
        rows = db.execute("""
            SELECT c.student_id, c.name, s.records, s.updated, f.suffix IS NOT NULL AND s.member IS NULL
            FROM classmates AS c
            LEFT JOIN login_failures AS f ON f.suffix = c.suffix
            LEFT JOIN students AS s ON s.suffix = c.suffix
            ORDER BY c.student_id
        """)
        return [{"student_id": number, "name": name, "records": json.loads(records) if records else [],
                 "updated": updated, "login_failed": bool(failed)}
                for number, name, records, updated, failed in rows]


if __name__ == "__main__":
    import csv
    import sys

    try:
        entries = list(csv.reader(sys.stdin, strict=True))
        import_class(entries)
    except (ValueError, csv.Error, sqlite3.Error):
        sys.exit("名单导入失败，请检查两列数据、尾号唯一性和已有班级。")
    print(f"已核对班级名单，共 {len(entries)} 人。")

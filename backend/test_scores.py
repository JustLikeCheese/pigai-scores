"""离线验证比赛查分，使用简化的批改网页面，不读取真实账号。"""
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import score_service as api
import score_board
import scores


def row(*cells):
    return '<ul class="reItemS">' + "".join(f"<li>{x}</li>" for x in cells) + "</ul>"


def essays(*rows):
    return '<div id="essayList">成绩 提交次数' + "".join(rows) + "</div>"


def contest(*rows):
    return scores.TEACHER + " 截止日期 状态" + "".join(rows)


def submission(rid, day, score, count=1):
    return row(rid, "PRIVATE-TITLE", "作文", day, day, score,
               f'<a href="/index.php?c=write&a=history&eid={rid}">{count}</a>', "查看")


def question(rid, day):
    return row(rid, "题目", "2026-01-01", day, "已提交", "写作")


def more(path):
    return f'<a href="{path}&amp;pageno=2">下一页</a>'


AUTH = {"username": "13000000000", "password": " p ", "suffix": "03"}


def query(body=None, **overrides):
    data = json.dumps(body if body is not None else AUTH).encode()
    env = {"PATH_INFO": "/api/scores", "REQUEST_METHOD": "POST", "HTTP_ORIGIN": api.ORIGIN,
           "CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(data)), "wsgi.input": io.BytesIO(data)}
    status = []
    stream = api.application({**env, **overrides}, lambda s, h: status.append((s, dict(h))))
    return status[0], [json.loads(line) for line in stream]


class HistoryTest(unittest.TestCase):
    def setUp(self):
        api._recent.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(score_board, "DATABASE", os.path.join(tmp.name, "test.db")))
        score_board.import_class([("1003", "同学甲"), ("1004", "同学乙")])

    @patch("scores.time.sleep")
    def test_full_history_and_privacy(self, _sleep):
        day = "2026-12-24"
        old = "2025-06-08"
        pages = {
            scores.COMPLETED: essays(submission(101, day, "<b>86.5</b>", 4),
                                     submission(990, day, "100")) + more(scores.COMPLETED),
            scores.COMPLETED + "&pageno=2": essays(submission(101, day, "80"), submission(50, old, "0")),
            scores.CONTEST: contest(question(101, day), question(102, day)) + more(scores.CONTEST),
            scores.CONTEST + "&pageno=2": contest(question(50, old)),
            "/index.php?c=write&a=history&eid=101": "".join(
                f'<td class="v_cj">{score}</td>' for score in [85, 96.5, 90, 86.5]),
        }
        with patch("score_service.login", return_value=nullcontext(pages.pop)) as login:
            (status, headers), output = query()
        login.assert_called_once_with(AUTH["username"], " p ")
        self.assertEqual(status, "200 OK")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertFalse(pages)
        self.assertEqual([e["type"] for e in output], ["login", "progress", "progress", "records", "records", "done"])
        self.assertEqual([r for e in output for r in e.get("records", [])],
                         [{"date": day, "score": 96.5}, {"date": old, "score": 0}])
        self.assertNotIn("PRIVATE", str(output))
        self.assertNotIn(AUTH["username"], str(output))
        self.assertNotIn("同学甲", str(output))
        self.assertNotIn("1003", str(output))
        self.assertNotIn("student_id", str(output))

    def test_visible_versions_and_truncation(self):
        html = ('<table><tr><td class="v_no">3</td><td class="v_cj">72</td></tr>'
                '<tr><td class="v_no">1</td><td class="v_cj">98.5</td></tr></table></html>')
        essay = ("2026-12-01", "72", 3, "history")
        self.assertEqual(scores.best_score(lambda _: html, essay), 98.5)
        for bad in (html[:html.index("</table>")], html.replace('class="v_cj"', '', 1),
                    html.replace("</table>", "</table>下一页"), "<table></table></html>"):
            with self.assertRaises(scores.QueryError):
                scores.best_score(lambda _: bad, essay)

    @patch("scores.time.sleep")
    def test_read_retry_without_repeating_login(self, _sleep):
        with patch("scores.requests.Session") as factory:
            session = factory.return_value.__enter__.return_value
            session.request.side_effect = scores.requests.Timeout()
            with self.assertRaises(scores.requests.Timeout):
                with scores.login("test", "demo"):
                    self.fail()
            self.assertEqual(session.request.call_count, 1)
            session.request.reset_mock()
            session.cookies = [scores.requests.cookies.create_cookie("_JUKU_USER", "test")]
            ok = scores.requests.Response()
            ok.status_code, ok._content, ok._content_consumed = 200, b"ok", True
            session.request.side_effect = [ok, scores.requests.Timeout(), ok]
            with scores.login("test", "demo") as read:
                self.assertEqual(read(scores.COMPLETED), "ok")
            self.assertEqual([c.args[0] for c in session.request.call_args_list], ["POST", "GET", "GET"])

    def test_empty_and_ungraded(self):
        self.assertEqual(list(scores.history_events(lambda _: essays())), [])
        day = "2026-10-22"
        pages = {scores.COMPLETED: essays(submission(1, day, "待批改"), submission(2, day, "98")),
                 scores.CONTEST: contest(question(1, day), question(2, day))}
        events = list(scores.history_events(pages.get))
        self.assertEqual(events[-1]["records"], [{"date": day, "score": 98}])
        self.assertIsNone(scores.best_score(None, (day, "待批改", 1, None)))
        with self.assertRaises(scores.QueryError):
            scores.parse_score("显示异常")

    @patch("scores.time.sleep")
    def test_bad_pages_do_not_complete(self, _sleep):
        first = essays(submission(1, "2026-12-01", "87")) + more(scores.COMPLETED)
        for bad in ("请登录", first, essays(), essays(row(3)), essays('<ul class="reItemS">')):
            pages = {scores.COMPLETED: first, scores.COMPLETED + "&pageno=2": bad}
            with self.assertRaises(scores.QueryError):
                list(scores.history_events(pages.get))

    def test_upstream_errors_are_not_exposed(self):
        for err, code in [(scores.QueryError("login"), "login"), (OSError("PRIVATE"), "network"),
                          (RuntimeError("PRIVATE"), "internal")]:
            with patch("score_service.login", side_effect=err):
                self.assertEqual(query()[1], [{"type": "error", "code": code}])
        with self.assertRaises(scores.QueryError):
            scores.redirect_path("http://www.pigai.org/")

    @patch("score_service.login")
    def test_input_limits_and_origin(self, login):
        for kw in ({"REQUEST_METHOD": "GET"}, {"HTTP_ORIGIN": "https://example.org"}, {"CONTENT_TYPE": "text/plain"},
                   {"CONTENT_LENGTH": "5000"}, {"body": []}, {"body": {"username": "x", "password": " "}},
                   {"body": {"username": "x", "password": "pw"}}, {"body": {"username": "x", "password": "pw", "name": " "}},
                   {"QUERY_STRING": "x=1"}):
            self.assertTrue(query(**kw)[0][0].startswith("4"))
        login.assert_not_called()

    @patch("score_service.login")
    def test_suffix_and_phone(self, login):
        for suffix in (3, "3", "003", " 3", "０３", "ab", None):
            self.assertEqual(query(dict(AUTH, suffix=suffix))[1][0]["code"], "suffix")
        for phone in ("user", "bad123", "12345678", "130000000000"):
            self.assertEqual(query(dict(AUTH, username=phone))[1][0]["code"], "format")
        self.assertEqual(query(dict(AUTH, suffix="99"))[1][0]["code"], "suffix")
        login.assert_not_called()
        for prefix in ("", "+86", "86", "0086"):
            self.assertEqual(api.normalize_phone(prefix + AUTH["username"]), AUTH["username"])

    def test_no_replacement_or_double_submit(self):
        with self.assertRaises(ValueError):
            score_board.import_class([("2003", "同学丙"), ("1003", "同学甲")])
        with self.assertRaises(ValueError):
            score_board.import_class([("1003", "其他")])
        with patch("score_service.login", return_value=nullcontext(None)) as login, \
                patch("score_service.history_events", return_value=[]):
            first = api.stream(AUTH["username"], AUTH["password"], "03")
            self.assertEqual(json.loads(next(first))["type"], "login")
            self.assertEqual(query()[1][0]["code"], "busy")
            first.close()
            self.assertEqual(query()[1][-1]["type"], "done")
            self.assertFalse(any(s["records"] for s in score_board.roster()))
            member, name = score_board.identify(AUTH["username"], "03")
            data = [{"date": "2026-11-13", "score": 87}]
            score_board.submit(member, name, "03", data)
            with self.assertRaises(score_board.AlreadySubmitted):
                score_board.submit(member, "同学乙", "04", data)
            self.assertEqual(query()[1], [{"type": "error", "code": "duplicate"}])
            self.assertEqual(login.call_count, 2)
            self.assertEqual(score_board.roster()[0]["name"], "同学甲")

    def test_throttle(self):
        with patch("score_service.time.monotonic", side_effect=[1, 2, 3, 4, 62]):
            self.assertEqual([api.allow_login("u") for _ in range(5)], [True, True, True, False, True])

    def test_remember_admin_and_revoke_after_link_rotation(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, CREDENTIALS_DIRECTORY=folder):
            key = api.secrets.token_urlsafe(12)
            path = os.path.join(folder, "admin_token")
            with open(path, "w") as f:
                f.write(key)
            get = {"REQUEST_METHOD": "GET", "PATH_INFO": "/api/class"}
            self.assertEqual(query(**get, HTTP_COOKIE="__Host-pigai-view=class")[0][0], "403 Forbidden")
            with patch("score_service.time.time", return_value=123456):
                (_, headers), _ = query(**get, HTTP_AUTHORIZATION="Bearer " + key)
                grant = headers["Set-Cookie"]
                for flag in ("Secure", "HttpOnly", "SameSite=Strict", "Path=/", "Max-Age="):
                    self.assertIn(flag, grant)
                self.assertNotIn(key, grant)
                get["HTTP_COOKIE"] = grant.split(";")[0]
                self.assertEqual(query(**get)[0][0], "200 OK")
            with patch("score_service.time.time", return_value=123456 + 86400):
                self.assertIn("Set-Cookie", query(**get)[0][1])
            with patch("score_service.time.time", return_value=123456 + api.SESSION_LIFETIME):
                self.assertEqual(query(**get)[0][0], "403 Forbidden")
            with open(path, "w") as f:
                f.write(api.secrets.token_urlsafe(12))
            with patch("score_service.time.time", return_value=123457):
                self.assertEqual(query(**get)[0][0], "403 Forbidden")

    def test_admin_only_and_first_submission(self):
        auth = AUTH
        events = [{"type": "records", "records": [{"date": "2026-12-01", "score": 82, "attempts": 3}]}]
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, CREDENTIALS_DIRECTORY=folder), \
                patch("score_service.login", side_effect=lambda *args: nullcontext(None)), \
                patch("score_service.history_events", return_value=events):
            get = {"REQUEST_METHOD": "GET", "PATH_INFO": "/api/class", "HTTP_ORIGIN": ""}
            self.assertEqual(query(**get)[0][0], "403 Forbidden")
            key = api.secrets.token_urlsafe(12)
            with open(os.path.join(folder, "admin_token"), "w") as f:
                f.write(key)
            self.assertEqual(query(auth)[1][-1]["type"], "done")
            self.assertEqual(query(dict(auth, suffix="04", username="+86 130-0000-0000"))[1],
                             [{"type": "error", "code": "duplicate"}])
            self.assertEqual(query(**get)[0][0], "403 Forbidden")
            self.assertEqual(query(**get, HTTP_AUTHORIZATION="Bearer wrong")[0][0], "403 Forbidden")
            get["HTTP_AUTHORIZATION"] = "Bearer " + key
            (_, headers), result = query(**get)
            students = result[0]["students"]
            self.assertEqual(len(students), 2)
            self.assertEqual(set(students[0]), {"student_id", "name", "updated", "records", "login_failed"})
            self.assertEqual(students[0]["student_id"], "1003")
            self.assertEqual(students[0]["name"], "同学甲")
            self.assertEqual(students[0]["records"], [{"date": "2026-12-01", "score": 82}])
            self.assertEqual(students[1]["records"], [])
            self.assertIsNone(students[1]["updated"])
            self.assertEqual(query(**get, HTTP_IF_NONE_MATCH=headers["ETag"])[0][0], "304 Not Modified")
            with patch("score_service.history_events", side_effect=scores.QueryError("layout")):
                self.assertEqual(query(dict(auth, username="13000000001"))[1][-1]["code"], "occupied")
                self.assertEqual(query(dict(auth, username="13000000001", suffix="04"))[1][-1]["code"], "layout")
            self.assertEqual(score_board.roster(), students)

    def test_append_only_and_restorable_snapshot(self):
        record = [{"date": "2026-12-01", "score": 87}]
        member, name = score_board.identify(AUTH["username"], "03")
        score_board.submit(member, name, "03", record)
        with self.assertRaises(score_board.StudentAlreadySubmitted):
            score_board.submit(b"other", name, "03", record)
        for mode in ("read", "status", "submit"):
            with score_board.database(mode) as db:
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute("UPDATE students SET updated=updated WHERE member=?", (member,))
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute("DELETE FROM students WHERE member=?", (member,))
        snapshots = list(Path(score_board.DATABASE).parent.glob("snapshots/*.sqlite3"))
        self.assertEqual(len(snapshots), 1)
        with closing(sqlite3.connect(snapshots[0].as_uri() + "?mode=ro", uri=True)) as restored:
            self.assertEqual(restored.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
            self.assertEqual(json.loads(restored.execute("SELECT records FROM students").fetchone()[0]), record)
            self.assertEqual(restored.execute("SELECT count(*) FROM classmates").fetchone()[0], 2)
        self.assertEqual(score_board.roster()[0]["records"], record)

    @patch("score_service.login")
    def test_only_expected_fields_and_methods(self, login):
        for field in ("records", "score", "name", "student_id", "updated", "login_failed"):
            self.assertEqual(query({**AUTH, field: "extra"})[0][0], "400 Bad Request")
        for endpoint in ("/api/scores", "/api/class"):
            for method in ("PUT", "PATCH", "DELETE"):
                self.assertTrue(query(PATH_INFO=endpoint, REQUEST_METHOD=method)[0][0].startswith("4"))
        login.assert_not_called()

    def test_write_failure_never_confirms_submission(self):
        events = [{"type": "records", "records": [{"date": "2026-12-01", "score": 80}]}]
        with patch("score_service.login", return_value=nullcontext(None)), \
                patch("score_service.history_events", return_value=events), \
                patch("score_board.submit", side_effect=sqlite3.DatabaseError):
            output = query()[1]
        self.assertNotIn("done", [item["type"] for item in output])
        self.assertEqual(output[-1]["code"], "board")
        self.assertTrue(all(not row["records"] for row in score_board.roster()))

    def test_forgotten_password_leaves_blank_and_allows_retry(self):
        initial = score_board.roster()
        with patch("score_service.login", side_effect=scores.QueryError("login")):
            self.assertEqual(query()[1], [{"type": "error", "code": "login"}])
        self.assertEqual(score_board.roster(), [dict(initial[0], login_failed=True), initial[1]])
        with score_board.database() as db:
            self.assertEqual(db.execute("SELECT * FROM login_failures").fetchall(), [("03",)])
        record = {"date": "2026-12-01", "score": 0}
        with patch("score_service.login", return_value=nullcontext(None)), \
                patch("score_service.history_events", return_value=[{"type": "records", "records": [record]}]):
            self.assertEqual(query()[1][-1]["type"], "done")
        self.assertEqual(score_board.roster()[0]["records"], [record])
        self.assertFalse(score_board.roster()[0]["login_failed"])
        with patch("score_service.login", side_effect=scores.QueryError("login")):
            query(dict(AUTH, username="13000000001"))
        self.assertFalse(score_board.roster()[0]["login_failed"])
        self.assertEqual(score_board.roster()[0]["records"], [record])

    def test_only_login_failure_marks_yellow(self):
        with patch("score_service.login", side_effect=scores.QueryError("network")):
            query()
        self.assertFalse(any(s["login_failed"] for s in score_board.roster()))
        score_board.mark_login("03", failed=True)
        with patch("score_service.login", return_value=nullcontext(None)), \
                patch("score_service.history_events", return_value=[]):
            self.assertEqual(query()[1][-1]["type"], "done")
        self.assertFalse(any(s["login_failed"] for s in score_board.roster()))

    def test_class_order_leading_zeros_and_same_name(self):
        with patch.object(score_board, "DATABASE", score_board.DATABASE + ".other"):
            score_board.import_class([("000000000005", "同学甲"), ("000000000002", "同学甲")])
            record = [{"date": "2026-12-01", "score": 0}]
            score_board.submit(b"test", "同学甲", "05", record)
            rows = score_board.roster()
            self.assertEqual([r["student_id"] for r in rows], ["000000000002", "000000000005"])
            self.assertEqual([r["records"] for r in rows], [[], record])

    def test_existing_scores_migrate_once(self):
        record = [{"date": "2026-12-01", "score": 88}]
        with closing(sqlite3.connect(score_board.DATABASE)) as db, db:
            db.execute("DROP TABLE students")
            db.execute("CREATE TABLE students (member BLOB PRIMARY KEY, name TEXT, records TEXT, updated INTEGER)")
            db.execute("INSERT INTO students VALUES (?, ?, ?, ?)", (b"existing", "同学乙", json.dumps(record), 123))
        for _ in range(2):
            rows = score_board.roster()
            self.assertEqual(rows[0]["records"], [])
            self.assertEqual(rows[1], {"student_id": "1004", "name": "同学乙", "records": record,
                                       "updated": 123, "login_failed": False})


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""离线验证比赛查分，使用简化的批改网页面，不读取真实账号。"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import nullcontext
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


def query(body=None, **overrides):
    data = json.dumps(body if body is not None else {"username": "user", "password": " p ", "name": "同学"}).encode()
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
        login.assert_called_once_with("user", " p ")
        self.assertEqual(status, "200 OK")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertFalse(pages)
        self.assertEqual([e["type"] for e in output], ["login", "progress", "progress", "records", "records", "done"])
        self.assertEqual([r for e in output for r in e.get("records", [])],
                         [{"date": day, "score": 96.5}, {"date": old, "score": 0}])
        self.assertNotIn("PRIVATE", str(output))
        self.assertNotIn("user", str(output))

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

    def test_throttle(self):
        with patch("score_service.time.monotonic", side_effect=[1, 2, 3, 4, 62]):
            self.assertEqual([api.allow_login("u") for _ in range(5)], [True, True, True, False, True])

    def test_admin_only_and_successful_updates(self):
        auth = {"username": "account-87", "password": "test-pw", "name": "同学甲"}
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
            self.assertEqual(query(dict(auth, name="同学乙"))[1][-1]["type"], "done")
            self.assertEqual(query(**get)[0][0], "403 Forbidden")
            self.assertEqual(query(**get, HTTP_AUTHORIZATION="Bearer wrong")[0][0], "403 Forbidden")
            get["HTTP_AUTHORIZATION"] = "Bearer " + key
            (_, headers), result = query(**get)
            students = result[0]["students"]
            self.assertEqual(len(students), 1)
            self.assertEqual(set(students[0]), {"name", "updated", "records"})
            self.assertEqual(students[0]["name"], "同学乙")
            self.assertEqual(students[0]["records"], [{"date": "2026-12-01", "score": 82}])
            self.assertEqual(query(**get, HTTP_IF_NONE_MATCH=headers["ETag"])[0][0], "304 Not Modified")
            with patch("score_service.history_events", side_effect=scores.QueryError("layout")):
                self.assertEqual(query(auth)[1][-1]["type"], "error")
            self.assertEqual(score_board.roster(), students)


if __name__ == "__main__":
    unittest.main(verbosity=2)

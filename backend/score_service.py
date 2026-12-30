"""pigai.cheese.ink 的独立 WSGI 服务。只做当次查询，与 AutoSign 账号库和定时任务无关。"""
import hashlib
import json
import re
import os
from pathlib import Path
import secrets
import sqlite3
import threading
import time
from http.client import HTTPException

import score_board
from scores import QueryError, history_events, login

ORIGIN = os.environ.get("PIGAI_ORIGIN", "https://pigai.cheese.ink")


def is_admin(environ):
    credentials = os.environ.get("CREDENTIALS_DIRECTORY")
    if not credentials:
        return False
    try:
        token = (Path(credentials) / "admin_token").read_bytes().strip()
    except OSError:
        return False
    supplied = environ.get("HTTP_AUTHORIZATION", "").encode()
    return bool(re.fullmatch(rb"[a-zA-Z0-9_-]{16}", token)) and secrets.compare_digest(supplied, b"Bearer " + token)


HEADERS = [("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff")]
# 在同一个进程内限制重复登录。内存仅短暂保留加盐摘要和时间。
_salt = secrets.token_bytes(32)
_lock = threading.Lock()
_recent = {}


def allow_login(username):
    key = hashlib.blake2s(username.casefold().encode(), key=_salt).digest()
    now = time.monotonic()
    with _lock:
        for old in [k for k, times in _recent.items() if times[-1] <= now - 60]:
            del _recent[old]
        times = [t for t in _recent.get(key, []) if t > now - 60]
        if len(times) >= 3:
            return False
        _recent[key] = times + [now]
        return True


def encode(event):
    return (json.dumps(event, separators=(",", ":"), allow_nan=False) + "\n").encode()


def stream(username, password, name):
    try:
        with login(username, password) as read:
            del password
            yield encode({"type": "login"})
            records = {}
            for event in history_events(read):
                for record in event.get("records", []):
                    records[record["date"]] = record
                yield encode(event)
        score_board.update(username, name, list(records.values()))
        yield encode({"type": "done"})
    except sqlite3.Error:
        yield encode({"type": "error", "code": "board"})
    except QueryError as exc:
        yield encode({"type": "error", "code": str(exc)})
    except (OSError, HTTPException):
        yield encode({"type": "error", "code": "network"})
    except Exception:
        # 不能把含有上游页面或请求数据的异常写入日志。
        yield encode({"type": "error", "code": "internal"})


def application(environ, start_response):
    def reject(status, code):
        start_response(status, HEADERS + [("Content-Type", "application/json")])
        return [encode({"type": "error", "code": code})]

    if environ.get("PATH_INFO") == "/api/class" and environ.get("REQUEST_METHOD") == "GET":
        if not is_admin(environ):
            return reject("403 Forbidden", "denied")
        try:
            payload = encode({"students": score_board.roster()})
        except sqlite3.Error:
            return reject("503 Service Unavailable", "board")
        tag = '"' + hashlib.sha256(payload).hexdigest() + '"'
        headers = HEADERS + [("ETag", tag), ("Content-Type", "application/json; charset=utf-8")]
        if environ.get("HTTP_IF_NONE_MATCH") == tag:
            start_response("304 Not Modified", headers)
            return []
        start_response("200 OK", headers)
        return [payload]
    if environ.get("PATH_INFO") != "/api/scores" or environ.get("QUERY_STRING"):
        return reject("404 Not Found", "path")
    if environ.get("REQUEST_METHOD") != "POST":
        return reject("405 Method Not Allowed", "method")
    if environ.get("HTTP_ORIGIN") != ORIGIN:
        return reject("403 Forbidden", "origin")
    if environ.get("CONTENT_TYPE", "").split(";")[0].strip().lower() != "application/json":
        return reject("415 Unsupported Media Type", "format")
    try:
        size = int(environ.get("CONTENT_LENGTH") or 0)
        if not 0 < size <= 4096:
            return reject("400 Bad Request", "format")
        body = json.loads(environ["wsgi.input"].read(size).decode("utf-8"))
        username, password = body["username"], body["password"]
        if not all(isinstance(v, str) and v.isprintable() and v.strip() for v in (username, password)):
            return reject("400 Bad Request", "format")
        username = username.strip()
        if len(username) > 128 or len(password) > 256:
            return reject("400 Bad Request", "format")
        name = body.get("name", "")
        if (not isinstance(name, str) or not name.strip() or not re.fullmatch(r"[\u3400-\u9fffA-Za-z· ]{1,24}", name)
                or any(s.casefold() in name.casefold() for s in (username, password) if len(s) >= 3)):
            return reject("400 Bad Request", "name")
    except (ValueError, TypeError, KeyError, RecursionError):
        return reject("400 Bad Request", "format")
    if not allow_login(username):
        return reject("429 Too Many Requests", "rate")
    start_response("200 OK", HEADERS + [("Content-Type", "application/x-ndjson; charset=utf-8"),
                                       ("X-Accel-Buffering", "no")])
    return stream(username, password, name.strip())

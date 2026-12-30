"""pigai.cheese.ink 的独立 WSGI 服务。只做当次查询，与 AutoSign 账号库和定时任务无关。"""
import hashlib
import hmac
import json
import re
import os
from pathlib import Path
import secrets
import sqlite3
import threading
import time
from http.client import HTTPException
from http.cookies import CookieError, SimpleCookie

import score_board
from scores import QueryError, history_events, login

ORIGIN = os.environ.get("PIGAI_ORIGIN", "https://pigai.cheese.ink")
SESSION_NAME = "__Host-pigai-admin"
SESSION_LIFETIME = 400 * 86400


def admin_headers(environ):
    """专属链接授权当前浏览器。返回 None 表示拒绝，空列表表示无需续期。"""
    credentials = os.environ.get("CREDENTIALS_DIRECTORY")
    if not credentials:
        return None
    try:
        token = (Path(credentials) / "admin_token").read_bytes().strip()
    except OSError:
        return None
    if not re.fullmatch(rb"[a-zA-Z0-9_-]{16}", token):
        return None

    def sign(value):
        return hmac.new(token, ("pigai-browser-v1:" + value).encode(), hashlib.sha256).hexdigest()

    now = int(time.time())
    supplied = environ.get("HTTP_AUTHORIZATION", "").encode()
    if supplied:
        if not secrets.compare_digest(supplied, b"Bearer " + token):
            return None
    else:
        try:
            session = SimpleCookie(environ.get("HTTP_COOKIE", ""))[SESSION_NAME].value
        except (CookieError, KeyError):
            return None
        match = re.fullmatch(r"(([0-9]{1,12})\.[0-9a-f]{32})\.([0-9a-f]{64})", session)
        if not match or not secrets.compare_digest(match[3], sign(match[1])):
            return None
        age = now - int(match[2])
        if not 0 <= age < SESSION_LIFETIME:
            return None
        if age < 86400:
            return []

    value = f"{now}.{secrets.token_hex(16)}"
    flags = f"Path=/; Max-Age={SESSION_LIFETIME}; Secure; SameSite=Strict"
    # view 只决定是否请求班级表，权限检查始终依赖 HttpOnly 的签名凭据。
    return [("Set-Cookie", f"__Host-pigai-view=class; {flags}"),
            ("Set-Cookie", f"{SESSION_NAME}={value}.{sign(value)}; HttpOnly; {flags}")]


HEADERS = [("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff")]
# 在同一个进程内限制重复登录。内存仅短暂保留加盐摘要和时间。
_salt = secrets.token_bytes(32)
_lock = threading.Lock()
_recent = {}
_inflight = set()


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


def normalize_phone(value):
    phone = re.sub(r"[ \-]", "", value.strip())
    matched = re.fullmatch(r"(?:(?:\+|00)?86)?(1[3-9][0-9]{9})", phone)
    return matched[1] if matched else None


def stream(username, password, suffix):
    reserved = None
    try:
        # 只在确定提交资格时加锁，网络查询不阻塞其他人的提交。
        with _lock:
            member, name = score_board.identify(username, suffix)
            if name is None:
                raise QueryError("suffix")
            if member in _inflight:
                raise QueryError("busy")
            _inflight.add(member)
            reserved = member
        if not allow_login(username):
            raise QueryError("rate")
        with login(username, password) as read:
            del username, password
            score_board.mark_login(suffix, failed=False)
            yield encode({"type": "login"})
            records = {}
            for event in history_events(read):
                for record in event.get("records", []):
                    records[record["date"]] = record
                yield encode(event)
        score_board.submit(member, name, suffix, list(records.values()))
        yield encode({"type": "done"})
    except score_board.AlreadySubmitted:
        yield encode({"type": "error", "code": "duplicate"})
    except score_board.StudentAlreadySubmitted:
        yield encode({"type": "error", "code": "occupied"})
    except sqlite3.Error:
        yield encode({"type": "error", "code": "board"})
    except QueryError as exc:
        if str(exc) == "login" and reserved is not None:
            try:
                score_board.mark_login(suffix, failed=True)
            except sqlite3.Error:
                # 记录状态失败时，学生仍需要看到真实的登录错误及找回入口。
                pass
        yield encode({"type": "error", "code": str(exc)})
    except (OSError, HTTPException):
        yield encode({"type": "error", "code": "network"})
    except Exception:
        # 不能把含有上游页面或请求数据的异常写入日志。
        yield encode({"type": "error", "code": "internal"})
    finally:
        if reserved is not None:
            with _lock:
                _inflight.discard(reserved)


def application(environ, start_response):
    def reject(status, code):
        start_response(status, HEADERS + [("Content-Type", "application/json")])
        return [encode({"type": "error", "code": code})]

    if environ.get("QUERY_STRING"):
        return reject("400 Bad Request", "format")
    if environ.get("PATH_INFO") == "/api/class" and environ.get("REQUEST_METHOD") == "GET":
        grant = admin_headers(environ)
        if grant is None:
            return reject("403 Forbidden", "denied")
        try:
            payload = encode({"students": score_board.roster()})
        except sqlite3.Error:
            return reject("503 Service Unavailable", "board")
        tag = '"' + hashlib.sha256(payload).hexdigest() + '"'
        headers = HEADERS + grant + [("ETag", tag), ("Content-Type", "application/json; charset=utf-8")]
        if environ.get("HTTP_IF_NONE_MATCH") == tag:
            start_response("304 Not Modified", headers)
            return []
        start_response("200 OK", headers)
        return [payload]
    if environ.get("PATH_INFO") != "/api/scores":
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
        if not isinstance(body, dict) or set(body) != {"username", "password", "suffix"}:
            return reject("400 Bad Request", "format")
        username, password = body["username"], body["password"]
        if not all(isinstance(v, str) and v.isprintable() and v.strip() for v in (username, password)):
            return reject("400 Bad Request", "format")
        username = normalize_phone(username)
        if username is None or len(password) > 256:
            return reject("400 Bad Request", "format")
        suffix = body.get("suffix")
        if not isinstance(suffix, str) or not re.fullmatch("[0-9]{2}", suffix):
            return reject("400 Bad Request", "suffix")
    except (ValueError, TypeError, KeyError, RecursionError):
        return reject("400 Bad Request", "format")
    start_response("200 OK", HEADERS + [("Content-Type", "application/x-ndjson; charset=utf-8"),
                                       ("X-Accel-Buffering", "no")])
    return stream(username, password, suffix)

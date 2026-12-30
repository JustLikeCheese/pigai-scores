"""湖南英语写作大赛只读客户端。每次登录独立，逐页产出进度和已核实的成绩。"""
import datetime as dt
import re
import time
import urllib.parse
from contextlib import contextmanager
from html.parser import HTMLParser

import requests

BASE = "https://www.pigai.org"
ENTRY = BASE + "/zt/hunan/?sessionid="
COMPLETED = "/index.php?c=write"
# 参赛账号「我的老师 → 湖南省本科高校英语写作大赛」指向的题目列表。
CONTEST = COMPLETED + "&a=tlist&tid=19681113"
TEACHER = "湖南省本科高校英语写作大赛"


class QueryError(Exception):
    """只传递预定义错误码，避免把上游错误、网页或凭据返回面板。"""


def redirect_path(location):
    url = urllib.parse.urljoin(BASE + "/", location)
    if not url.startswith(BASE + "/"):
        raise QueryError("redirect")
    return url[len(BASE):]


@contextmanager
def login(username, password):
    # 每次查询独享 HTTPS 连接和内存 Cookie，翻页复用连接，结束或中断时一并关闭。
    with requests.Session() as session:
        session.trust_env = False
        session.headers.update({"User-Agent": "pigai-check/1.0", "Referer": ENTRY})
        deadline = time.monotonic() + 100

        def request(path, data):
            # 历史版本多的作文可能超过千条，生成整个页面会比列表慢。
            timeout = 45 if "&a=history&" in path else 15
            for attempt in range(2):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise QueryError("timeout")
                retry = data is None and attempt == 0
                try:
                    response = session.request("POST" if data is not None else "GET", BASE + path,
                                               data=data, allow_redirects=False,
                                               timeout=(min(4, remaining), min(timeout, remaining)))
                except (requests.Timeout, requests.ConnectionError):
                    if not retry:
                        raise
                else:
                    if not retry or response.status_code not in (502, 503, 504):
                        return response
                    response.close()
                time.sleep(0.3)

        def read(path, data=None):
            for _ in range(5):
                for cookie in session.cookies:
                    if cookie.name == "old":
                        cookie.value = "2012"  # 使用旧版成绩列表。
                with request(path, data) as response:
                    if response.status_code in (301, 302, 303) and "Location" in response.headers:
                        path = redirect_path(response.headers["Location"])
                        data = None
                        continue
                    if response.status_code != 200:
                        raise QueryError("network")
                    return response.content.decode("utf-8", "replace")
            raise QueryError("redirect")

        read("/?a=login&refurl=" + urllib.parse.quote(ENTRY, safe=""),
             {"username": username, "password": password})
        del username, password
        if not any(c.name == "_JUKU_USER" and c.value for c in session.cookies):
            raise QueryError("login")
        yield read


class ListPage(HTMLParser):
    """两种列表都用 ul.reItemS，每个 li 是一列，链接文字可嵌套。"""

    def __init__(self, html, path):
        super().__init__()
        self.path = path
        self.rows = []
        self.history_link = None
        self.row = self.cell = None
        self.last = 1
        self.feed(html)
        self.close()
        if self.row is not None:
            raise QueryError("layout")

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            href = attrs.get("href") or ""
            if self.row is not None and re.fullmatch(r"/index\.php\?c=write&a=history&eid=\d+", href):
                self.history_link = href
            match = re.fullmatch(re.escape(self.path) + r"&pageno=(\d+)", href)
            if match:
                self.last = max(self.last, int(match[1]))
        if tag == "ul" and "reItemS" in (attrs.get("class") or "").split():
            self.row = []
            self.history_link = None
        elif tag == "li" and self.row is not None:
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag == "li" and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "ul" and self.row is not None:
            self.rows.append((self.row, self.history_link))
            self.row = self.cell = None


def pages(read, path):
    # 跟随本列表的页码，不请求页面传来的 URL。识别翻页循环、过期登录和页面改版。
    page = last = 1
    seen = set()
    while page <= last:
        if page > 1:
            time.sleep(0.1)
        html = read(path if page == 1 else f"{path}&pageno={page}")
        if path == COMPLETED:
            if 'id="essayList"' not in html or "成绩" not in html or "提交次数" not in html:
                raise QueryError("layout")
        elif TEACHER not in html or "截止日期" not in html or "状态" not in html:
            raise QueryError("layout")
        parsed = ListPage(html, path)
        last = max(last, parsed.last)
        if not parsed.rows and (path == CONTEST or last > 1):
            raise QueryError("layout")
        key = tuple(row[0] for row, _ in parsed.rows if row)
        if not parsed.rows:
            return
        if not key or key in seen:
            raise QueryError("layout")
        seen.add(key)
        yield parsed.rows
        page += 1


def parse_score(raw):
    if raw in ("", "-", "--", "—", "待批改", "待评分", "未评分", "批改中", "未公布", "未出分"):
        return None
    match = re.fullmatch(r"(\d{1,3}(?:\.\d+)?)\s*分?", raw)
    if not match or float(match[1]) > 150:
        raise QueryError("layout")
    return float(match[1])


def best_score(read, essay):
    _, raw, attempts, link = essay
    current = parse_score(raw)
    if attempts == 1:
        return current
    if not link:
        raise QueryError("layout")
    page = read(link)
    cells = re.findall(r"""<td\b[^>]*\bclass=["']v_cj["'][^>]*>(.*?)</td>""", page, re.I | re.S)
    if not cells:
        raise QueryError("layout")
    # 已完成列表的提交次数可能大于历史表展示的版本数。仅接受完整的单页表格，
    # 每个可见版本均须有分数栏，缺少的版本不补零。
    if attempts and len(cells) < attempts:
        versions = re.findall(r"""<td\b[^>]*\bclass=["']v_no["']""", page, re.I)
        if (len(versions) != len(cells) or not re.search(r"</table>.*</html>", page, re.S | re.I)
                or "pageno=" in page or "下一页" in page):
            raise QueryError("layout")
    scores = [parse_score(re.sub(r"<[^>]+>", "", cell).strip()) for cell in cells]
    return max((s for s in [current, *scores] if s is not None), default=None)


def history_events(read):
    # 已完成列表有最终分，但还混有其他作业。比赛列表有题号和日期，没有分数。
    completed = {}
    for page, rows in enumerate(pages(read, COMPLETED), 1):
        for row, link in rows:
            if len(row) < 7 or not row[0].isdigit():
                raise QueryError("layout")
            completed.setdefault(row[0], (row[3], row[5], int(row[6]) if row[6].isdigit() else None, link))
        yield {"type": "progress", "page": page}
    if not completed:
        return

    # 每道打卡题在当天截止。按题号关联，不能只靠日期或学生自拟的标题认定参赛。
    dates = [r[0] for r in completed.values() if re.fullmatch(r"\d{4}-\d\d-\d\d", r[0])]
    earliest = min(dates) if len(dates) == len(completed) else None
    days = {}
    for rows in pages(read, CONTEST):
        deadlines = []
        records = {}
        for row, _ in rows:
            if len(row) < 5 or not row[0].isdigit():
                raise QueryError("layout")
            day = row[3]
            try:
                dt.date.fromisoformat(day)
            except ValueError:
                raise QueryError("layout") from None
            deadlines.append(day)
            essay = completed.pop(row[0], None)
            if essay is None:
                continue
            score = best_score(read, essay)
            if day not in days or (score is not None and (days[day] is None or score > days[day])):
                days[day] = score
                records[day] = {"date": day, "score": score}
        yield {"type": "records", "records": list(records.values())}
        # 题目按日期倒序。读完全部匹配项或越过最早提交日期后，无需再翻往年的题库。
        if not completed or (earliest and max(deadlines) < earliest):
            break

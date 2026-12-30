"use strict";

function scoreSnapshot(students, range = "") {
  const average = scores => scores.length ? scores.reduce((a, b) => a + b, 0) / scores.length : null;
  const dates = [...new Set(students.flatMap(s => s.records.map(r => r.date)))]
    .filter(d => d.startsWith(range)).sort();
  const rows = students.map(s => {
    const byDate = new Map(s.records.map(r => [r.date, r.score]));
    const data = dates.map(d => byDate.get(d));
    const scores = data.filter(Number.isFinite);
    const days = data.filter(n => n !== undefined).length;
    const state = days ? "recorded" : s.login_failed ? "failed" : "empty";
    return {studentId: s.student_id, name: s.name, state, days, avg: average(scores), data};
  });
  const headers = ["学号", "姓名", "打卡天数", "平均分"];
  return {headers, dates, rows, range: range || "全部月份"};
}

function renderMatrix(target, model, latestFirst, local = null) {
  const table = document.createElement("table");
  const header = table.createTHead().insertRow();
  const body = table.createTBody();
  const order = model.dates.map((_, i) => i);
  if (latestFirst) order.reverse();
  const headers = local ? ["学号后两位", "状态", ...model.headers.slice(2)] : model.headers;
  for (const col of [...headers, ...order.map(i => model.dates[i])]) {
    const th = document.createElement("th");
    th.textContent = col;
    th.scope = "col";
    header.append(th);
  }
  for (const row of model.rows) {
    const tr = body.insertRow();
    tr.className = row.state;
    const id = tr.insertCell();
    const label = document.createElement("th");
    label.scope = "row";
    tr.append(label);
    if (local && row.days && local.multiple) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = row.studentId;
      button.setAttribute("aria-pressed", String(row.studentId === local.selected));
      button.setAttribute("aria-label", "查看尾号 " + row.studentId + " 的成绩日历");
      button.onclick = () => local.select(row.studentId);
      id.append(button);
    } else {
      id.textContent = row.studentId;
    }
    const states = {recorded: "已提交", failed: "登录失败", empty: "暂无记录"};
    label.textContent = local ? states[row.state] : row.name;
    if (!row.days) {
      tr.title = row.state === "failed" ? "该学号有登录失败记录" : "暂无打卡记录";
      label.setAttribute("aria-label", label.textContent + "，" + tr.title);
      for (let i = 0; i < order.length + 2; i++) tr.insertCell();
      continue;
    }
    tr.insertCell().textContent = row.days;
    tr.insertCell().textContent = row.avg === null ? "—" : row.avg.toFixed(2);
    for (const i of order) {
      const cell = tr.insertCell(), value = row.data[i];
      cell.textContent = value === undefined ? "" : value ?? "待出分";
      if (value === null) cell.className = "pending";
    }
  }
  target.replaceChildren(table);
}

// 首次访问专属链接时交换浏览器授权，之后仍由服务器逐次验证。
(() => {
  window.addEventListener("hashchange", () => location.reload());
  let token = /^#[a-zA-Z0-9_-]{16}$/.test(location.hash) ? location.hash.slice(1) : "";
  const remembered = () => document.cookie.split(/;\s*/).includes("__Host-pigai-view=class");
  let openPreview = new URLSearchParams(location.search).has("preview");
  let students = [], version = "", current, preview, request = 0;
  const period = $("period");
  function summary(target, model) {
    const counts = {recorded: 0, failed: 0, empty: 0};
    for (const row of model.rows) counts[row.state]++;
    const items = [["recorded", "有记录"], ["empty", period.value ? "当月无记录" : "未提交"], ["failed", "登录失败"]];
    target.replaceChildren(...items.map(([state, label]) => {
      const badge = document.createElement("span");
      badge.className = state;
      badge.textContent = label + " " + counts[state] + " 人";
      return badge;
    }));
  }

  function renderBoard() {
    current = scoreSnapshot(students, period.value);
    $("count").textContent = students.length + " 人";
    $("preview").disabled = $("export").disabled = !students.length;
    if (students.length) summary($("board-note"), current);
    else $("board-note").textContent = "暂无班级名单。";
    renderMatrix($("matrix"), current, true);
    if ($("viewer").open) renderPreview();
  }

  function hideBoard() {
    students = [];
    version = "";
    preview = current = null;
    if ($("viewer").open) $("viewer").close();
    $("sheet").replaceChildren();
    $("matrix").replaceChildren();
    $("class").hidden = true;
    renderDeviceTable();
  }

  async function refreshBoard() {
    if (!token && !remembered()) {
      if (!$("class").hidden) hideBoard();
      return;
    }
    const id = ++request;
    try {
      const headers = {};
      if (token) headers.Authorization = "Bearer " + token;
      if (version) headers["If-None-Match"] = version;
      const response = await fetch("/api/class", {cache: "no-store", credentials: "same-origin", headers});
      if (response.status === 304 || id !== request) return;
      if (response.status === 403) {
        hideBoard();
        if (!token) document.cookie = "__Host-pigai-view=; Max-Age=0; Path=/; Secure; SameSite=Strict";
        token = "";
        $("status").textContent = "管理员链接无效或已失效。";
        return;
      }
      if (!response.ok) throw new Error();
      const body = await response.json();
      if (id !== request) return;
      if (remembered()) {
        token = "";
        if (location.hash || openPreview) history.replaceState(null, "", location.pathname);
      }
      $("class").hidden = false;
      $("device-results").hidden = true;
      $("device-matrix").replaceChildren();
      students = body.students;
      version = response.headers.get("ETag") || "";
      const selected = period.value;
      const months = [...new Set(students.flatMap(s => s.records.map(r => r.date.slice(0, 7))))].sort().reverse();
      period.replaceChildren(new Option("全部月份", ""), ...months.map(m => new Option(monthFormat(m), m)));
      if (months.includes(selected)) period.value = selected;
      renderBoard();
      if (openPreview && current.rows.length) {
        openPreview = false;
        $("preview").click();
      }
    } catch {
      if (id !== request) return;
      version = "";
      $("class").hidden = false;
      $("device-results").hidden = true;
      $("board-note").textContent = "暂时无法更新全班成绩，稍后自动重试。";
    }
  }

  period.onchange = () => { renderBoard(); $("matrix").scrollLeft = 0; };
  function renderPreview() {
    preview = current;
    summary($("scope"), preview);
    const description = document.createElement("b");
    description.textContent = preview.range + " · " + preview.rows.length + " 人 · " + preview.dates.length + " 个比赛日";
    $("scope").prepend(description);
    renderMatrix($("sheet"), preview, false);
  }
  $("preview").onclick = () => {
    renderPreview();
    $("viewer").showModal();
    $("sheet").scrollLeft = 0;
    $("sheet").scrollTop = 0;
  };
  $("close").onclick = () => $("viewer").close();
  $("viewer").onclose = () => { preview = null; $("sheet").replaceChildren(); };
  $("export").onclick = () => downloadScores(current);
  $("save-preview").onclick = () => downloadScores(preview);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshBoard(); });
  setInterval(() => { if (!document.hidden) refreshBoard(); }, 10000);
  window.addEventListener("report-updated", refreshBoard);
  window.addEventListener("pageshow", refreshBoard);
  window.addEventListener("pagehide", () => {
    ++request;
    if (!$("class").hidden) hideBoard();
  });
})();

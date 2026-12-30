"use strict";

// 管理员短码放在 URL 片段中，只通过请求头发给本站的班级接口。
(() => {
  const token = location.hash.slice(1);
  if (!/^[a-zA-Z0-9_-]{16}$/.test(token)) return;
  $("personal").hidden = true;
  $("class").hidden = false;
  document.title = "全班成绩表 · 湖南英语写作打卡";
  let students = [], version = "", current, preview, request = 0;
  const period = $("period");
  const average = scores => scores.length ? scores.reduce((a, b) => a + b, 0) / scores.length : null;

  function snapshot() {
    const range = period.value;
    const dates = [...new Set(students.flatMap(s => s.records.map(r => r.date)))]
      .filter(d => d.startsWith(range)).sort();
    const rows = students.map(s => {
      const byDate = new Map(s.records.map(r => [r.date, r.score]));
      const data = dates.map(d => byDate.get(d));
      const scores = data.filter(Number.isFinite);
      return {name: s.name, days: data.filter(n => n !== undefined).length, avg: average(scores), data};
    });
    return {dates, rows, range: range || "全部月份"};
  }

  function matrix(target, model, latestFirst) {
    const table = document.createElement("table");
    const header = table.createTHead().insertRow();
    const body = table.createTBody();
    const order = model.dates.map((_, i) => i);
    if (latestFirst) order.reverse();
    for (const col of ["姓名", "打卡天数", "平均分", ...order.map(i => model.dates[i])]) {
      const th = document.createElement("th");
      th.textContent = col;
      th.scope = "col";
      header.append(th);
    }
    for (const row of model.rows) {
      const tr = body.insertRow();
      const name = document.createElement("th");
      name.textContent = row.name;
      name.scope = "row";
      tr.append(name);
      tr.insertCell().textContent = row.days;
      tr.insertCell().textContent = row.avg === null ? "—" : row.avg.toFixed(2);
      for (const i of order) {
        const cell = tr.insertCell(), value = row.data[i];
        cell.textContent = value === undefined ? "—" : value ?? "待出分";
        if (value === undefined) cell.className = "missing";
        if (value === null) cell.className = "pending";
      }
    }
    target.replaceChildren(table);
  }

  function renderBoard() {
    current = snapshot();
    $("count").textContent = students.length + " 人";
    $("preview").disabled = $("export").disabled = !current.dates.length;
    $("board-note").textContent = students.length
      ? "按同学最近一次提交的记录统计。左右滑动查看各日分数，横线表示无记录。"
      : "暂时没有打卡成绩。";
    matrix($("matrix"), current, true);
  }

  async function refreshBoard() {
    const id = ++request;
    try {
      const response = await fetch("/api/class", {cache: "no-store", credentials: "omit",
        headers: {Authorization: "Bearer " + token, ...(version ? {"If-None-Match": version} : {})}});
      if (response.status === 304 || id !== request) return;
      if (response.status === 403) {
        students = [];
        version = "";
        renderBoard();
        if ($("viewer").open) $("viewer").close();
        $("board-note").textContent = "管理员链接无效或已失效。";
        return;
      }
      if (!response.ok) throw new Error();
      const body = await response.json();
      if (id !== request) return;
      students = body.students;
      version = response.headers.get("ETag") || "";
      const selected = period.value;
      const months = [...new Set(students.flatMap(s => s.records.map(r => r.date.slice(0, 7))))].sort().reverse();
      period.replaceChildren(new Option("全部月份", ""), ...months.map(m => new Option(monthFormat(m), m)));
      if (months.includes(selected)) period.value = selected;
      renderBoard();
    } catch {
      if (id !== request) return;
      version = "";
      $("board-note").textContent = "暂时无法更新全班成绩，稍后自动重试。";
    }
  }

  period.onchange = () => { renderBoard(); $("matrix").scrollLeft = 0; };
  $("preview").onclick = () => {
    preview = current;
    $("scope").textContent = preview.range + "，共 " + preview.rows.length + " 人、" + preview.dates.length +
      " 个比赛日。下载表按日期从早到晚排列，无记录的单元格留空。";
    matrix($("sheet"), preview, false);
    $("viewer").showModal();
    $("sheet").scrollLeft = 0;
  };
  $("close").onclick = () => $("viewer").close();
  $("viewer").onclose = () => { preview = null; $("sheet").replaceChildren(); };
  $("export").onclick = () => downloadScores(current);
  $("save-preview").onclick = () => downloadScores(preview);
  window.addEventListener("hashchange", () => location.reload());
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshBoard(); });
  setInterval(() => { if (!document.hidden) refreshBoard(); }, 10000);
  refreshBoard();
})();

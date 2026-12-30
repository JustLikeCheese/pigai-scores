"use strict";

const $ = id => document.getElementById(id);
const messages = {
  suffix: "请核对学号后两位。",
  duplicate: "该手机号已提交",
  occupied: "该学号已有成绩，不能重复提交。",
  busy: "该手机号正在提交中。",
  board: "成绩汇总暂时不可用，请稍后重新提交。",
  login: "请检查批改网手机号和密码。忘记密码可前往批改网重置。",
  format: "请填写有效的批改网手机号和密码。",
  rate: "查询过于频繁，请一分钟后再试。",
  layout: "无法完整识别批改网记录，暂时无法确认所有成绩。",
  network: "连接批改网失败，请稍后重试。",
  timeout: "查询超时，请稍后再试。",
  redirect: "批改网要求额外验证，请先前往官网登录。",
  internal: "查询中断，请稍后再试。",
};
const monthFormat = key => key.slice(0, 4) + " 年 " + Number(key.slice(5)) + " 月";
const pad = n => String(n).padStart(2, "0");
let active, month = "", records = [];
const deviceKey = "pigai.device-reports.v1";
let deviceReports = [], selectedSuffix = "";

// 只持久化本浏览器提交的尾号、状态和每日最高分，绝不缓存请求体或班级响应。
function readDeviceReports() {
  try {
    const data = JSON.parse(localStorage.getItem(deviceKey) || "[]");
    if (!Array.isArray(data)) return [];
    return data.filter(r => r && typeof r.suffix === "string" && /^\d{2}$/.test(r.suffix)
      && Array.isArray(r.records)).slice(0, 100).map(r => ({
      suffix: r.suffix,
      failed: r.failed === true,
      records: r.records.filter(v => v && typeof v.date === "string" && /^\d{4}-\d{2}-\d{2}$/.test(v.date)
        && (v.score === null || Number.isFinite(v.score))).map(({date, score}) => ({date, score})),
    }));
  } catch {
    return deviceReports;
  }
}

function saveDeviceReport(suffix, results, failed = false) {
  window.dispatchEvent(new Event("report-updated"));
  if ($("device-warning").hidden) deviceReports = readDeviceReports();
  const old = deviceReports.find(r => r.suffix === suffix);
  if (old?.records.length && !results.length) return;
  const report = {suffix, failed, records: results.map(({date, score}) => ({date, score}))};
  deviceReports = [report, ...deviceReports.filter(r => r.suffix !== suffix)];
  try {
    localStorage.setItem(deviceKey, JSON.stringify(deviceReports));
    $("device-warning").hidden = true;
  } catch {
    $("device-warning").hidden = false;
  }
}

function renderDeviceTable() {
  $("device-results").hidden = !deviceReports.length || !$("class").hidden;
  if ($("device-results").hidden) {
    $("device-matrix").replaceChildren();
    return;
  }
  const rows = deviceReports.map(r => ({student_id: r.suffix, login_failed: r.failed, records: r.records}))
    .sort((a, b) => a.student_id.localeCompare(b.student_id));
  const multiple = rows.filter(row => row.records.length).length > 1;
  $("device-hint").textContent = multiple ? "点击学号尾号切换日历" : "";
  renderMatrix($("device-matrix"), scoreSnapshot(rows), true, {
    selected: selectedSuffix, multiple,
    select: suffix => {
      if (active) return;
      showReport(suffix);
      $("status").textContent = "";
      $("status").className = "";
      $("month").scrollIntoView({block: "center"});
    },
  });
}

function showReport(suffix) {
  const report = deviceReports.find(r => r.suffix === suffix && r.records.length)
    || deviceReports.find(r => r.records.length);
  selectedSuffix = report?.suffix || "";
  records = report?.records || [];
  month = records[0]?.date.slice(0, 7) || "";
  $("shown-suffix").textContent = selectedSuffix ? "尾号 " + selectedSuffix : "";
  renderCalendar();
  renderDeviceTable();
}

function currentMonth() {
  return new Date(Date.now() + 8 * 3600_000).toISOString().slice(0, 7);
}

function togglePassword(show) {
  $("password").type = show ? "text" : "password";
  $("reveal").setAttribute("aria-pressed", String(show));
  $("reveal").setAttribute("aria-label", show ? "隐藏密码" : "显示密码");
}

function setBusy(busy) {
  for (const field of $("form").elements) field.disabled = busy;
  $("submit").textContent = busy ? "查询中…" : "提交";
  $("cancel").hidden = !busy;
  $("status").className = busy ? "busy" : "";
}

function cancelQuery() {
  active?.abort();
  active = null;
  setBusy(false);
  $("account").value = $("password").value = "";
  togglePassword(false);
  $("status").textContent = "";
  showReport(selectedSuffix);
}

function renderCalendar() {
  const display = month || currentMonth();
  const [year, n] = display.split("-").map(Number);
  $("month").textContent = monthFormat(display);
  const byDate = new Map(records.map(r => [r.date, r]));
  const offset = (new Date(year, n - 1, 1).getDay() + 6) % 7;
  const length = new Date(year, n, 0).getDate();
  const grid = document.createDocumentFragment();
  for (let i = 0; i < offset; i++) grid.append(document.createElement("div"));
  for (let d = 1; d <= length; d++) {
    const day = document.createElement("div");
    const date = display + "-" + pad(d);
    const record = byDate.get(date);
    day.className = "day";
    day.textContent = d;
    if (record) {
      day.classList.add(record.score === null ? "pending" : "scored");
      const b = document.createElement("b");
      b.textContent = record.score ?? "待出分";
      day.append(b);
      day.title = date + " · " + (record.score === null ? "待出分" : record.score + " 分");
    }
    day.setAttribute("aria-label", day.title || date + " 无记录");
    grid.append(day);
  }
  $("calendar").replaceChildren(grid);
}

function shiftMonth(delta) {
  const [year, n] = (month || currentMonth()).split("-").map(Number);
  month = new Date(Date.UTC(year, n - 1 + delta, 1)).toISOString().slice(0, 7);
  renderCalendar();
}

function progress(event) {
  switch (event.type) {
    case "login":
      $("status").textContent = "登录成功，正在读取历史作文…";
      break;
    case "progress":
      $("status").textContent = "已读取 " + event.page + " 页作文，正在核对比赛题号…";
      break;
    case "records":
      if (event.records.length) {
        const byDate = new Map(active.results.map(r => [r.date, r]));
        for (const record of event.records) {
          const old = byDate.get(record.date);
          if (!old || (record.score ?? -1) > (old.score ?? -1)) byDate.set(record.date, record);
        }
        const first = !active.results.length;
        active.results = [...byDate.values()].sort((a, b) => b.date.localeCompare(a.date));
        records = active.results;
        if (first) month = records[0].date.slice(0, 7);
        $("shown-suffix").textContent = "尾号 " + active.suffix;
        renderCalendar();
      }
      $("status").textContent = "正在核对比赛记录，已找到 " + active.results.length + " 天的打卡成绩…";
      break;
    case "done":
      $("status").className = "";
      $("status").textContent = active.results.length
        ? active.results.at(-1).date + " 至 " + active.results[0].date + "，共 " + active.results.length + " 天打卡记录"
        : "登录成功，暂未找到湖南英语写作大赛的打卡记录。";
      return true;
    case "error":
      throw new Error(event.code);
    default:
      throw new Error("internal");
  }
  return false;
}

async function query(signal) {
  const pending = fetch("/api/scores", {
    method: "POST", credentials: "omit", cache: "no-store", redirect: "error", signal,
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({username: $("account").value.trim(), password: $("password").value,
      suffix: $("suffix").value}),
  });
  $("account").value = $("password").value = "";
  togglePassword(false);
  const response = await pending;
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(response.status === 429 ? "rate" : error.code || "network");
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const {value, done} = await reader.read();
    if (signal.aborted) return;
    if (done) throw new Error("network");
    buffer += decoder.decode(value, {stream: true});
    const lines = buffer.split("\n");
    buffer = lines.pop();
    for (const line of lines) if (progress(JSON.parse(line))) return;
  }
}

$("form").addEventListener("submit", async event => {
  event.preventDefault();
  if (active) return;
  const controller = new AbortController();
  const suffix = $("suffix").value;
  active = {suffix, results: [], abort: () => controller.abort()};
  $("status").setAttribute("role", "status");
  setBusy(true);
  $("status").textContent = "正在向批改网查询…";
  try {
    await query(controller.signal);
    if (controller.signal.aborted) return;
    saveDeviceReport(suffix, active.results);
    if (active.results.length) {
      selectedSuffix = suffix;
      renderDeviceTable();
    } else {
      showReport(selectedSuffix);
    }
    setBusy(false);
  } catch (e) {
    if (controller.signal.aborted) return;
    setBusy(false);
    const message = messages[e.message] || messages.network;
    const status = $("status");
    status.className = "error";
    status.setAttribute("role", "alert");
    if (e.message === "login") {
      saveDeviceReport(suffix, [], true);
      renderDeviceTable();
      const heading = document.createElement("strong");
      heading.textContent = "登录失败";
      const help = document.createElement("span");
      help.append(heading, document.createTextNode(message));
      const recovery = document.createElement("a");
      recovery.id = "recover-password";
      recovery.href = "https://www.pigai.org/?a=forgetPsw4";
      recovery.target = "_blank";
      recovery.rel = "noopener noreferrer";
      recovery.textContent = "重置密码";
      status.classList.add("login-error");
      status.replaceChildren(help, recovery);
    } else {
      status.textContent = message + (active.results.length && e.message !== "board" ? " 以下仅为部分记录。" : "");
    }
    if (!active.results.length && e.message !== "duplicate") {
      $(e.message === "suffix" ? "suffix" : "account").focus();
    }
  } finally {
    if (!controller.signal.aborted) active = null;
  }
});

$("reveal").onclick = () => togglePassword($("password").type === "password");
$("cancel").onclick = cancelQuery;
$("prev").onclick = () => shiftMonth(-1);
$("next").onclick = () => shiftMonth(1);
window.addEventListener("pageshow", () => {
  if ($("personal").hidden || active) return;
  deviceReports = readDeviceReports();
  showReport(selectedSuffix);
});
window.addEventListener("storage", event => {
  if (event.key !== deviceKey || $("personal").hidden || active) return;
  deviceReports = readDeviceReports();
  showReport(selectedSuffix);
});
window.addEventListener("pagehide", () => {
  active?.abort();
  active = null;
  setBusy(false);
  $("account").value = $("password").value = "";
  togglePassword(false);
  $("status").textContent = "";
});

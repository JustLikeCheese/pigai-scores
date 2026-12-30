"use strict";

const $ = id => document.getElementById(id);
const messages = {
  name: "请输入姓名，不要包含账号、密码或数字。",
  board: "成绩汇总暂时不可用，请稍后重新提交。",
  login: "批改网登录失败，请核对账号和密码，或先到官网完成登录验证。",
  format: "请填写有效的批改网账号和密码。",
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
  $("reset").textContent = busy ? "取消查询" : "清空";
  $("status").className = busy ? "busy" : "";
}

function clearResults() {
  records = [];
  month = "";
  $("title").textContent = "每日打卡成绩";
  $("status").textContent = "";
  $("title").textContent = "每日打卡成绩";
  $("status").textContent = "";
  renderCalendar();
}

function reset() {
  active?.abort();
  active = null;
  setBusy(false);
  $("form").reset();
  togglePassword(false);
  clearResults();
  $("reset").hidden = true;
}

function renderCalendar() {
  const display = month || currentMonth();
  const [year, n] = display.split("-").map(Number);
  $("month").textContent = monthFormat(display);
  const byDate = new Map();
  for (const record of records) {
    const old = byDate.get(record.date);
    if (!old || (record.score ?? -1) > (old.score ?? -1)) byDate.set(record.date, record);
  }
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
        records = [...new Map([...records, ...event.records].map(r => [r.date, r])).values()];
        records.sort((a, b) => b.date.localeCompare(a.date));
        month ||= records[0].date.slice(0, 7);
        renderCalendar();
      }
      $("status").textContent = "正在核对比赛记录，已找到 " + records.length + " 天的打卡成绩…";
      break;
    case "done":
      $("status").className = "";
      $("status").textContent = records.length
        ? records.at(-1).date + " 至 " + records[0].date + "，共 " + records.length + " 天打卡记录"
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
      name: $("name").value.trim()}),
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
  active = controller;
  clearResults();
  const name = $("name").value.trim();
  if (name) $("title").textContent = name + "的每日打卡成绩";
  $("reset").hidden = false;
  setBusy(true);
  $("status").textContent = "正在向批改网查询…";
  try {
    await query(controller.signal);
    if (controller.signal.aborted) return;
    $("form").reset();
    setBusy(false);
  } catch (e) {
    if (controller.signal.aborted) return;
    setBusy(false);
    const message = messages[e.message] || messages.network;
    $("status").textContent = message + (records.length && e.message !== "board" ? " 以下仅为部分记录。" : "");
    $("status").className = "error";
    if (!records.length) {
      $("title").textContent = "每日打卡成绩";
      $("account").focus();
    }
  } finally {
    if (active === controller) active = null;
  }
});

$("reveal").onclick = () => togglePassword($("password").type === "password");
$("reset").onclick = () => { reset(); $("account").focus(); };
$("prev").onclick = () => shiftMonth(-1);
$("next").onclick = () => shiftMonth(1);
window.addEventListener("pagehide", reset);
reset();

// 换算小工具 · 前端：调用 Flask 后端 API
const CATEGORIES = [
  ["currency", "💱 货币"], ["length", "📏 长度"], ["weight", "⚖️ 重量"],
  ["temperature", "🌡️ 温度"], ["area", "▦ 面积"], ["volume", "🧪 体积"],
  ["speed", "🚀 速度"], ["data", "💾 数据量"],
];
let units = {};
let currentCategory = "currency";
let ratesInfo = null;

const $ = id => document.getElementById(id);
function fmt(n, digits) {
  if (n == null || !isFinite(n)) return "—";
  return Number(n).toLocaleString("zh-CN", { maximumFractionDigits: digits == null ? 4 : digits });
}

async function loadUnits() {
  const res = await fetch("/api/units");
  units = await res.json();
  const tabs = $("tabs");
  CATEGORIES.forEach(([cat, label]) => {
    const b = document.createElement("button");
    b.textContent = label;
    b.dataset.tab = cat;
    if (cat === currentCategory) b.classList.add("active");
    b.onclick = () => {
      currentCategory = cat;
      document.querySelectorAll("#tabs button").forEach(x => x.classList.remove("active"));
      b.classList.add("active");
      $("panelTitle").textContent = label.replace(/^[^\s]+\s/, "") + "换算";
      $("rateRow").hidden = cat !== "currency";
      fillUnits();
      convert();
    };
    tabs.appendChild(b);
  });
  fillUnits();
}

function fillUnits() {
  const table = units[currentCategory] || {};
  const from = $("fromUnit"), to = $("toUnit");
  from.innerHTML = ""; to.innerHTML = "";
  Object.entries(table).forEach(([code, label]) => {
    from.add(new Option(label + (code !== label ? " " + code : ""), code));
    to.add(new Option(label + (code !== label ? " " + code : ""), code));
  });
  const defaults = { currency: ["CNY", "USD"], length: ["m", "ft"], weight: ["kg", "jin"],
    temperature: ["C", "F"], area: ["m2", "mu"], volume: ["L", "gal"],
    speed: ["km/h", "m/s"], data: ["GB", "MB"] };
  const d = defaults[currentCategory] || [];
  if (d[0]) from.value = d[0];
  if (d[1]) to.value = d[1];
}

async function loadRates() {
  const status = $("rateStatus");
  status.textContent = "正在获取汇率…";
  try {
    const res = await fetch("/api/rates?base=CNY");
    ratesInfo = await res.json();
    if (!res.ok) throw new Error(ratesInfo.error || "获取失败");
    const stale = ratesInfo.stale ? "（⚠ 过期缓存，仅供参考）" : "";
    status.innerHTML = `<span class="${ratesInfo.stale ? "warn" : "ok"}">✓ 汇率${ratesInfo.rate_date ? "日期 " + ratesInfo.rate_date : ""}，来源：${ratesInfo.source === "online" ? "在线获取" : "缓存"}${stale}</span>，基准：1 CNY，获取于 ${new Date(ratesInfo.fetched_at).toLocaleString("zh-CN")}`;
  } catch (e) {
    status.innerHTML = `<span class="warn">⚠ 在线汇率获取失败，请手动输入汇率。</span>`;
  }
}

async function convert() {
  const amount = parseFloat($("amount").value);
  const from = $("fromUnit").value, to = $("toUnit").value;
  const resultEl = $("result"), detailEl = $("detail");
  $("manualBase").textContent = from;
  $("manualTarget").textContent = to;
  if (isNaN(amount)) { resultEl.textContent = "—"; detailEl.textContent = ""; return; }
  try {
    const res = await fetch("/api/convert", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ category: currentCategory, amount, from, to }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "换算失败");
    resultEl.textContent = `${fmt(amount)} ${from} = ${fmt(data.result)} ${to}`;
    detailEl.textContent = (data.formula || "") +
      (data.rate != null ? `；汇率/系数：${fmt(data.rate, 6)}` : "") +
      `；来源：${data.source === "online" ? "在线汇率" : data.source === "manual" ? "手动汇率" : data.source === "stale-cache" ? "过期缓存汇率" : "固定换算"}` +
      "。已保存到历史记录。";
    loadHistory(); loadStats();
  } catch (e) {
    resultEl.textContent = "—";
    detailEl.textContent = e.message;
  }
}

async function loadHistory() {
  const res = await fetch("/api/history?limit=20");
  const rows = await res.json();
  const el = $("history");
  if (!rows.length) { el.textContent = "暂无历史记录。"; return; }
  el.innerHTML = "<table><tr><th>时间</th><th>类别</th><th>换算</th><th>结果</th><th></th></tr>" +
    rows.map(r => `<tr><td>${new Date(r.created_at).toLocaleString("zh-CN")}</td><td>${r.category}</td>` +
      `<td>${fmt(r.amount)} ${r.from_unit} → ${r.to_unit}</td><td>${fmt(r.result)}</td>` +
      `<td><button class="small-btn" onclick="deleteHistory(${r.id})">删除</button></td></tr>`).join("") + "</table>";
}
async function deleteHistory(id) {
  await fetch(`/api/history/${id}`, { method: "DELETE" });
  loadHistory(); loadStats();
}
async function loadFavorites() {
  const res = await fetch("/api/favorites");
  const rows = await res.json();
  const el = $("favorites");
  if (!rows.length) { el.textContent = "暂无收藏。点上方“☆ 收藏”可收藏当前换算组合。"; return; }
  el.innerHTML = rows.map(f =>
    `<span class="fav-chip" onclick="applyFavorite('${f.category}','${f.from_unit}','${f.to_unit}')">${f.category}：${f.from_unit} → ${f.to_unit}</span>`).join("");
}
function applyFavorite(cat, from, to) {
  currentCategory = cat;
  document.querySelectorAll("#tabs button").forEach(x => x.classList.toggle("active", x.dataset.tab === cat));
  $("panelTitle").textContent = cat + "换算";
  $("rateRow").hidden = cat !== "currency";
  fillUnits();
  $("fromUnit").value = from; $("toUnit").value = to;
  convert();
}
async function loadStats() {
  const res = await fetch("/api/stats");
  const s = await res.json();
  const el = $("stats");
  if (!s.total) { el.textContent = "暂无统计数据，先做一次换算吧。"; return; }
  const max = Math.max(...s.by_category.map(x => x.c), 1);
  el.innerHTML = `<div>累计换算 ${s.total} 次</div>` +
    s.by_category.map(x =>
      `<div class="stat-row"><span class="label">${x.category}</span><div class="bar" style="width:${Math.round(x.c / max * 200)}px"></div><span>${x.c} 次</span></div>`).join("") +
    (s.top_pairs.length ? `<div class="note">最常用：${s.top_pairs.map(p => `${p.category} ${p.from_unit}→${p.to_unit}（${p.c}次）`).join("；")}</div>` : "");
}

$("amount").oninput = () => { clearTimeout(window._t); window._t = setTimeout(convert, 400); };
$("fromUnit").onchange = convert;
$("toUnit").onchange = convert;
$("swapBtn").onclick = () => { const t = $("fromUnit").value; $("fromUnit").value = $("toUnit").value; $("toUnit").value = t; convert(); };
$("favBtn").onclick = async () => {
  const res = await fetch("/api/favorites", { method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ category: currentCategory, from: $("fromUnit").value, to: $("toUnit").value }) });
  if (res.status === 409) alert("已经收藏过这个组合了。");
  else if (!res.ok) alert("收藏失败。");
  loadFavorites();
};
$("applyRate").onclick = async () => {
  const rate = parseFloat($("manualRate").value);
  if (isNaN(rate) || rate <= 0) { alert("请先输入一个大于 0 的手动汇率。"); return; }
  const res = await fetch("/api/rates/override", { method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ base: "CNY", from: $("fromUnit").value, to: $("toUnit").value, rate }) });
  if (!res.ok) { alert("手动汇率保存失败。"); return; }
  $("rateStatus").innerHTML = '<span class="warn">当前使用手动输入的汇率（已存入数据库）。</span>';
  convert();
};
$("fetchRate").onclick = async () => { await loadRates(); convert(); };
$("refreshHistory").onclick = loadHistory;
$("clearHistory").onclick = async () => {
  if (!confirm("确定清空全部换算历史吗？")) return;
  await fetch("/api/history", { method: "DELETE" });
  loadHistory(); loadStats();
};

(async function init() {
  await loadUnits();
  await loadRates();
  await loadFavorites();
  await loadHistory();
  await loadStats();
  convert();
})();

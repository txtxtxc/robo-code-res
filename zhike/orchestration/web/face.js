/* 知客前台屏：订阅 SSE 快照并渲染。全部用 textContent，避免外部
   POST 进来的清单文字被当成 HTML 执行。 */

(function () {
  "use strict";

  var stage = document.getElementById("stage");
  var faceEl = document.getElementById("face");
  var headEl = document.getElementById("headline");
  var listEl = document.getElementById("items");
  var noteEl = document.getElementById("note");

  var STOCK = { ok: "●", low: "◐", empty: "○", unknown: "·" };

  function render(s) {
    if (!s || typeof s !== "object") return;

    stage.className = "state-" + (s.state || "idle");
    faceEl.textContent = s.expression || "-_-";
    headEl.textContent = s.headline || "";
    noteEl.textContent = s.note || (s.state === "error" ? s.reason || "" : "");

    var items = Array.isArray(s.items) ? s.items : [];
    listEl.replaceChildren();
    items.forEach(function (it) {
      var li = document.createElement("li");
      li.className = "row";

      var label = document.createElement("span");
      label.className = "label";
      label.textContent = it.label || it.item_id || "—";

      var qty = document.createElement("span");
      qty.className = "qty";
      qty.textContent = "×" + (it.quantity == null ? 1 : it.quantity);

      var src = document.createElement("span");
      src.className = "src";
      src.textContent = it.source_id || "--";

      var stock = document.createElement("span");
      stock.className = "stock";
      stock.textContent = STOCK[it.stock] || STOCK.unknown;
      stock.title = it.stock_word || "";

      li.append(label, qty, src, stock);
      listEl.appendChild(li);
    });

    if (items.length) stage.classList.add("has-items");
    if (items.length >= 5) stage.classList.add("count-" + Math.min(items.length, 8));
  }

  // ---------------------------------------------------------------- 事件流

  var src = new EventSource("/api/events");
  src.onmessage = function (ev) {
    try { render(JSON.parse(ev.data)); } catch (e) { /* 忽略坏帧 */ }
  };
  src.onerror = function () { /* EventSource 自行重连 */ };

  fetch("/api/state").then(function (r) { return r.json(); })
    .then(render).catch(function () {});

  // ---------------------------------------------------------------- 控制

  function post(path, body) {
    return fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {})
    });
  }

  // 路演用的假数据。真接通后由语言 / 视觉 / 执行模块 POST 同样的字典。
  var DEMO_ORDER = [
    { item_id: "water", quantity: 2, source_id: "S2", stock: "ok" },
    { item_id: "souvenir", quantity: 1, source_id: "S1", stock: "low" }
  ];
  var DEMO_FIXED = [
    { item_id: "water", quantity: 2, source_id: "S2", stock: "ok" },
    { item_id: "paper", quantity: 1, source_id: "S3", stock: "ok" }
  ];

  var KEYS = {
    "1": function () { return ["visitor_detected", {}]; },
    "2": function () { return ["order_updated", { items: DEMO_ORDER, order_version: 1 }]; },
    "3": function () { return ["confirmed", {}]; },
    "4": function () { return ["mismatch", { reason: "把纪念品认成了宣传资料" }]; },
    "5": function () { return ["miss", { item_id: "water" }]; },
    "6": function () { return ["order_updated", { items: DEMO_FIXED, order_version: 3 }]; },
    "7": function () { return ["done", {}]; },
    "0": function () { return ["reset", {}]; },
    "Escape": function () { return ["reset", {}]; }
  };

  document.addEventListener("keydown", function (ev) {
    var maker = KEYS[ev.key];
    if (!maker) return;
    ev.preventDefault();
    var pair = maker();
    var evt = Object.assign({ type: pair[0] }, pair[1] || {});
    post("/api/event", evt);
  });

  if (/[?&]keys=1/.test(location.search)) {
    document.getElementById("hint").hidden = false;
  }

  window.RobotFace = { render: render, post: post };
})();

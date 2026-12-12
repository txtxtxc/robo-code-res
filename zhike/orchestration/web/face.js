/* 知客前台屏：订阅 SSE 快照并渲染。全部用 textContent，避免外部
   POST 进来的清单文字被当成 HTML 执行。 */

(function () {
  "use strict";

  var stage = document.getElementById("stage");
  var faceEl = document.getElementById("face");
  var headEl = document.getElementById("headline");
  var listEl = document.getElementById("items");
  var noteEl = document.getElementById("note");
  var posterEl = document.getElementById("poster");

  var STOCK = { ok: "●", low: "◐", empty: "○", unknown: "·" };
  var MODES = ["face", "text", "image"];
  var ACCENTS = ["plain", "mint", "amber", "ice"];
  var imageVersion = null;
  var presentationSent = null;
  var renderedState = null;

  /* #stage 内容区只有 732px，250px 字号下 (*^ω^*) 这类宽表情会被裁掉两侧。
     WebKitGTK 把溢出文本的 Range / scrollWidth 都截到容器宽度，量不到真实字宽，
     所以按码位估宽（中日韩与符号区按全宽 1em，其余 0.6em）回退字号。 */
  var FACE_MAX_W = 680;
  var HEAD_MAX_W = 760;
  var HEAD_MAX_H = 800;

  function faceWeight(ch) {
    var cp = ch.codePointAt(0);
    var wide = (cp >= 0x1100 && cp <= 0x115f) ||
               (cp >= 0x2190 && cp <= 0x2bff) ||
               (cp >= 0x2e80 && cp <= 0xd7ff) ||
               (cp >= 0xf900 && cp <= 0xfaff) ||
               (cp >= 0xfe30 && cp <= 0xfe6f) ||
               (cp >= 0xff00 && cp <= 0xff60) ||
               (cp >= 0xffe0 && cp <= 0xffe6);
    return wide ? 1 : 0.6;
  }

  function emWidth(text) {
    var em = 0;
    for (var i = 0; i < text.length; i += 1) {
      em += faceWeight(text[i]);
    }
    return em;
  }

  /* 屏面外壳：模式 / 电源 / 亮度 / 配色。这四条与状态机正交，
     亮度只作用在 #stage 上，底色始终是黑的，不会被滤成灰。 */
  function applyShell(s) {
    var mode = MODES.indexOf(s.display_mode) >= 0 ? s.display_mode : "face";
    var accent = ACCENTS.indexOf(s.accent) >= 0 ? s.accent : "plain";
    document.body.className = "mode-" + mode +
      (accent === "plain" ? "" : " accent-" + accent);
    stage.className = "state-" + (s.state || "idle") +
      (s.power === false ? " power-off" : "");
    var b = Math.max(10, Math.min(100, Number(s.brightness) || 88));
    stage.style.filter = b >= 100 ? "" : "brightness(" + (b / 100).toFixed(2) + ")";
  }

  /* 图片字节不进快照，只给版本号；按版本换 src，避免每帧重新拉图闪一下。 */
  function applyImage(s) {
    if (s.has_image && s.image_version !== imageVersion) {
      posterEl.src = "/api/image?v=" + s.image_version;
      imageVersion = s.image_version;
    } else if (!s.has_image && imageVersion !== null) {
      posterEl.removeAttribute("src");
      imageVersion = null;
    }
    posterEl.hidden = !s.has_image;
  }

  /* .face / .headline 上有 font-size 过渡，过渡中 getComputedStyle 读到的是
     中间值，会让基准字号判断失真，所以量算期间先关掉过渡。 */
  function fitFace() {
    faceEl.style.transition = "none";
    faceEl.style.removeProperty("font-size");
    var px = parseFloat(getComputedStyle(faceEl).fontSize) || 250;
    var w = emWidth(faceEl.textContent || "") * px;
    if (w > FACE_MAX_W) {
      faceEl.style.fontSize = Math.floor(px * FACE_MAX_W / w) + "px";
    }
    requestAnimationFrame(function () {
      faceEl.style.removeProperty("transition");
    });
  }

  /* 大字模式：行数 × 行高加上表情和副标不能高过 800，超了就压字号。 */
  function fitHeadline() {
    headEl.style.removeProperty("font-size");
    if (document.body.className.indexOf("mode-text") < 0) return;
    var text = headEl.textContent || "";
    if (!text) return;
    var px = parseFloat(getComputedStyle(headEl).fontSize) || 96;
    var lines = Math.max(1, Math.ceil(emWidth(text) * px / HEAD_MAX_W));
    if (lines * px * 1.2 + 260 > HEAD_MAX_H) {
      headEl.style.fontSize =
        Math.max(28, Math.floor((HEAD_MAX_H - 260) / (lines * 1.2))) + "px";
    }
  }

  function render(s) {
    if (!s || typeof s !== "object") return;

    renderedState = s;
    applyShell(s);
    applyImage(s);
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
    fitFace();
    fitHeadline();
    // A paint acknowledgement opens only this display confirmation window.
    // It never grants motor authority.
    var binding = s.session_id + ":" + s.order_version + ":" + s.confirmation_id;
    if (s.presentation_pending && s.power !== false && !document.hidden && s.display_mode === "face" &&
        items.length && presentationSent !== binding) {
      presentationSent = binding;
      requestAnimationFrame(function () { requestAnimationFrame(function () {
        post("/api/event", {type: "presented", session_id: s.session_id,
          order_version: s.order_version, confirmation_id: s.confirmation_id})
          .then(function (r) { if (!r.ok) presentationSent = null; })
          .catch(function () { presentationSent = null; });
      }); });
    }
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
    "2": function () { return ["order_updated", { items: DEMO_ORDER }]; },
    "3": function () { return ["confirmed", {}]; },
    "4": function () { return ["mismatch", { reason: "把纪念品认成了宣传资料" }]; },
    "5": function () { return ["miss", { item_id: "water" }]; },
    "6": function () { return ["order_updated", { items: DEMO_FIXED }]; },
    "7": function () { return ["reset", {}]; },
    "q": function () { return ["set_text", { headline: "欢迎光临 · 知客", note: "有事您开口" }]; },
    "w": function () { return ["auto_text", {}]; },
    "e": function () { return ["set_display", { display_mode: "image" }]; },
    "r": function () { return ["set_display", { display_mode: "face" }]; },
    "p": function () { return ["set_display", { power: false }]; },
    "b": function () { return ["set_display", { brightness: 30 }]; },
    "n": function () { return ["set_display", { brightness: 88 }]; },
    "0": function () { return ["reset", {}]; },
    "Escape": function () { return ["reset", {}]; }
  };

  document.addEventListener("keydown", function (ev) {
    var maker = KEYS[ev.key];
    if (!maker) return;
    ev.preventDefault();
    var pair = maker();
    var evt = Object.assign({ type: pair[0] }, pair[1] || {});
    if (evt.type === "confirmed") {
      if (!renderedState || !renderedState.confirm_open) return;
      evt.session_id = renderedState.session_id;
      evt.order_version = renderedState.order_version;
      evt.confirmation_id = renderedState.confirmation_id;
    }
    post("/api/event", evt);
  });

  if (/[?&]keys=1/.test(location.search)) {
    document.getElementById("hint").hidden = false;
  }

  window.RobotFace = { render: render, post: post };
})();

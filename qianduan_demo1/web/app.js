/* 声音控制台演示：轮询本地服务，所有输出用 textContent 渲染。 */
(function () {
  "use strict";

  var $ = function (id) { return document.getElementById(id); };

  var PRESETS = [
    { text: "拿一瓶水", note: "明确指令：仅语音" },
    { text: "拿两瓶可乐", note: "明确品类与数量" },
    { text: "这个来两瓶", note: "视觉指代：等待视觉" },
    { text: "拿左边的一瓶雪碧", note: "空间条件：等待视觉" },
    { text: "取消", note: "取消本轮" },
    { text: "你好", note: "非任务语句" }
  ];

  var state = {
    snapshot: null,
    panelId: null,
    lastLogSeq: 0,
    polling: false,
    pendingPoll: false,
    timer: null,
    sending: false,
    toastTimer: null
  };

  var STATE_NAMES = ["ready", "waiting_vision", "clarifying", "ready",
    "cancelled", "ignored", "failed"];
  var STATE_SET = {};
  STATE_NAMES.forEach(function (name) { STATE_SET[name] = true; });

  // ---------------------------------------------------------------- 网络

  function api(path, options) {
    var init = { method: (options && options.method) || "GET", cache: "no-store" };
    if (options && options.body !== undefined) {
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(options.body);
    }
    return fetch(path, init).then(function (response) {
      return response.json().catch(function () { return null; }).then(function (data) {
        if (!response.ok) {
          var detail = (data && (data.detail || data.error)) || ("HTTP " + response.status);
          throw new Error(detail);
        }
        return data;
      });
    });
  }

  function requestPoll() {
    if (state.polling) {
      state.pendingPoll = true;
      return;
    }
    clearTimeout(state.timer);
    poll();
  }

  function poll() {
    if (state.polling) return;
    state.polling = true;
    api("/api/state?since=" + state.lastLogSeq).then(function (data) {
      applySnapshot(data);
      setConnection(true);
    }).catch(function (error) {
      setConnection(false, error.message || "请求失败");
    }).then(function () {
      state.polling = false;
      var delay = state.pendingPoll ? 0 : 700;
      state.pendingPoll = false;
      state.timer = setTimeout(poll, delay);
    });
  }

  // ---------------------------------------------------------------- 渲染

  function applySnapshot(data) {
    if (!data || data.demo !== true) return;
    if (state.panelId && data.panel_id !== state.panelId) {
      state.panelId = data.panel_id;
      state.lastLogSeq = 0;
      state.snapshot = null;
      resetLogView();
      requestPoll();
      return;
    }
    state.panelId = data.panel_id;
    state.snapshot = data;

    renderEngine(data.understanding_engine || {});
    renderVoice(data.asr || {});
    if (Array.isArray(data.logs) && data.logs.length) appendLogs(data.logs);
    if (typeof data.log_seq === "number") state.lastLogSeq = data.log_seq;
  }

  function renderEngine(engine) {
    var badge = $("engineBadge");
    if (engine.name === "visual_language_agent") {
      badge.textContent = "理解引擎：真实 Agent";
    } else {
      badge.textContent = "理解引擎：演示规则";
    }
    badge.title = engine.note || ("引擎：" + (engine.name || "unknown"));
  }

  function renderVoice(asr) {
    var listening = asr.listening === true;
    var toggle = $("listenToggle");
    toggle.classList.toggle("is-listening", listening);
    toggle.setAttribute("aria-pressed", listening ? "true" : "false");
    $("listenLabel").textContent = listening ? "停止监听" : "开始监听";
    $("asrStatus").textContent = listening ? "监听中" : "待机";
    $("asrStatus").classList.toggle("is-live", listening);
    $("asrHint").textContent = listening
      ? "模拟监听中：点击预设语句或输入文本，模拟一段 ASR 终稿。"
      : "演示版不打开麦克风；先开始监听，再发送语句。";
    $("sendUtterance").disabled = !listening || state.sending;

    var latest = asr.latest || null;
    if (!latest) {
      $("transcriptText").textContent = "尚未收到语音。";
      $("transcriptText").classList.add("is-empty");
      $("metaSource").textContent = "--";
      $("metaProvider").textContent = "--";
      $("metaTurn").textContent = "--";
      $("metaInference").textContent = "--";
      setUnderstanding(null);
      return;
    }

    var transcript = latest.transcript || {};
    var understanding = latest.understanding || null;
    $("transcriptText").textContent = transcript.text || "（空）";
    $("transcriptText").classList.remove("is-empty");
    $("metaSource").textContent = transcript.source === "external" ? "外部 ASR" : "页面模拟";
    $("metaProvider").textContent = transcript.provider || "--";
    $("metaTurn").textContent = (transcript.session_id || "--") + " / " +
      (transcript.turn_id || "--");
    if (typeof transcript.inference_s === "number") {
      $("metaInference").textContent = transcript.inference_s.toFixed(2) + " s";
    } else {
      $("metaInference").textContent = transcript.mock
        ? "未提供（模拟输入）" : "未提供";
    }
    setUnderstanding(understanding);
  }

  function setUnderstanding(understanding) {
    var chip = $("understandingState");
    var summary = $("understandingSummary");
    var raw = $("rawJson");
    if (!understanding || !understanding.state) {
      chip.textContent = "—";
      chip.className = "state-chip";
      summary.textContent = "等待一条语音。";
      summary.classList.add("is-empty");
      raw.textContent = "{}";
      return;
    }
    var name = understanding.state;
    chip.textContent = name;
    chip.className = "state-chip" + (STATE_SET[name] ? " state-" + name : "");
    summary.textContent = summarize(understanding);
    summary.classList.remove("is-empty");
    try {
      raw.textContent = JSON.stringify(understanding, null, 2);
    } catch (error) {
      raw.textContent = "无法序列化理解结果：" + error.message;
    }
  }

  function summarize(result) {
    var stateName = result.state;
    if (stateName === "ready") {
      var tasks = Array.isArray(result.tasks) ? result.tasks : [];
      var route = result.route === "visual" ? "语音＋视觉" : "仅语音";
      var lines = ["理解完成", "处理方式：" + route];
      if (!tasks.length) lines.push("本次没有识别到物品");
      tasks.forEach(function (task, index) {
        var name = task.display_name || task.item_id || "未命名物品";
        var operation = task.operation;
        var qty = task.quantity;
        if (operation === "remove_item") {
          lines.push((index + 1) + ". " + name + "：移除");
        } else if (qty === null || qty === undefined) {
          lines.push((index + 1) + ". " + name + "：数量未给出");
        } else {
          lines.push((index + 1) + ". " + name + "：数量 " + qty);
        }
      });
      return lines.join("\n");
    }
    if (stateName === "waiting_vision") {
      var waiting = ["等待视觉结果"];
      var changes = Array.isArray(result.changes) ? result.changes : [];
      changes.forEach(function (change) {
        var reference = change.reference || {};
        if (reference.item_id_hint) {
          waiting.push("已理解物品：" + reference.item_id_hint);
        }
        if (change.quantity !== undefined && change.quantity !== null) {
          waiting.push("数量：" + change.quantity);
        }
        if (reference.spatial_constraint) {
          waiting.push("位置条件：" + reference.spatial_constraint.raw_text);
        }
        var attributes = reference.visual_attributes || {};
        Object.keys(attributes).forEach(function (key) {
          waiting.push("外观条件：" + attributes[key].join("、"));
        });
      });
      waiting.push("语义提案已保留，等待同帧视觉结果；本 part 不提供视觉。");
      return waiting.join("\n");
    }
    if (stateName === "clarifying") {
      return "需要澄清\n" + (result.clarification || "请再说得具体一些。");
    }
    if (stateName === "cancelled") return "本轮已取消。";
    if (stateName === "ignored") {
      return "未检测到任务指令。\n" + (result.note || "本句已忽略。");
    }
    if (stateName === "failed") {
      return "理解失败\n" + (result.error || "未提供错误原因");
    }
    return "状态：" + stateName;
  }

  // ---------------------------------------------------------------- 日志

  var SOURCE_LABELS = { voice: "声音", system: "系统" };

  function appendLogs(logs) {
    var list = $("logList");
    var empty = list.querySelector(".log-empty");
    if (empty) empty.remove();
    var autoScroll = $("autoScroll").checked;
    logs.forEach(function (log) {
      if (!log || typeof log.seq !== "number") return;
      var row = document.createElement("div");
      row.className = "log-entry level-" + (log.level || "info");

      var time = document.createElement("span");
      time.className = "log-time";
      time.textContent = formatTime(log.at);

      var source = document.createElement("span");
      source.className = "log-source source-" + (log.source || "system");
      source.textContent = SOURCE_LABELS[log.source] || log.source || "系统";

      var message = document.createElement("span");
      message.className = "log-msg";
      message.textContent = log.message || "";

      row.append(time, source, message);
      list.appendChild(row);
    });
    while (list.children.length > 300) list.removeChild(list.firstElementChild);
    if (autoScroll) list.scrollTop = list.scrollHeight;
  }

  function resetLogView() {
    var list = $("logList");
    list.replaceChildren();
    var empty = document.createElement("p");
    empty.className = "log-empty";
    empty.textContent = "等待运行日志…";
    list.appendChild(empty);
  }

  function formatTime(epochMs) {
    var date = new Date(epochMs);
    if (isNaN(date.getTime())) return "--:--:--";
    return date.toLocaleTimeString("zh-CN", { hour12: false });
  }

  function setConnection(ok, message) {
    var el = $("connectionState");
    el.classList.toggle("is-down", !ok);
    el.textContent = ok
      ? "已连接本地演示服务（轮询 0.7s）"
      : "与本地服务断开：" + (message || "未知错误");
  }

  // ---------------------------------------------------------------- 操作

  function showToast(message, ok) {
    var toast = $("toast");
    toast.textContent = message;
    toast.classList.toggle("is-ok", ok === true);
    toast.hidden = false;
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(function () { toast.hidden = true; }, 3600);
  }

  function toggleListening() {
    var listening = !!(state.snapshot && state.snapshot.asr && state.snapshot.asr.listening);
    var path = listening ? "/api/asr/stop" : "/api/asr/start";
    api(path, { method: "POST", body: {} }).then(function () {
      showToast(listening ? "已停止监听。" : "已开始监听（模拟）。", true);
      requestPoll();
    }).catch(function (error) {
      showToast("切换监听失败：" + error.message);
    });
  }

  function sendUtterance(text) {
    if (!state.snapshot || !state.snapshot.asr || !state.snapshot.asr.listening) {
      showToast("请先打开声音监听开关。");
      return;
    }
    if (state.sending) return;
    var value = (text !== undefined ? text : $("utteranceInput").value).trim();
    if (!value) {
      showToast("请先输入模拟语音文本。");
      return;
    }
    state.sending = true;
    $("sendUtterance").disabled = true;
    api("/api/asr/ingest", { method: "POST", body: { text: value } }).then(function () {
      requestPoll();
    }).catch(function (error) {
      showToast("发送失败：" + error.message);
    }).then(function () {
      state.sending = false;
      var listening = !!(state.snapshot && state.snapshot.asr && state.snapshot.asr.listening);
      $("sendUtterance").disabled = !listening;
    });
  }

  function runDemo() {
    var text = ($("utteranceInput").value || "").trim() || "拿两瓶可乐";
    var button = $("demoRunBtn");
    button.disabled = true;
    api("/api/demo/run", { method: "POST", body: { text: text } }).then(function (data) {
      var steps = (data.demo && data.demo.steps) || [];
      var started = steps.indexOf("asr_start") !== -1;
      showToast(started
        ? "一键演示完成：已开启监听并产生一轮理解结果。"
        : "一键演示完成：已产生一轮理解结果。", true);
      requestPoll();
    }).catch(function (error) {
      showToast("一键演示失败：" + error.message);
    }).then(function () {
      button.disabled = false;
    });
  }

  function resetDemo() {
    api("/api/demo/reset", { method: "POST", body: {} }).then(function () {
      state.snapshot = null;
      state.panelId = null;
      state.lastLogSeq = 0;
      resetLogView();
      showToast("演示已复位。", true);
      requestPoll();
    }).catch(function (error) {
      showToast("复位失败：" + error.message);
    });
  }

  function clearLogs() {
    api("/api/logs/clear", { method: "POST", body: {} }).then(function () {
      state.lastLogSeq = 0;
      resetLogView();
      requestPoll();
    }).catch(function (error) {
      showToast("清空日志失败：" + error.message);
    });
  }

  // ---------------------------------------------------------------- 初始化

  function renderPresets() {
    var row = $("presetRow");
    PRESETS.forEach(function (preset) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = "preset-chip";
      button.textContent = preset.text;
      button.title = preset.note;
      button.addEventListener("click", function () {
        $("utteranceInput").value = preset.text;
        if (state.snapshot && state.snapshot.asr && state.snapshot.asr.listening) {
          sendUtterance(preset.text);
        } else {
          showToast("已填入语句，请先打开声音监听开关。");
        }
      });
      row.appendChild(button);
    });
  }

  function bind() {
    $("listenToggle").addEventListener("click", toggleListening);
    $("sendUtterance").addEventListener("click", function () { sendUtterance(); });
    $("utteranceInput").addEventListener("keydown", function (event) {
      if (event.key === "Enter") sendUtterance();
    });
    $("demoRunBtn").addEventListener("click", runDemo);
    $("resetBtn").addEventListener("click", resetDemo);
    $("clearLogs").addEventListener("click", clearLogs);
  }

  function tickClock() {
    $("clock").textContent = new Date().toLocaleTimeString("zh-CN", { hour12: false });
  }

  renderPresets();
  bind();
  tickClock();
  setInterval(tickClock, 1000);
  poll();
})();

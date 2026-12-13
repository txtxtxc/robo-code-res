(() => {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
  const pad = (value) => String(value).padStart(2, "0");

  const VOICE_PORT = "8791";
  const VOICE_BASE = window.location.port === VOICE_PORT
    ? window.location.origin
    : `http://127.0.0.1:${VOICE_PORT}`;

  const el = {
    clock: $("#clock"),
    dateLabel: $("#dateLabel"),
    statusVision: $("#statusVision"),
    statusDisplay: $("#statusDisplay"),
    statusVoice: $("#statusVoice"),

    cameraBtn: $("#cameraBtn"),
    cameraBtnLabel: $("#cameraBtnLabel"),
    cameraStage: $("#cameraStage"),
    simFeed: $("#simFeed"),
    cameraVideo: $("#cameraVideo"),
    robotCameraFeed: $("#robotCameraFeed"),
    wristLeftImage: $("#wristLeftImage"),
    wristLeftState: $("#wristLeftState"),
    wristRightImage: $("#wristRightImage"),
    wristRightState: $("#wristRightState"),
    feedTag: $("#feedTag"),
    feedTagLabel: $("#feedTagLabel"),
    camTime: $("#camTime"),
    camResolution: $("#camResolution"),
    telemetryResolution: $("#telemetryResolution"),
    telemetryPipeline: $("#telemetryPipeline"),
    captureFlash: $("#captureFlash"),
    captureBtn: $("#captureBtn"),
    captureCountLabel: $("#captureCountLabel"),
    gallery: $("#gallery"),
    telemetrySource: $("#telemetrySource"),

    screen: $("#robotScreen"),
    screenModeMeta: $("#screenModeMeta"),
    brightnessVeil: $("#brightnessVeil"),
    screenOff: $("#screenOff"),
    syncLabel: $("#syncLabel"),
    modeTabs: $$(".mode-tab"),
    modePanels: $$(".mode-panel"),
    faceButtons: $$(".preset-grid .preset-btn"),
    messageInput: $("#messageInput"),
    sendTextBtn: $("#sendTextBtn"),
    releaseTextBtn: $("#releaseTextBtn"),
    phraseChips: $$(".phrase-chip"),
    uploadZone: $("#uploadZone"),
    imageInput: $("#imageInput"),
    uploadPreview: $("#uploadPreview"),
    uploadTitle: $("#uploadTitle"),
    uploadHint: $("#uploadHint"),
    clearImageBtn: $("#clearImageBtn"),
    brightness: $("#brightness"),
    brightnessValue: $("#brightnessValue"),
    swatches: $$(".swatch"),
    powerSwitch: $("#powerSwitch"),

    fsEndpoint: $("#fsEndpoint"),
    fsConnectBtn: $("#fsConnectBtn"),
    fsPill: $("#fsPill"),
    fsPillLabel: $("#fsPillLabel"),
    fsMirrorState: $("#fsMirrorState"),
    fsFace: $("#fsFace"),
    fsHeadline: $("#fsHeadline"),
    fsItems: $("#fsItems"),
    fsNote: $("#fsNote"),
    fsPoster: $("#fsPoster"),
    fsFaceMode: $("#fsFaceMode"),
    fsTextMode: $("#fsTextMode"),
    fsFaceInput: $("#fsFaceInput"),
    fsFaceSend: $("#fsFaceSend"),
    fsFaceAuto: $("#fsFaceAuto"),
    fsOrderRows: $("#fsOrderRows"),
    fsOrderAdd: $("#fsOrderAdd"),
    fsOrderPush: $("#fsOrderPush"),
    fsStateButtons: $$("[data-fs-event]"),

    listenCard: $("#listenCard"),
    listenSwitch: $("#listenSwitch"),
    micButton: $("#micButton"),
    listenState: $("#listenState"),
    listenHint: $("#listenHint"),
    voicePill: $("#voicePill"),
    voicePillLabel: $("#voicePillLabel"),
    waveform: $("#waveform"),
    listenTimer: $("#listenTimer"),
    listenSource: $("#listenSource"),
    outputCard: $("#outputCard"),
    outputTime: $("#outputTime"),
    transcript: $("#transcript"),
    nluState: $("#nluState"),
    nluRoute: $("#nluRoute"),
    nluEngine: $("#nluEngine"),
    entityRow: $("#entityRow"),
    responseRow: $("#responseRow"),
    responseText: $("#responseText"),
    historyList: $("#historyList"),
    clearHistoryBtn: $("#clearHistoryBtn"),
    simForm: $("#simForm"),
    simInput: $("#simInput"),

    logBody: $("#logBody"),
    clearLogBtn: $("#clearLogBtn"),
    logFilters: $$(".log-filters button"),
    uptime: $("#uptime"),

    toastStack: $("#toastStack"),
  };

  const state = {
    startedAt: Date.now(),
    camera: {
      stream: null,
      source: "demo",
      captures: [],
      nextCaptureId: 1,
      robotFrame: null,
      robotFrameKey: "",
      robotStale: false,
      robotAgeS: 0,
      browserResolution: "",
      serviceStatus: "",
      wrist: {
        left: { frameId: "", failedId: "", ageS: 0, stale: false, attached: false },
        right: { frameId: "", failedId: "", ageS: 0, stale: false, attached: false },
      },
    },
    screen: {
      mode: "face",
      face: "idle",
      accent: "mint",
      brightness: 88,
      power: true,
      text: "",
      image: null,
    },
    asr: {
      listening: false,
      since: null,
      analyzing: false,
      history: [],
    },
    voice: {
      base: VOICE_BASE,
      online: false,
      initialized: false,
      since: 0,
      polling: false,
      timer: null,
      service: null,
      bootId: "",
      latestKey: "",
      historyKey: "",
      failures: 0,
      pendingTarget: null,
      injecting: false,
      waveActive: false,
      offlineLogged: false,
      lastToastAt: 0,
      ownsSession: false,
      connecting: true,
    },
  };

  /* 屏上表情是一段字，不是枚举：预设按钮直接把字符串下发给前台屏 */
  const FACE_LABELS = {
    "-_-": "待机",
    "(*^ω^*)": "开心",
    "(≧∇≦)": "专注",
    "(＾ω＾)": "说话",
    "O_o": "疑惑",
    "(-.-)zzZ": "睡眠",
  };

  const ACCENT_LABELS = {
    plain: "纯白",
    mint: "薄荷绿",
    amber: "琥珀色",
    ice: "冰川蓝",
  };

  const MODE_LABELS = { face: "FACE", text: "TEXT", image: "IMAGE" };

  const FS_IMAGE_TYPES = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/svg+xml": "svg",
  };
  const FS_IMAGE_MAX = 4 * 1024 * 1024;

  const WEEKDAYS = ["日", "一", "二", "三", "四", "五", "六"];

  function formatClock(date = new Date()) {
    return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
  }

  function formatDate(date = new Date()) {
    return `${date.getFullYear()}.${pad(date.getMonth() + 1)}.${pad(date.getDate())} · 周${WEEKDAYS[date.getDay()]}`;
  }

  function formatDuration(ms) {
    const total = Math.max(0, Math.floor(ms / 1000));
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const seconds = total % 60;
    return `${pad(hours)}:${pad(minutes)}:${pad(seconds)}`;
  }

  function formatShortDuration(ms) {
    const total = Math.max(0, Math.floor(ms / 1000));
    return `${pad(Math.floor(total / 60))}:${pad(total % 60)}`;
  }

  function shorten(text, limit) {
    return text.length > limit ? `${text.slice(0, limit)}…` : text;
  }

  let logFilter = "ALL";
  let logStickToBottom = true;

  function addLog(source, message, level = "info") {
    const stick = logStickToBottom;
    const row = document.createElement("div");
    row.className = "log-row";
    row.dataset.source = source;
    if (level === "success") row.classList.add("is-success");
    if (level === "warn") row.classList.add("is-warn");
    if (level === "error") row.classList.add("is-error");
    row.hidden = logFilter !== "ALL" && logFilter !== source;

    const time = document.createElement("span");
    time.className = "log-time";
    time.textContent = formatClock();

    const tag = document.createElement("span");
    tag.className = "log-tag";
    tag.textContent = source;

    const msg = document.createElement("span");
    msg.className = "log-msg";
    msg.textContent = message;

    row.append(time, tag, msg);
    el.logBody.append(row);

    while (el.logBody.children.length > 120) {
      el.logBody.firstElementChild.remove();
    }

    if (stick) {
      el.logBody.scrollTop = el.logBody.scrollHeight;
    }
  }

  function toast(message, tone = "info") {
    const node = document.createElement("div");
    node.className = `toast${tone === "warn" ? " is-warn" : ""}`;
    node.textContent = message;
    el.toastStack.append(node);

    while (el.toastStack.children.length > 3) {
      el.toastStack.firstElementChild.remove();
    }

    window.setTimeout(() => {
      node.classList.add("is-leaving");
      window.setTimeout(() => node.remove(), 240);
    }, 2600);
  }

  function tick() {
    const now = new Date();
    el.clock.textContent = formatClock(now);
    el.dateLabel.textContent = formatDate(now);
    el.camTime.textContent = formatClock(now);
    el.uptime.textContent = formatDuration(Date.now() - state.startedAt);

    if (state.asr.listening && state.asr.since) {
      el.listenTimer.textContent = formatShortDuration(now.getTime() - state.asr.since);
    }
  }

  /* ── Simulated camera feed ─────────────────────────────── */

  const feedCanvas = el.simFeed;
  const feedCtx = feedCanvas.getContext("2d");
  const FEED_WIDTH = 1280;
  const FEED_HEIGHT = 720;
  const HORIZON = 425;

  function makeRng(seed) {
    let value = seed >>> 0;
    return () => {
      value = (value * 1664525 + 1013904223) >>> 0;
      return value / 4294967296;
    };
  }

  const sceneRandom = makeRng(20261212);
  const skyline = [];
  const sceneDust = [];
  const sceneNoise = [];

  (function buildScene() {
    let x = -24;
    while (x < FEED_WIDTH + 30) {
      const width = 52 + sceneRandom() * 112;
      const height = 74 + sceneRandom() * 228;
      const base = HORIZON + 22;
      const building = {
        x,
        y: base - height,
        width,
        height,
        shade: 0.35 + sceneRandom() * 0.65,
        antenna: sceneRandom() > 0.7,
        windows: [],
      };

      const cols = Math.max(2, Math.floor(width / 24));
      const rows = Math.max(2, Math.floor(height / 28));
      const stepX = (width - 18) / cols;
      const stepY = (height - 20) / rows;

      for (let col = 0; col < cols; col += 1) {
        for (let row = 0; row < rows; row += 1) {
          if (sceneRandom() > 0.56) {
            building.windows.push({
              x: x + 9 + col * stepX,
              y: building.y + 10 + row * stepY,
              w: 2 + sceneRandom() * 3,
              h: 2.5 + sceneRandom() * 3.5,
              warm: sceneRandom() > 0.32,
              phase: sceneRandom() * Math.PI * 2,
              speed: 0.4 + sceneRandom() * 1.5,
            });
          }
        }
      }

      skyline.push(building);
      x += width + 7 + sceneRandom() * 22;
    }

    for (let i = 0; i < 75; i += 1) {
      sceneDust.push({
        x: sceneRandom() * FEED_WIDTH,
        y: 28 + sceneRandom() * (HORIZON - 80),
        r: 0.5 + sceneRandom() * 1.2,
        phase: sceneRandom() * Math.PI * 2,
      });
    }

    for (let i = 0; i < 70; i += 1) {
      sceneNoise.push({
        x: sceneRandom() * FEED_WIDTH,
        y: sceneRandom() * FEED_HEIGHT,
        phase: sceneRandom() * Math.PI * 2,
      });
    }
  })();

  function drawScene(time) {
    const ctx = feedCtx;
    const w = FEED_WIDTH;
    const h = FEED_HEIGHT;

    const sky = ctx.createLinearGradient(0, 0, 0, HORIZON + 20);
    sky.addColorStop(0, "#02090d");
    sky.addColorStop(0.55, "#06191d");
    sky.addColorStop(1, "#0b302d");
    ctx.fillStyle = sky;
    ctx.fillRect(0, 0, w, h);

    const horizonGlow = ctx.createRadialGradient(w * 0.52, HORIZON, 8, w * 0.52, HORIZON, w * 0.56);
    horizonGlow.addColorStop(0, "rgba(62, 194, 150, 0.22)");
    horizonGlow.addColorStop(0.45, "rgba(31, 117, 102, 0.08)");
    horizonGlow.addColorStop(1, "rgba(4, 15, 14, 0)");
    ctx.fillStyle = horizonGlow;
    ctx.fillRect(0, 0, w, HORIZON + 90);

    for (let i = 0; i < sceneDust.length; i += 1) {
      const dot = sceneDust[i];
      const alpha = 0.035 + Math.max(0, Math.sin(time * 0.7 + dot.phase)) * 0.09;
      ctx.fillStyle = `rgba(169, 255, 220, ${alpha})`;
      ctx.fillRect(dot.x, dot.y, dot.r, dot.r);
    }

    for (const building of skyline) {
      const shade = Math.round(6 + building.shade * 9);
      ctx.fillStyle = `rgb(${4 + Math.round(building.shade * 3)}, ${16 + shade}, ${16 + shade - 2})`;
      ctx.fillRect(building.x, building.y, building.width, building.height + 22);
      ctx.fillStyle = "rgba(153, 255, 216, 0.055)";
      ctx.fillRect(building.x, building.y, building.width, 1);

      if (building.antenna) {
        ctx.strokeStyle = "rgba(135, 214, 188, 0.19)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(building.x + building.width * 0.66, building.y);
        ctx.lineTo(building.x + building.width * 0.66, building.y - 16);
        ctx.stroke();
        const blink = Math.max(0, Math.sin(time * 1.7 + building.x)) > 0.72;
        if (blink) {
          ctx.fillStyle = "rgba(255, 196, 118, 0.8)";
          ctx.fillRect(building.x + building.width * 0.66 - 1, building.y - 17, 2, 2);
        }
      }

      for (const win of building.windows) {
        const pulse = 0.58 + Math.sin(time * win.speed + win.phase) * 0.42;
        if (pulse < 0.28) continue;
        ctx.fillStyle = win.warm
          ? `rgba(255, 203, 133, ${0.07 + pulse * 0.23})`
          : `rgba(142, 242, 207, ${0.05 + pulse * 0.17})`;
        ctx.fillRect(win.x, win.y, win.w, win.h);
      }
    }

    const ground = ctx.createLinearGradient(0, HORIZON, 0, h);
    ground.addColorStop(0, "#0a2723");
    ground.addColorStop(0.24, "#061713");
    ground.addColorStop(1, "#020a08");
    ctx.fillStyle = ground;
    ctx.fillRect(0, HORIZON, w, h - HORIZON);

    const fog = ctx.createLinearGradient(0, HORIZON - 34, 0, HORIZON + 76);
    fog.addColorStop(0, "rgba(27, 92, 76, 0)");
    fog.addColorStop(0.46, "rgba(29, 105, 89, 0.2)");
    fog.addColorStop(1, "rgba(10, 33, 29, 0)");
    ctx.fillStyle = fog;
    ctx.fillRect(0, HORIZON - 34, w, 114);

    ctx.lineWidth = 1;
    for (let i = -8; i <= 8; i += 1) {
      ctx.strokeStyle = i === 0 ? "rgba(128, 255, 205, 0.12)" : "rgba(115, 226, 188, 0.055)";
      ctx.beginPath();
      ctx.moveTo(w / 2, HORIZON);
      ctx.lineTo(w / 2 + i * 132, h);
      ctx.stroke();
    }

    for (let i = 0; i < 11; i += 1) {
      const progress = (i / 11 + time * 0.016) % 1;
      const y = HORIZON + Math.pow(progress, 2.25) * (h - HORIZON);
      ctx.strokeStyle = `rgba(118, 237, 190, ${0.015 + progress * 0.075})`;
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(w, y);
      ctx.stroke();
    }

    for (let i = 0; i < 7; i += 1) {
      const progress = (i / 7 + time * 0.08) % 1;
      const y = HORIZON + Math.pow(progress, 2.1) * (h - HORIZON);
      const dash = 8 + progress * 52;
      ctx.fillStyle = `rgba(169, 255, 208, ${0.04 + progress * 0.1})`;
      ctx.fillRect(w / 2 - dash / 2, y, dash, 1.5);
    }

    const carX = ((time * 66) % (w + 360)) - 180;
    const carY = HORIZON + 52;
    const headlight = ctx.createRadialGradient(carX, carY, 0, carX, carY, 92);
    headlight.addColorStop(0, "rgba(255, 196, 122, 0.34)");
    headlight.addColorStop(0.4, "rgba(255, 172, 84, 0.09)");
    headlight.addColorStop(1, "rgba(255, 172, 84, 0)");
    ctx.fillStyle = headlight;
    ctx.fillRect(carX - 100, carY - 40, 200, 80);
    ctx.fillStyle = "rgba(255, 229, 182, 0.75)";
    ctx.fillRect(carX - 12, carY, 2, 1.5);
    ctx.fillRect(carX + 10, carY, 2, 1.5);

    const droneX = 900 + Math.sin(time * 0.18) * 72;
    const droneY = 148 + Math.sin(time * 0.72) * 7;
    ctx.strokeStyle = "rgba(180, 255, 226, 0.38)";
    ctx.lineWidth = 1.3;
    ctx.beginPath();
    ctx.moveTo(droneX - 17, droneY - 5);
    ctx.lineTo(droneX - 7, droneY + 2);
    ctx.moveTo(droneX + 17, droneY - 5);
    ctx.lineTo(droneX + 7, droneY + 2);
    ctx.moveTo(droneX - 7, droneY + 2);
    ctx.lineTo(droneX + 7, droneY + 2);
    ctx.stroke();
    ctx.fillStyle = "rgba(169, 255, 208, 0.42)";
    ctx.fillRect(droneX - 2, droneY + 4, 4, 2);
    if (Math.sin(time * 4.2) > 0.1) {
      ctx.fillStyle = "rgba(255, 108, 92, 0.9)";
      ctx.fillRect(droneX - 1, droneY + 1, 2, 2);
    }

    for (const speck of sceneNoise) {
      const alpha = 0.012 + Math.max(0, Math.sin(time * 2.3 + speck.phase)) * 0.02;
      ctx.fillStyle = `rgba(223, 255, 241, ${alpha})`;
      ctx.fillRect(speck.x, speck.y, 1, 1);
    }

    const vignette = ctx.createRadialGradient(w / 2, h / 2, h * 0.18, w / 2, h / 2, w * 0.66);
    vignette.addColorStop(0, "rgba(0, 0, 0, 0)");
    vignette.addColorStop(1, "rgba(0, 5, 3, 0.36)");
    ctx.fillStyle = vignette;
    ctx.fillRect(0, 0, w, h);
  }

  let lastFeedFrame = 0;

  function animateFeed(timestamp) {
    window.requestAnimationFrame(animateFeed);
    if (document.hidden || state.camera.stream || state.camera.robotFrame) return;
    if (timestamp - lastFeedFrame < 1000 / 30) return;
    lastFeedFrame = timestamp;
    drawScene(timestamp / 1000);
  }

  window.requestAnimationFrame(animateFeed);
  drawScene(0);

  /* ── Runtime clock ─────────────────────────────────────── */

  window.setInterval(tick, 1000);
  tick();

  /* ── Camera ────────────────────────────────────────────── */

  function setVisionStatus(mode) {
    const strong = $("strong", el.statusVision);
    const dot = $(".status-dot", el.statusVision);
    if (!strong || !dot) return;
    const robot = mode === "robot" || mode === "robot-stale";
    strong.textContent = mode === "browser" ? "CAM 01"
      : mode === "robot" ? "CAM-HEAD"
        : mode === "robot-stale" ? "CAM-HEAD 旧帧" : "演示画面";
    dot.className = `status-dot ${mode === "browser" || mode === "robot" ? "is-live" : "is-demo"}`;
    if (robot) strong.title = "prime-lite MCP 头相机";
    else strong.removeAttribute("title");
  }

  function cameraFrameUrl(frameId) {
    return `${VOICE_BASE}/api/camera/frame?frame_id=${encodeURIComponent(frameId)}`;
  }

  function updateCameraUI() {
    const live = Boolean(state.camera.stream);
    const robot = !live && Boolean(state.camera.robotFrame);
    const fresh = robot && !state.camera.robotStale;
    el.cameraVideo.hidden = !live;
    el.robotCameraFeed.hidden = !robot;
    el.simFeed.classList.toggle("is-hidden", live || robot);
    el.feedTag.classList.toggle("is-live", live || fresh);
    el.feedTag.classList.toggle("is-demo", !live && !fresh);
    el.feedTagLabel.textContent = live ? "LIVE CAMERA"
      : robot ? (fresh ? "HEAD CAM · MCP" : `HEAD CAM · ${Math.round(state.camera.robotAgeS)}s 旧帧`)
        : "SIMULATED FEED";
    el.cameraBtnLabel.textContent = live ? "断开相机" : "接入相机";
    el.telemetrySource.textContent = live ? "实时相机"
      : robot ? (fresh ? "机器头相机" : "机器头相机 · 旧帧") : "模拟画面";

    const resolution = live ? (state.camera.browserResolution || "1280 × 720")
      : robot ? `${state.camera.robotFrame.width} × ${state.camera.robotFrame.height}`
        : "1280 × 720";
    el.camResolution.textContent = resolution;
    el.telemetryResolution.textContent = resolution;

    const pipeline = live || (robot && fresh) ? "READY"
      : robot ? "STALE"
        : state.camera.serviceStatus === "error" ? "ERROR" : "READY";
    el.telemetryPipeline.textContent = pipeline;
    el.telemetryPipeline.classList.toggle("is-good", pipeline === "READY");
    el.telemetryPipeline.classList.toggle("is-warn", pipeline !== "READY");

    setVisionStatus(live ? "browser" : robot ? (fresh ? "robot" : "robot-stale") : null);
  }

  async function toggleCamera() {
    if (state.camera.stream) {
      stopCamera();
      return;
    }

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      addLog("VISION", "当前环境不支持相机访问 · 继续使用模拟画面", "warn");
      toast("当前环境不支持相机访问", "warn");
      return;
    }

    el.cameraBtn.disabled = true;
    el.cameraBtn.setAttribute("aria-busy", "true");

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: {
          width: { ideal: 1280 },
          height: { ideal: 720 },
          facingMode: "environment",
        },
      });

      state.camera.stream = stream;
      state.camera.source = "camera";
      el.cameraVideo.srcObject = stream;
      await el.cameraVideo.play().catch(() => {});

      const track = stream.getVideoTracks()[0];
      const settings = track ? track.getSettings() : {};
      state.camera.browserResolution = settings.width && settings.height
        ? `${settings.width} × ${settings.height}` : "";

      updateCameraUI();
      addLog("VISION", `相机已接入 · ${settings.width || 1280}×${settings.height || 720} · 实时画面`, "success");
      toast("相机已接入，正在使用实时画面");
    } catch (error) {
      let reason = "无法访问相机";
      if (error.name === "NotAllowedError" || error.name === "SecurityError") reason = "相机权限被拒绝";
      if (error.name === "NotFoundError" || error.name === "OverconstrainedError") reason = "未找到可用相机";
      addLog("VISION", `相机接入失败 · ${reason} · 继续使用模拟画面`, "warn");
      toast(`${reason}，继续使用模拟画面`, "warn");
    } finally {
      el.cameraBtn.disabled = false;
      el.cameraBtn.removeAttribute("aria-busy");
    }
  }

  function stopCamera() {
    if (state.camera.stream) {
      state.camera.stream.getTracks().forEach((track) => track.stop());
    }
    state.camera.stream = null;
    state.camera.source = "demo";
    state.camera.browserResolution = "";
    el.cameraVideo.srcObject = null;
    el.cameraVideo.hidden = true;
    updateCameraUI();
    addLog("VISION", "相机已断开 · 切换回模拟画面");
    toast("相机已断开");
  }

  function drawVideoCover(ctx, video, targetWidth, targetHeight) {
    const sourceWidth = video.videoWidth || video.naturalWidth || 1280;
    const sourceHeight = video.videoHeight || video.naturalHeight || 720;
    const scale = Math.max(targetWidth / sourceWidth, targetHeight / sourceHeight);
    const drawWidth = sourceWidth * scale;
    const drawHeight = sourceHeight * scale;
    ctx.fillStyle = "#030a08";
    ctx.fillRect(0, 0, targetWidth, targetHeight);
    ctx.drawImage(video, (targetWidth - drawWidth) / 2, (targetHeight - drawHeight) / 2, drawWidth, drawHeight);
  }

  function captureFrame({ origin = "user" } = {}) {
    let dataUrl = "";

    try {
      if (state.camera.stream && el.cameraVideo.readyState >= 2) {
        const buffer = document.createElement("canvas");
        buffer.width = 1280;
        buffer.height = 720;
        const ctx = buffer.getContext("2d");
        drawVideoCover(ctx, el.cameraVideo, buffer.width, buffer.height);
        dataUrl = buffer.toDataURL("image/jpeg", 0.9);
      } else if (state.camera.robotFrame && el.robotCameraFeed.complete
        && el.robotCameraFeed.naturalWidth > 0) {
        const buffer = document.createElement("canvas");
        buffer.width = 1280;
        buffer.height = 720;
        const ctx = buffer.getContext("2d");
        drawVideoCover(ctx, el.robotCameraFeed, buffer.width, buffer.height);
        dataUrl = buffer.toDataURL("image/jpeg", 0.9);
      } else {
        dataUrl = el.simFeed.toDataURL("image/jpeg", 0.9);
      }
    } catch (error) {
      addLog("VISION", `采集失败 · ${error.message}`, "error");
      toast("画面采集失败", "warn");
      return;
    }

    const now = new Date();
    const capture = {
      id: state.camera.nextCaptureId,
      dataUrl,
      time: now,
      timeLabel: formatClock(now),
      source: state.camera.stream ? "CAM-01"
        : state.camera.robotFrame ? "CAM-HEAD" : "SIM-01",
    };
    state.camera.nextCaptureId += 1;
    state.camera.captures.unshift(capture);
    if (state.camera.captures.length > 8) state.camera.captures.pop();

    renderGallery();
    el.captureCountLabel.textContent = `已采集 ${state.camera.captures.length} 张`;

    el.captureFlash.classList.remove("is-flashing");
    void el.captureFlash.offsetWidth;
    el.captureFlash.classList.add("is-flashing");

    const originLabel = capture.source === "CAM-01" ? "实时画面"
      : capture.source === "CAM-HEAD" ? "机器头相机" : "模拟画面";
    addLog(
      "VISION",
      `采集完成 · ${originLabel} · 1280×720 · JPEG`,
      "success"
    );

    if (origin === "voice") {
      toast("语音联动 · 已采集一帧画面");
    } else {
      toast("画面已采集并加入列表");
    }
  }

  function renderGallery() {
    el.gallery.replaceChildren();

    if (!state.camera.captures.length) {
      const empty = document.createElement("div");
      empty.className = "gallery-empty";
      const icon = document.createElement("span");
      icon.className = "empty-icon";
      icon.setAttribute("aria-hidden", "true");
      empty.append(icon, "还没有采集画面");
      el.gallery.append(empty);
      return;
    }

    const fragment = document.createDocumentFragment();
    for (const capture of state.camera.captures) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "thumb";
      button.dataset.capture = String(capture.id);
      button.title = `点击投屏 · ${capture.timeLabel}`;
      button.setAttribute("aria-label", `将 ${capture.timeLabel} 的采集画面投屏`);

      const image = document.createElement("img");
      image.src = capture.dataUrl;
      image.alt = `采集画面 ${capture.timeLabel}`;

      const time = document.createElement("span");
      time.className = "thumb-time";
      time.textContent = capture.timeLabel;

      button.append(image, time);
      fragment.append(button);
    }

    el.gallery.append(fragment);
  }

  /* ── Display control ─────────────────────────────────────
     这块面板只「下发意图」：写成功以前台屏回推的快照为准，
     控件位置在 renderFrontScreen 里被快照校正，不做本地假状态。 */

  function markScreenSynced() {
    el.syncLabel.textContent = `已同步 ${formatClock()}`;
  }

  function updateScreenMeta() {
    const snap = fs.snapshot;
    if (!snap) {
      el.screenModeMeta.textContent = "OFFLINE";
      return;
    }
    const mode = MODE_LABELS[snap.display_mode] || "FACE";
    let tail;
    if (snap.display_mode === "image") {
      tail = `V${snap.image_version}`;
    } else if (snap.display_mode === "text") {
      tail = (snap.text_mode || "").toUpperCase();
    } else {
      tail = (FS_STATE_LABELS[snap.state] || snap.state).toUpperCase();
    }
    el.screenModeMeta.textContent = `${mode} / ${tail}`;
  }

  /* 只切总控台里看哪一栏，不写屏；写屏走 setScreenMode */
  function showModePanel(mode) {
    state.screen.mode = mode;
    el.screen.dataset.mode = mode;
    for (const tab of el.modeTabs) {
      tab.setAttribute("aria-pressed", String(tab.dataset.mode === mode));
    }
    for (const panel of el.modePanels) {
      panel.hidden = panel.dataset.panel !== mode;
    }
    updateScreenMeta();
  }

  function ok(out) {
    return out && out.status < 400;
  }

  async function setScreenMode(mode, { silent = false } = {}) {
    showModePanel(mode);
    if (mode === "image" && !fs.snapshot?.has_image) {
      addLog("DISPLAY", "切整屏图已取消 · 屏上还没有图片", "warn");
      toast("先上传一张图片", "warn");
      return;
    }
    if (mode !== "image" && !fs.snapshot?.power) {
      await setPower(true, { silent: true });
    }
    const out = await fsSend("/api/display", { display_mode: mode });
    if (ok(out) && !silent) {
      addLog("DISPLAY", `屏面已切到 ${MODE_LABELS[mode]}`, "success");
    }
  }

  function markFaceActive(face) {
    state.screen.face = face;
    for (const button of el.faceButtons) {
      button.classList.toggle("is-active", button.dataset.face === face);
    }
  }

  async function applyFace(face, { fromVoice = false } = {}) {
    if (!FACE_LABELS[face]) {
      addLog("DISPLAY", "表情未下发 · 不在预设里", "warn");
      return;
    }
    if (fs.snapshot?.display_mode !== "face") {
      await fsSend("/api/display", { display_mode: "face" });
    }
    if (fromVoice && fs.snapshot && !fs.snapshot.power) {
      await setPower(true);
    }
    showModePanel("face");
    markFaceActive(face);
    const out = await fsSend("/api/expression", { expression: face });
    if (ok(out)) {
      markScreenSynced();
      addLog("DISPLAY", `表情下发 · ${FACE_LABELS[face]} ${face}${fromVoice ? " · 来自语音指令" : ""}`, "success");
    }
  }

  async function releaseFace() {
    const out = await fsSend("/api/expression", { auto: true });
    if (ok(out)) {
      addLog("DISPLAY", "表情已交还状态推导", "success");
      toast("表情已交还给状态机");
    }
  }

  async function applyText(rawText, { fromVoice = false } = {}) {
    const text = String(rawText || "").trim();
    if (!text) {
      addLog("DISPLAY", "文字下发已取消 · 内容为空", "warn");
      if (!fromVoice) {
        el.messageInput.focus();
        toast("请先输入要显示的文字", "warn");
      }
      return;
    }
    if (fs.snapshot?.display_mode !== "text") {
      await fsSend("/api/display", { display_mode: "text" });
    }
    if (fromVoice && fs.snapshot && !fs.snapshot.power) {
      await setPower(true);
    }
    showModePanel("text");
    state.screen.text = text;
    el.messageInput.value = text;
    const out = await fsSend("/api/text", { headline: text });
    if (ok(out)) {
      markScreenSynced();
      addLog("DISPLAY", `文字已接管 · 「${shorten(text, 24)}」${fromVoice ? " · 来自语音指令" : ""}`, "success");
      if (!fromVoice) toast("文字已写到前台屏");
    }
  }

  /* 与「表情交还推导」对称：文字接管后状态机的台词只留草稿，交还才落屏 */
  async function releaseText() {
    const out = await fsSend("/api/text", { auto: true });
    if (!ok(out)) return;
    await fsSend("/api/display", { display_mode: "face" });
    showModePanel("face");
    addLog("DISPLAY", "文字已交还状态推导", "success");
    toast("文字已交还给状态机");
  }

  function paintUploadPreview(source, label, origin) {
    const url = typeof source === "string" ? source : URL.createObjectURL(source);
    el.uploadPreview.src = url;
    el.uploadPreview.hidden = false;
    el.uploadTitle.textContent = origin === "upload" ? shorten(label, 24) : `采集画面 · ${label}`;
    el.uploadHint.textContent = "点击更换图片，或将新图片拖入此处";
  }

  async function sendImageToScreen(source, label, { origin = "capture" } = {}) {
    let blob = source;
    if (typeof source === "string") {
      try {
        blob = await (await fetch(source)).blob();
      } catch (error) {
        addLog("DISPLAY", "图像转换失败 · 无法读取画面", "error");
        return;
      }
    }
    if (!FS_IMAGE_TYPES[blob.type]) {
      addLog("DISPLAY", `图像被拒 · 屏显服务不收 ${blob.type || "未知类型"}`, "warn");
      toast("图片类型不受支持", "warn");
      return;
    }
    if (blob.size > FS_IMAGE_MAX) {
      addLog("DISPLAY", `图像被拒 · ${(blob.size / 1048576).toFixed(1)}MB 超过 4MB`, "warn");
      toast("图片不能超过 4MB", "warn");
      return;
    }

    showModePanel("image");
    state.screen.image = blob;
    paintUploadPreview(source, label, origin);

    let resp;
    try {
      resp = await fetch(fsUrl("/api/image"), {
        method: "POST",
        headers: { "Content-Type": blob.type },
        body: blob,
      });
    } catch (error) {
      fsSetStatus("warn", "重连中");
      addLog("DISPLAY", `前台屏接口不可达 · ${fs.base}`, "error");
      return;
    }
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      addLog("DISPLAY", `图像被拒 · ${data.error || resp.status}`, "warn");
      toast(`屏幕未接受：${data.error || resp.status}`, "warn");
      return;
    }
    if (data.state) {
      renderFrontScreen(data.state);
    }
    /* 图片落屏不等于切屏面：整屏图模式要单独下发，否则前台还停在表情页 */
    if (data.state?.display_mode !== "image") {
      await fsSend("/api/display", { display_mode: "image" });
    }
    markScreenSynced();
    addLog("DISPLAY", `图像已投屏 · ${shorten(label, 24)} · ${(blob.size / 1024).toFixed(0)}KB`, "success");
    toast("图片已上屏");
  }

  async function clearScreenImage() {
    const out = await fsSend("/api/image/clear", {});
    if (ok(out)) {
      showModePanel("face");
      addLog("DISPLAY", "整屏图已撤下", "success");
    }
  }

  let brightnessTimer = null;

  function setBrightness(value, { commit = false, fromVoice = false } = {}) {
    const brightness = clamp(Math.round(Number(value) || 0), 10, 100);
    state.screen.brightness = brightness;

    el.brightness.value = String(brightness);
    el.brightnessValue.textContent = `${brightness}%`;
    el.brightness.style.setProperty("--range-fill", `${brightness}%`);
    el.brightnessVeil.style.opacity = String(((100 - brightness) / 100) * 0.88);

    if (!commit) return;
    markScreenSynced();
    addLog("DISPLAY", `屏幕亮度调整至 ${brightness}%${fromVoice ? " · 来自语音指令" : ""}`);
    window.clearTimeout(brightnessTimer);
    brightnessTimer = window.setTimeout(() => {
      fsSend("/api/display", { brightness });
    }, 120);
  }

  async function setPower(on, { commit = true, silent = false } = {}) {
    const powered = Boolean(on);
    if (commit) {
      const out = await fsSend("/api/display", { power: powered });
      if (!ok(out) && !silent) return;
    }
    state.screen.power = powered;
    el.screen.classList.toggle("is-off", !powered);
    el.powerSwitch.setAttribute("aria-checked", String(powered));

    const strong = $("strong", el.statusDisplay);
    const dot = $(".status-dot", el.statusDisplay);
    if (strong) strong.textContent = powered ? "在线" : "已关闭";
    if (dot) dot.className = `status-dot ${powered ? "is-live" : ""}`;

    if (commit && !silent) {
      markScreenSynced();
      addLog("DISPLAY", powered ? "显示屏已点亮" : "显示屏已关闭", powered ? "success" : "warn");
    }
  }

  async function setAccent(accent, { commit = true } = {}) {
    if (!ACCENT_LABELS[accent]) return;
    if (commit) {
      const out = await fsSend("/api/display", { accent });
      if (!ok(out)) return;
    }
    state.screen.accent = accent;
    el.screen.dataset.accent = accent;

    for (const button of el.swatches) {
      const active = button.dataset.accent === accent;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", String(active));
    }

    if (commit) {
      markScreenSynced();
      addLog("DISPLAY", `屏幕色彩方案 · ${ACCENT_LABELS[accent]}`, "success");
    }
  }

  function handleImageFile(file) {
    if (!file) return;

    if (!file.type.startsWith("image/")) {
      addLog("DISPLAY", "图像加载失败 · 文件类型不受支持", "warn");
      toast("请选择图片文件", "warn");
      el.imageInput.value = "";
      return;
    }

    if (file.size > FS_IMAGE_MAX) {
      addLog("DISPLAY", `图像加载失败 · ${(file.size / 1048576).toFixed(1)}MB 超过 4MB`, "warn");
      toast("图片不能超过 4MB", "warn");
      el.imageInput.value = "";
      return;
    }

    sendImageToScreen(file, shorten(file.name || "本地图片", 32), { origin: "upload" });
    el.imageInput.value = "";
  }

  /* ── Voice interaction · real local pipeline ──────────── */

  const WAVE_COUNT = 32;

  const VOICE_STATE_FALLBACK = {
    ready: "理解完成",
    waiting_vision: "等待视觉",
    clarifying: "需要澄清",
    cancelled: "已取消",
    ignored: "未检测到任务",
    failed: "理解失败",
  };

  function buildWaveform() {
    const fragment = document.createDocumentFragment();
    for (let i = 0; i < WAVE_COUNT; i += 1) {
      const bar = document.createElement("span");
      bar.className = "wave-bar";
      bar.style.setProperty("--i", String(i));
      bar.style.setProperty("--d", String(100 + Math.round(Math.random() * 620)));
      fragment.append(bar);
    }
    el.waveform.append(fragment);
  }

  function resetWaveform() {
    for (const bar of $$(".wave-bar", el.waveform)) {
      bar.style.height = "2px";
    }
  }

  function animateWaveform() {
    const bars = $$(".wave-bar", el.waveform);
    const peak = clamp(Number(state.voice.service && state.voice.service.peak) || 0.03, 0.015, 1);
    const energy = Math.pow(peak, 0.58);
    for (const bar of bars) {
      const height = 3 + (0.3 + energy * 0.7) * (5 + Math.random() * 18);
      bar.style.height = `${height.toFixed(1)}px`;
    }
  }

  function startWaveAnimation() {
    window.setInterval(() => {
      if (state.voice.waveActive) animateWaveform();
    }, 110);
  }

  function voiceService() {
    return state.voice.service || {};
  }

  function voiceStateLabel(name) {
    return VOICE_STATE_FALLBACK[name] || name || "—";
  }

  function formatVoiceError(error) {
    if (!error) return "未知错误";
    if (error.name === "AbortError") return "语音服务响应超时";
    return error.message || String(error);
  }

  async function voiceRequest(path, options = {}, timeoutMs = 4500) {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), timeoutMs);
    try {
      return await fetch(`${state.voice.base}${path}`, {
        cache: "no-store",
        ...options,
        signal: controller.signal,
        headers: {
          ...(options.body ? { "Content-Type": "application/json" } : {}),
          ...(options.headers || {}),
        },
      });
    } finally {
      window.clearTimeout(timer);
    }
  }

  async function voiceJson(path, options = {}, timeoutMs = 4500) {
    const response = await voiceRequest(path, options, timeoutMs);
    let data = null;
    try {
      data = await response.json();
    } catch (error) {
      data = null;
    }
    if (!response.ok) {
      const message = data && data.error ? data.error : `语音服务返回 ${response.status}`;
      const detail = data && data.detail ? ` · ${data.detail}` : "";
      throw new Error(`${message}${detail}`);
    }
    if (!data) throw new Error("语音服务返回了无法解析的数据");
    return data;
  }

  function updateVoiceStatusUI() {
    const service = voiceService();
    const online = state.voice.online;
    const engineReady = online && service.engine === "visual_language_agent";
    const actualListening = online && (
      service.listening === true
      || service.status === "starting"
    );
    const listening = state.voice.pendingTarget === null
      ? actualListening
      : state.voice.pendingTarget;
    const processing = online && service.processing === true;
    const modelLoading = online && service.model === "loading";
    const modelError = online && service.model === "error";
    const serviceError = online && service.status === "error";

    state.asr.listening = Boolean(listening && online);
    state.asr.analyzing = Boolean(processing);
    state.asr.since = online && actualListening && service.started_at_ms
      ? service.started_at_ms
      : null;

    let title = "语音监听已关闭";
    let hint = "打开开关，开始真实麦克风监听";
    let source = "VOICE READY";
    let pill = "就绪";
    let top = "就绪";
    let dot = "is-live";

    if (!online) {
      if (state.voice.connecting) {
        title = "正在连接语音服务…";
        hint = "127.0.0.1:8791 · 首次连接会自动加载本地模型";
        source = "VOICE CONNECTING";
        pill = "连接中";
        top = "连接中";
      } else {
        title = "语音服务未连接";
        hint = "先运行 python3 voice_server.py · 127.0.0.1:8791";
        source = "VOICE OFFLINE";
        pill = "离线";
        top = "离线";
      }
      dot = "is-demo";
    } else if (!engineReady) {
      title = "语音理解引擎不可用";
      hint = service.engine_note || "检查 zhike/language 与 visual_language_agent 源码";
      source = "ENGINE ERROR";
      pill = "异常";
      top = "异常";
      dot = "is-demo";
    } else if (serviceError || modelError) {
      title = "语音服务异常";
      hint = service.last_error || service.model_error || "查看运行日志后重试";
      source = "VOICE ERROR";
      pill = "异常";
      top = "异常";
      dot = "is-demo";
    } else if (modelLoading) {
      title = "语音模型加载中…";
      hint = "Paraformer ONNX 初始化中，完成后即可开始监听";
      source = "MODEL / ONNX";
      pill = "加载中";
      top = "加载中";
      dot = "is-demo";
    } else if (service.status === "starting") {
      title = "正在启动麦克风…";
      hint = "ALSA 16 kHz · 单声道 PCM";
      source = "MIC STARTING";
      pill = "启动中";
      top = "启动中";
      dot = "is-speaking";
    } else if (service.status === "stopping" || state.voice.pendingTarget === false) {
      title = "正在停止监听…";
      hint = "结束当前录音并保留已提交的识别";
      source = "VOICE STOPPING";
      pill = "停止中";
      top = "停止中";
      dot = "is-demo";
    } else if (processing) {
      const understanding = service.stage === "understanding";
      title = understanding ? "正在理解语音…" : "正在识别语音…";
      hint = "本地 Paraformer 与理解 Agent · 音频不出本机";
      source = understanding ? "NLU / LOCAL" : "ASR / LOCAL";
      pill = "识别中";
      top = "识别中";
      dot = "is-speaking";
    } else if (listening) {
      const silence = Number(service.silence_ms) || 2000;
      title = "正在聆听真实麦克风…";
      hint = `静音 ${(silence / 1000).toFixed(0)} 秒自动分段 · 本地识别 · 不上传音频`;
      source = "ALSA PCM / 16kHz";
      pill = "监听中";
      top = "监听中";
      dot = "is-speaking";
    }

    el.listenCard.classList.toggle("is-listening", Boolean(listening && online));
    el.listenSwitch.setAttribute("aria-checked", String(Boolean(listening)));
    el.micButton.setAttribute("aria-pressed", String(Boolean(listening)));
    el.listenState.textContent = title;
    el.listenHint.textContent = hint;
    el.listenHint.title = hint;
    el.listenSource.textContent = source;
    el.voicePill.classList.toggle("is-listening", Boolean((listening || processing) && online));
    el.voicePillLabel.textContent = pill;
    el.waveform.classList.toggle("is-listening", Boolean(listening && online));
    el.listenTimer.textContent = state.asr.listening && state.asr.since
      ? formatShortDuration(Date.now() - state.asr.since)
      : "00:00";

    const strong = $("strong", el.statusVoice);
    const statusDot = $(".status-dot", el.statusVoice);
    if (strong) strong.textContent = top;
    if (statusDot) statusDot.className = `status-dot ${dot}`;

    const waveActive = Boolean(listening && online);
    if (waveActive !== state.voice.waveActive) {
      state.voice.waveActive = waveActive;
      if (waveActive) {
        animateWaveform();
      } else {
        resetWaveform();
      }
    }
  }

  function setVoiceHistory(history) {
    const records = Array.isArray(history) ? history : [];
    const key = records.map((record) => record.turn_id || `${record.received_at_ms}-${record.text}`).join("|");
    if (key === state.voice.historyKey) return;
    state.voice.historyKey = key;
    state.asr.history = records.slice(0, 8);
    renderHistory();
  }

  function renderHistory() {
    el.historyList.replaceChildren();

    if (!state.asr.history.length) {
      const empty = document.createElement("li");
      empty.className = "history-empty";
      empty.textContent = "暂无识别记录";
      el.historyList.append(empty);
      return;
    }

    const fragment = document.createDocumentFragment();
    for (const record of state.asr.history) {
      const item = document.createElement("li");
      item.className = "history-item";
      item.title = record.summary || record.text || "";

      const time = document.createElement("span");
      time.className = "history-time";
      time.textContent = formatClock(new Date(record.received_at_ms || Date.now()));

      const body = document.createElement("div");
      body.className = "history-body";

      const text = document.createElement("p");
      text.textContent = record.text || "";

      const meta = document.createElement("span");
      const sourceLabel = record.source === "manual" ? "文本注入" : (record.provider || "麦克风");
      meta.textContent = `${record.state_label || voiceStateLabel(record.state)} · ${sourceLabel}`;

      body.append(text, meta);
      item.append(time, body);
      fragment.append(item);
    }

    el.historyList.append(fragment);
  }

  function buildVoiceChips(understanding) {
    const chips = [];
    const tasks = Array.isArray(understanding.tasks) ? understanding.tasks : [];
    const changes = Array.isArray(understanding.changes) ? understanding.changes : [];

    for (const task of tasks) {
      if (!task || typeof task !== "object") continue;
      const name = task.display_name || task.item_id || "未命名物品";
      if (task.operation === "remove_item") {
        chips.push(`移除 ${name}`);
      } else if (task.quantity !== undefined && task.quantity !== null) {
        chips.push(`${name} ×${task.quantity}`);
      } else {
        chips.push(String(name));
      }
    }

    if (!tasks.length) {
      for (const change of changes) {
        if (!change || typeof change !== "object") continue;
        const reference = change.reference || {};
        const name = reference.item_id || (reference.kind === "pointing" ? "视觉指代" : "");
        if (!name) continue;
        if (change.operation === "remove_item") {
          chips.push(`移除 ${name}`);
        } else if (change.quantity !== undefined && change.quantity !== null) {
          chips.push(`${name} ×${change.quantity}`);
        } else {
          chips.push(String(name));
        }
      }
    }

    if (understanding.state === "waiting_vision") chips.push("等待同帧视觉结果");
    if (understanding.clarification) chips.push("需要补充信息");
    chips.push(understanding.execution_authorized ? "已授权执行" : "理解结果 · 执行状态见任务面板");
    return chips;
  }

  function renderVoiceLatest(latest) {
    if (!latest || !latest.transcript) return;
    const understanding = latest.understanding;
    const key = [
      latest.transcript.turn_id || latest.received_at_ms,
      understanding ? "u" : "t",
      understanding ? (understanding.state || "") : "",
      understanding ? (understanding.error || "") : "",
      latest.vision ? (latest.vision.frame_id || latest.vision.status || "") : "",
      latest.summary || "",
    ].join(":");
    if (key === state.voice.latestKey) return;
    state.voice.latestKey = key;

    const transcript = latest.transcript;
    el.transcript.classList.remove("is-placeholder");
    el.transcript.textContent = transcript.text || "";
    el.outputTime.textContent = formatClock(new Date(latest.received_at_ms || Date.now()));

    el.entityRow.replaceChildren();
    el.entityRow.hidden = true;

    if (!understanding) {
      el.nluState.textContent = "理解中…";
      el.nluState.dataset.state = "analyzing";
      el.nluState.title = "";
      el.nluRoute.textContent = "—";
      el.nluEngine.textContent = latest.engine || "visual_language_agent";
      el.nluEngine.title = el.nluEngine.textContent;
      el.responseRow.hidden = true;
      el.outputCard.classList.add("is-analyzing");
      el.outputCard.classList.remove("has-result");
      return;
    }

    const stateName = understanding.state || "failed";
    const label = latest.state_label || voiceStateLabel(stateName);
    el.nluState.textContent = label;
    el.nluState.dataset.state = stateName;
    el.nluState.title = understanding.error || understanding.clarification || label;
    el.nluRoute.textContent = latest.route_label || (
      understanding.route === "language_only" ? "仅语音"
        : understanding.route === "visual" ? "语音＋视觉" : "—"
    );
    el.nluEngine.textContent = latest.engine || "visual_language_agent";
    el.nluEngine.title = el.nluEngine.textContent;

    const chips = buildVoiceChips(understanding);
    for (const chipText of chips) {
      const chip = document.createElement("span");
      chip.className = "entity-chip";
      if (chipText === "视觉未接入" || chipText === "需要补充信息") chip.classList.add("is-warn");
      chip.textContent = chipText;
      el.entityRow.append(chip);
    }
    el.entityRow.hidden = chips.length === 0;

    const response = latest.summary
      || understanding.clarification
      || understanding.error
      || "";
    el.responseText.textContent = response;
    el.responseRow.hidden = !response;
    el.outputCard.classList.remove("is-analyzing");
    el.outputCard.classList.add("has-result");
  }

  function renderVoiceFailure(message) {
    el.transcript.classList.remove("is-placeholder");
    el.outputTime.textContent = formatClock();
    el.nluState.textContent = "理解失败";
    el.nluState.dataset.state = "failed";
    el.nluRoute.textContent = "—";
    el.nluEngine.textContent = "—";
    el.entityRow.replaceChildren();
    el.entityRow.hidden = true;
    el.responseText.textContent = message;
    el.responseRow.hidden = false;
    el.outputCard.classList.remove("is-analyzing");
  }

  function resetVoiceOutput() {
    state.voice.latestKey = "";
    el.transcript.classList.add("is-placeholder");
    el.transcript.textContent = "开启真实麦克风监听，或输入文本送入理解 Agent。";
    el.outputTime.textContent = "等待输入";
    el.nluState.textContent = "—";
    delete el.nluState.dataset.state;
    el.nluState.title = "";
    el.nluRoute.textContent = "—";
    el.nluEngine.textContent = "—";
    el.nluEngine.title = "";
    el.entityRow.replaceChildren();
    el.entityRow.hidden = true;
    el.responseText.textContent = "";
    el.responseRow.hidden = true;
    el.outputCard.classList.remove("is-analyzing", "has-result");
  }

  function beginAnalyzing(text) {
    el.outputCard.classList.add("is-analyzing");
    el.outputCard.classList.remove("has-result");
    el.transcript.classList.remove("is-placeholder");
    el.transcript.textContent = text;
    el.outputTime.textContent = "正在送入理解 Agent…";
    el.nluState.textContent = "分析中…";
    el.nluState.dataset.state = "analyzing";
    el.nluRoute.textContent = "—";
    el.nluEngine.textContent = "visual_language_agent";
    el.entityRow.hidden = true;
    el.entityRow.replaceChildren();
    el.responseRow.hidden = true;
  }

  const WRIST_CAMERAS = { left: "wrist_left", right: "wrist_right" };

  function applyWristFeed(camera, side, image, stateEl, serverNow, maxAge) {
    const wrist = state.camera.wrist[side];
    const frame = camera.latest && camera.latest[WRIST_CAMERAS[side]];

    if (!frame || !frame.frame_id) {
      if (wrist.frameId) {
        image.hidden = true;
        image.removeAttribute("src");
      }
      wrist.frameId = "";
      wrist.failedId = "";
      wrist.ageS = 0;
      wrist.stale = false;
      const unavailable = camera.status === "disabled" || camera.status === "unavailable";
      stateEl.textContent = unavailable ? "不可用" : "未接入";
      stateEl.dataset.state = unavailable ? "off" : "idle";
      return;
    }

    const age = Math.max(0, (serverNow - Number(frame.captured_at_ms || 0)) / 1000);
    wrist.ageS = age;
    wrist.stale = age > maxAge;
    if (frame.frame_id !== wrist.frameId) {
      wrist.frameId = frame.frame_id;
      wrist.failedId = "";
      image.src = cameraFrameUrl(frame.frame_id);
      image.hidden = false;
      if (!wrist.attached) {
        wrist.attached = true;
        addLog(
          "VISION",
          `${side === "left" ? "左" : "右"}腕相机已接入 · ${frame.width}×${frame.height} · ${frame.frame_id} · MCP`,
          "success"
        );
      }
    }
    if (wrist.failedId === wrist.frameId) {
      stateEl.textContent = "加载失败";
      stateEl.dataset.state = "stale";
      return;
    }
    stateEl.textContent = wrist.stale ? `${Math.round(age)}s 旧帧` : "LIVE";
    stateEl.dataset.state = wrist.stale ? "stale" : "live";
  }

  function handleWristImageError(side, stateEl) {
    const wrist = state.camera.wrist[side];
    if (!wrist.frameId) return;
    wrist.failedId = wrist.frameId;
    (side === "left" ? el.wristLeftImage : el.wristRightImage).hidden = true;
    stateEl.textContent = "加载失败";
    stateEl.dataset.state = "stale";
  }

  function applyCameraSnapshot(snapshot) {
    const camera = snapshot && snapshot.camera;
    if (!camera) return;

    const serverNow = Number(snapshot.server_time_ms) || Date.now();
    const head = camera.latest && camera.latest.head;
    const maxAge = Number(camera.max_age_s) || 5;

    if (head && head.frame_id) {
      state.camera.robotAgeS = Math.max(0, (serverNow - Number(head.captured_at_ms || 0)) / 1000);
      state.camera.robotStale = state.camera.robotAgeS > maxAge;
      if (head.frame_id !== state.camera.robotFrameKey) {
        const first = !state.camera.robotFrameKey;
        state.camera.robotFrameKey = head.frame_id;
        state.camera.robotFrame = head;
        el.robotCameraFeed.src = cameraFrameUrl(head.frame_id);
        if (first || head.trigger !== "auto") {
          addLog(
            "VISION",
            `${first ? "头相机已接入" : "头相机新帧"} · ${head.width}×${head.height} · ${head.frame_id} · MCP`,
            first ? "success" : "info"
          );
        }
      } else {
        state.camera.robotFrame = head;
      }
    } else {
      if (state.camera.robotFrameKey) {
        addLog("VISION", "头相机画面已失效 · 回退模拟画面", "warn");
      }
      state.camera.robotFrame = null;
      state.camera.robotFrameKey = "";
      state.camera.robotStale = false;
      state.camera.robotAgeS = 0;
      el.robotCameraFeed.removeAttribute("src");
    }

    applyWristFeed(camera, "left", el.wristLeftImage, el.wristLeftState, serverNow, maxAge);
    applyWristFeed(camera, "right", el.wristRightImage, el.wristRightState, serverNow, maxAge);

    state.camera.serviceStatus = camera.status || "";
    updateCameraUI();
  }

  el.robotCameraFeed.crossOrigin = "anonymous";
  el.robotCameraFeed.addEventListener("error", () => {
    if (!state.camera.robotFrameKey) return;
    state.camera.robotFrame = null;
    state.camera.robotFrameKey = "";
    state.camera.robotStale = false;
    el.robotCameraFeed.removeAttribute("src");
    updateCameraUI();
    addLog("VISION", "头相机帧加载失败 · 回退模拟画面", "warn");
  });

  for (const [side, image, stateEl] of [
    ["left", el.wristLeftImage, el.wristLeftState],
    ["right", el.wristRightImage, el.wristRightState],
  ]) {
    image.crossOrigin = "anonymous";
    image.addEventListener("error", () => handleWristImageError(side, stateEl));
  }

  function applyVoiceSnapshot(snapshot, { initial = false, reconnected = false, fromPoll = false } = {}) {
    if (!snapshot || !snapshot.service) return;
    const bootId = String(snapshot.boot_id || "");
    const logSeq = Number(snapshot.log_seq) || 0;
    const restarted = state.voice.initialized && (
      (bootId && state.voice.bootId && bootId !== state.voice.bootId)
      || logSeq < state.voice.since
    );
    state.voice.online = true;
    state.voice.connecting = false;
    state.voice.failures = 0;
    state.voice.offlineLogged = false;
    state.voice.service = snapshot.service;
    if (bootId) state.voice.bootId = bootId;

    if (restarted) {
      state.voice.since = logSeq;
      state.voice.ownsSession = false;
      resetVoiceOutput();
      addLog("ASR", "语音服务已重启 · 输出与游标已重置", "warn");
    }

    if (snapshot.latest) {
      renderVoiceLatest(snapshot.latest);
    } else if (initial || reconnected || restarted) {
      resetVoiceOutput();
    }
    if (snapshot.history) setVoiceHistory(snapshot.history);
    applyCameraSnapshot(snapshot);

    if (initial) {
      state.voice.initialized = true;
      state.voice.since = Number(snapshot.log_seq) || 0;
      const service = snapshot.service;
      if (service.engine !== "visual_language_agent") {
        addLog("ASR", `语音服务已连接，但理解引擎不可用 · ${service.engine_note || "未知原因"}`, "error");
      } else {
        addLog("ASR", `语音服务已连接 · ${service.engine} · ${service.mic}`, "success");
        if (service.model === "ready") {
          addLog("ASR", "ASR 模型就绪 · 本地 Paraformer ONNX INT8", "success");
        } else if (service.model === "loading") {
          addLog("ASR", "ASR 模型加载中 · 首次加载约需数秒");
        } else if (service.model === "error") {
          addLog("ASR", `ASR 模型不可用 · ${service.model_error || "未知错误"}`, "error");
        }
        if (service.listening) addLog("ASR", "检测到语音监听已在进行中");
      }
    } else if (reconnected) {
      state.voice.since = Number(snapshot.log_seq) || state.voice.since;
      addLog("ASR", "语音服务已重连", "success");
    } else if (fromPoll) {
      const events = Array.isArray(snapshot.events) ? snapshot.events : [];
      for (const event of events) {
        const level = event.level === "success" ? "success"
          : event.level === "warn" ? "warn"
            : event.level === "error" ? "error" : "info";
        addLog("ASR", event.message, level);
        if (event.type === "error" && Date.now() - state.voice.lastToastAt > 5000) {
          state.voice.lastToastAt = Date.now();
          toast(shorten(event.message, 70), "warn");
        }
      }
      state.voice.since = Number(snapshot.log_seq) || state.voice.since;
    }

    updateVoiceStatusUI();
  }

  function scheduleVoicePoll(delay) {
    if (state.voice.timer) {
      window.clearTimeout(state.voice.timer);
    }
    state.voice.timer = window.setTimeout(voicePoll, delay);
  }

  function voicePoll() {
    if (state.voice.polling) return state.voice.pollPromise;

    state.voice.polling = true;
    let nextDelay = 900;
    state.voice.pollPromise = (async () => {
      try {
        const wasOnline = state.voice.online;
        const wasInitialized = state.voice.initialized;
        const snapshot = await voiceJson(
          `/api/voice/state?since=${encodeURIComponent(state.voice.since)}`,
          { method: "GET" },
          3200
        );
        const initial = !wasInitialized;
        const reconnected = wasInitialized && !wasOnline;
        applyVoiceSnapshot(snapshot, { initial, reconnected, fromPoll: true });
        const service = snapshot.service || {};
        nextDelay = (service.listening || service.processing) ? 450 : 900;
        return snapshot;
      } catch (error) {
        const wasOnline = state.voice.online;
        state.voice.online = false;
        state.voice.connecting = false;
        state.voice.service = null;
        state.voice.failures += 1;
        state.voice.pendingTarget = null;
        updateVoiceStatusUI();
        if (wasOnline || !state.voice.offlineLogged) {
          state.voice.offlineLogged = true;
          addLog(
            "ASR",
            `语音服务未连接 · 请确认 python3 voice_server.py 正在 ${VOICE_BASE} 运行`,
            "warn"
          );
          if (wasOnline) toast("语音服务连接中断", "warn");
        }
        nextDelay = 1500;
        return null;
      } finally {
        state.voice.polling = false;
        scheduleVoicePoll(nextDelay);
      }
    })();
    return state.voice.pollPromise;
  }

  function startVoicePolling() {
    voicePoll();
  }

  async function toggleVoiceListening() {
    if (state.voice.pendingTarget !== null) return;

    if (!state.voice.online) {
      await voicePoll();
      if (!state.voice.online) {
        toast("语音服务未连接，请先启动 voice_server.py", "warn");
        return;
      }
    }

    const service = voiceService();
    if (service.engine !== "visual_language_agent") {
      toast("语音理解引擎不可用，请查看运行日志", "warn");
      return;
    }

    const target = !state.asr.listening;
    state.voice.pendingTarget = target;
    updateVoiceStatusUI();

    try {
      const snapshot = await voiceJson(
        target ? "/api/voice/start" : "/api/voice/stop",
        { method: "POST", body: "{}" },
        8000
      );
      applyVoiceSnapshot(snapshot);
      if (target) {
        state.voice.ownsSession = true;
      } else {
        state.voice.ownsSession = false;
      }
      toast(target ? "正在启动真实麦克风…" : "正在停止语音监听…");
    } catch (error) {
      if (target) state.voice.ownsSession = false;
      const message = formatVoiceError(error);
      addLog("ASR", `${target ? "开启" : "停止"}监听失败 · ${message}`, "error");
      toast(shorten(message, 70), "warn");
    } finally {
      state.voice.pendingTarget = null;
      updateVoiceStatusUI();
      scheduleVoicePoll(250);
    }
  }

  async function injectVoiceText(text) {
    const value = String(text || "").trim();
    if (!value) return;
    if (state.voice.injecting) {
      toast("正在等待上一条文本结果", "warn");
      return;
    }

    if (!state.voice.online) {
      await voicePoll();
      if (!state.voice.online) {
        toast("语音服务未连接，请先启动 voice_server.py", "warn");
        return;
      }
    }

    state.voice.injecting = true;
    beginAnalyzing(value);
    try {
      const snapshot = await voiceJson(
        "/api/voice/inject",
        { method: "POST", body: JSON.stringify({ text: value }) },
        9000
      );
      applyVoiceSnapshot(snapshot);
      toast("文本已送入理解 Agent");
    } catch (error) {
      const message = formatVoiceError(error);
      renderVoiceFailure(message);
      addLog("ASR", `文本注入失败 · ${message}`, "error");
      toast(shorten(message, 70), "warn");
    } finally {
      state.voice.injecting = false;
      scheduleVoicePoll(150);
    }
  }

  async function clearVoiceHistory() {
    try {
      if (state.voice.online) {
        const snapshot = await voiceJson(
          "/api/voice/history/clear",
          { method: "POST", body: "{}" },
          4000
        );
        applyVoiceSnapshot(snapshot);
      } else {
        state.voice.historyKey = "";
        state.asr.history = [];
        renderHistory();
      }
      toast("识别历史已清空");
    } catch (error) {
      const message = formatVoiceError(error);
      addLog("ASR", `清空历史失败 · ${message}`, "error");
      toast(shorten(message, 70), "warn");
    }
  }

  function stopVoiceOnExit() {
    if (state.voice.timer) {
      window.clearTimeout(state.voice.timer);
    }
    if (!state.voice.online || !state.asr.listening || !state.voice.ownsSession) return;
    try {
      fetch(`${state.voice.base}/api/voice/stop`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
        keepalive: true,
      }).catch(() => {});
    } catch (error) {
      /* 页面正在关闭，保持静默 */
    }
  }

  /* ── Front screen bridge (zhike/orchestration) ────────── */

  const FS_DEFAULT_BASE = "http://127.0.0.1:8770";

  const FS_STATE_LABELS = {
    idle: "平静",
    guest: "接待",
    confirm: "待确认",
    executing: "执行中",
    error: "待纠错",
  };

  const FS_EVENT_LABELS = {
    visitor_detected: "识别客人",
    confirmed: "确认执行",
    mismatch: "理解偏差",
    miss: "漏拿提醒",
    done: "交付完成",
    reset: "复位",
    order_updated: "清单更新",
  };

  const FS_WIDE = /[\u1100-\u115f\u2190-\u2bff\u2e80-\ud7ff\uf900-\ufaff\ufe30-\ufe6f\uff00-\uff60\uffe0-\uffe6]/;

  const FS_CATALOG = [
    { id: "water", label: "瓶装水" },
    { id: "souvenir", label: "纪念品" },
    { id: "paper", label: "宣传资料" },
  ];

  const FS_STOCKS = [
    { id: "ok", label: "有货 ●" },
    { id: "low", label: "偏少 ◐" },
    { id: "empty", label: "已空 ○" },
    { id: "unknown", label: "未确认 ·" },
  ];

  const fs = {
    base: FS_DEFAULT_BASE,
    es: null,
    online: false,
    version: 0,
    snapshot: null,
    rows: [
      { item: "water", qty: 2, source: "S2", stock: "ok" },
      { item: "souvenir", qty: 1, source: "S1", stock: "low" },
    ],
  };

  function fsUrl(path) {
    return `${fs.base.replace(/\/+$/, "")}${path}`;
  }

  function fsSetStatus(tone, label) {
    el.fsPill.className = `pill${tone === "live" ? " is-live" : tone === "warn" ? " is-listening" : ""}`;
    el.fsPillLabel.textContent = label;
    el.fsConnectBtn.textContent = fs.es ? "断开" : "连接";
  }

  function fitFsFace() {
    const node = el.fsFace;
    node.style.transition = "none";
    node.style.removeProperty("font-size");
    const limit = node.parentElement.clientWidth - 12;
    const base = parseFloat(getComputedStyle(node).fontSize) || 42;
    requestAnimationFrame(() => node.style.removeProperty("transition"));
    if (limit <= 20) return;
    const em = Array.from(node.textContent || "").reduce(
      (sum, ch) => sum + (FS_WIDE.test(ch) ? 1 : 0.6), 0);
    const width = em * base;
    if (width > limit) {
      node.style.fontSize = Math.max(11, Math.floor((base * limit) / width)) + "px";
    }
  }

  function renderFrontScreen(snap) {
    if (!snap || !snap.state) return;
    fs.snapshot = snap;
    fs.version = snap.order_version || 0;

    const screen = el.screen;
    screen.dataset.state = snap.state;
    screen.dataset.mode = snap.display_mode || "face";
    screen.dataset.accent = snap.accent || "plain";
    screen.dataset.textMode = snap.text_mode || "policy";
    screen.classList.toggle("has-items", (snap.items || []).length > 0);

    el.fsMirrorState.textContent = FS_STATE_LABELS[snap.state] || snap.state;
    el.fsFaceMode.textContent = snap.expression_mode;
    el.fsTextMode.textContent = snap.text_mode;

    /* 控件位置跟着真实状态走，commit:false 保证回读不会再把意图写回屏幕 */
    setBrightness(snap.brightness, { commit: false });
    setPower(snap.power, { commit: false });
    setAccent(snap.accent, { commit: false });

    if (snap.display_mode === "image") {
      const src = fsUrl(`/api/image?v=${snap.image_version}`);
      if (el.fsPoster.dataset.src !== src) {
        el.fsPoster.dataset.src = src;
        el.fsPoster.src = src;
      }
    } else if (el.fsPoster.dataset.src) {
      delete el.fsPoster.dataset.src;
      el.fsPoster.removeAttribute("src");
    }
    el.fsPoster.hidden = !snap.has_image;

    el.fsFace.textContent = snap.expression;
    el.fsHeadline.textContent = snap.headline || "";
    el.fsNote.textContent = snap.note || snap.reason || "";
    markFaceActive(FACE_LABELS[snap.expression] ? snap.expression : "");

    el.fsItems.replaceChildren(
      ...(snap.items || []).map((line) => {
        const row = document.createElement("li");
        const name = document.createElement("span");
        name.textContent = line.label;
        const qty = document.createElement("b");
        qty.textContent = `×${line.quantity}`;
        const meta = document.createElement("i");
        meta.textContent = `${line.source_id || "--"} ${line.stock_symbol}`;
        row.append(name, qty, meta);
        return row;
      })
    );

    if (document.activeElement !== el.fsFaceInput) {
      el.fsFaceInput.value = snap.expression || "";
    }
    if (document.activeElement !== el.messageInput && snap.text_mode === "manual") {
      el.messageInput.value = snap.headline || "";
      state.screen.text = snap.headline || "";
    }
    showModePanel(snap.display_mode || "face");
    updateScreenMeta();
    markScreenSynced();
    fitFsFace();
  }

  function fsConnect() {
    fs.base = (el.fsEndpoint.value || FS_DEFAULT_BASE).trim() || FS_DEFAULT_BASE;
    try {
      window.localStorage.setItem("zhike.fs.base", fs.base);
    } catch (err) {
      /* file:// 或隐私模式下拿不到 localStorage，不影响使用 */
    }
    fsDisconnect(false);

    fsSetStatus("warn", "连接中");
    const es = new EventSource(fsUrl("/api/events"));
    fs.es = es;

    es.onopen = () => {
      fs.online = true;
      fsSetStatus("live", "已连接");
      addLog("DISPLAY", `前台屏已接入 · ${fs.base}`, "success");
    };

    es.onmessage = (event) => {
      try {
        renderFrontScreen(JSON.parse(event.data));
      } catch (err) {
        addLog("DISPLAY", "前台屏快照解析失败", "error");
      }
    };

    es.onerror = () => {
      if (!fs.es) return;
      fs.online = false;
      fsSetStatus("warn", "重连中");
    };
  }

  function fsDisconnect(commit = true) {
    if (fs.es) {
      fs.es.close();
      fs.es = null;
    }
    fs.online = false;
    fsSetStatus("", "未连接");
    if (commit) {
      addLog("DISPLAY", "前台屏已断开");
    }
  }

  async function fsSend(path, payload) {
    let resp;
    try {
      resp = await fetch(fsUrl(path), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    } catch (err) {
      fsSetStatus("warn", "重连中");
      addLog("DISPLAY", `前台屏接口不可达 · ${fs.base}`, "error");
      toast("连不上屏显服务，先跑 python3 -m zhike.orchestration.face", "warn");
      return null;
    }

    const data = await resp.json().catch(() => ({}));
    if (resp.status === 409) {
      const reason = data?.result?.reason || data?.error || "被状态机拒绝";
      addLog("DISPLAY", `事件被拒 · ${reason}`, "warn");
      toast(`屏幕未接受：${reason}`, "warn");
    } else if (resp.status >= 400) {
      addLog("DISPLAY", `前台屏请求失败 · ${resp.status} ${data?.error || ""}`, "error");
      toast(`屏显服务返回 ${resp.status}`, "warn");
    }
    if (data.state) {
      renderFrontScreen(data.state);
    }
    return { status: resp.status, data };
  }

  async function sendFsEvent(type) {
    const payload = { type };
    if (type === "confirmed") {
      for (const key of ["session_id", "order_version", "confirmation_id"]) payload[key] = fs.snapshot?.[key];
    }
    if (type === "mismatch") {
      payload.reason = "总控台标记：理解可能有偏差";
    }
    if (type === "miss") {
      payload.item_id = fs.snapshot?.items?.[0]?.item_id || "water";
    }
    const out = await fsSend("/api/event", payload);
    if (out && out.status < 400) {
      addLog("DISPLAY", `已推事件 · ${FS_EVENT_LABELS[type] || type}`, "success");
    }
  }

  async function sendFace(face) {
    if (!face) {
      toast("先写一段表情", "warn");
      return;
    }
    const out = await fsSend("/api/expression", { expression: face });
    if (out && out.status < 400) {
      if (fs.snapshot && fs.snapshot.display_mode !== "face") {
        await fsSend("/api/display", { display_mode: "face" });
      }
      markFaceActive(FACE_LABELS[face] ? face : "");
      addLog("DISPLAY", `表情已接管 · ${face}`, "success");
    }
  }

  function fsSelect(options, value, ariaLabel) {
    const node = document.createElement("select");
    node.setAttribute("aria-label", ariaLabel);
    for (const option of options) {
      const item = document.createElement("option");
      item.value = option.id;
      item.textContent = option.label;
      item.selected = option.id === value;
      node.append(item);
    }
    return node;
  }

  function renderOrderRows() {
    el.fsOrderRows.replaceChildren(
      ...fs.rows.map((row, index) => {
        const line = document.createElement("div");
        line.className = "fs-row";

        const item = fsSelect(FS_CATALOG, row.item, "品类");
        item.addEventListener("change", () => {
          row.item = item.value;
        });

        const qty = document.createElement("input");
        qty.type = "number";
        qty.min = "1";
        qty.max = "9";
        qty.value = String(row.qty);
        qty.setAttribute("aria-label", "数量");
        qty.addEventListener("change", () => {
          row.qty = clamp(Math.round(Number(qty.value) || 1), 1, 9);
          qty.value = String(row.qty);
        });

        const source = document.createElement("input");
        source.type = "text";
        source.maxLength = 4;
        source.value = row.source;
        source.setAttribute("aria-label", "料位");
        source.addEventListener("change", () => {
          row.source = source.value.trim().toUpperCase();
          source.value = row.source;
        });

        const stock = fsSelect(FS_STOCKS, row.stock, "库存");
        stock.addEventListener("change", () => {
          row.stock = stock.value;
        });

        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "fs-del";
        remove.textContent = "×";
        remove.setAttribute("aria-label", "删除这一行");
        remove.addEventListener("click", () => {
          fs.rows.splice(index, 1);
          renderOrderRows();
        });

        line.append(item, qty, source, stock, remove);
        return line;
      })
    );
  }

  async function pushOrder() {
    if (!fs.rows.length) {
      toast("先加一行清单", "warn");
      return;
    }
    const version = fs.version + 1;
    const items = fs.rows.map((row) => ({
      item_id: row.item,
      quantity: row.qty,
      source_id: row.source || null,
      stock: row.stock,
    }));
    const out = await fsSend("/api/event", { type: "order_updated", items, order_version: version });
    if (out && out.status < 400) {
      const summary = items
        .map((item) => `${FS_CATALOG.find((c) => c.id === item.item_id)?.label || item.item_id}×${item.quantity}`)
        .join("、");
      addLog("DISPLAY", `清单已上屏 · ${summary} · v${version}`, "success");
    }
  }

  /* ── Event wiring ─────────────────────────────────────── */

  el.cameraBtn.addEventListener("click", toggleCamera);
  el.captureBtn.addEventListener("click", () => captureFrame({ origin: "user" }));

  el.gallery.addEventListener("click", (event) => {
    const thumb = event.target.closest("[data-capture]");
    if (!thumb) return;
    const capture = state.camera.captures.find((item) => String(item.id) === thumb.dataset.capture);
    if (!capture) return;
    sendImageToScreen(capture.dataUrl, capture.timeLabel, { origin: "capture" });
  });

  for (const tab of el.modeTabs) {
    tab.addEventListener("click", () => setScreenMode(tab.dataset.mode));
  }

  for (const button of el.faceButtons) {
    button.addEventListener("click", () => applyFace(button.dataset.face));
  }

  el.sendTextBtn.addEventListener("click", () => applyText(el.messageInput.value));
  el.releaseTextBtn.addEventListener("click", releaseText);
  el.clearImageBtn.addEventListener("click", clearScreenImage);

  el.messageInput.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
      event.preventDefault();
      applyText(el.messageInput.value);
    }
  });

  for (const chip of el.phraseChips) {
    chip.addEventListener("click", () => {
      el.messageInput.value = chip.dataset.phrase || chip.textContent.trim();
      applyText(el.messageInput.value);
    });
  }

  el.imageInput.addEventListener("change", () => handleImageFile(el.imageInput.files[0]));

  el.uploadZone.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      el.imageInput.click();
    }
  });

  for (const eventName of ["dragenter", "dragover"]) {
    el.uploadZone.addEventListener(eventName, (event) => {
      event.preventDefault();
      el.uploadZone.classList.add("is-dragging");
    });
  }

  for (const eventName of ["dragleave", "dragend"]) {
    el.uploadZone.addEventListener(eventName, () => {
      el.uploadZone.classList.remove("is-dragging");
    });
  }

  el.uploadZone.addEventListener("drop", (event) => {
    event.preventDefault();
    el.uploadZone.classList.remove("is-dragging");
    const file = event.dataTransfer?.files?.[0];
    if (file) handleImageFile(file);
  });

  el.brightness.addEventListener("input", () => {
    setBrightness(el.brightness.value, { commit: false });
  });

  el.brightness.addEventListener("change", () => {
    setBrightness(el.brightness.value, { commit: true });
  });

  for (const swatch of el.swatches) {
    swatch.addEventListener("click", () => setAccent(swatch.dataset.accent));
  }

  el.powerSwitch.addEventListener("click", () => {
    setPower(!state.screen.power);
  });

  el.listenSwitch.addEventListener("click", toggleVoiceListening);
  el.micButton.addEventListener("click", toggleVoiceListening);

  el.simForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = el.simInput.value.trim();
    if (!text) {
      el.simInput.focus();
      return;
    }
    el.simInput.value = "";
    injectVoiceText(text);
  });

  el.clearHistoryBtn.addEventListener("click", clearVoiceHistory);

  for (const filter of el.logFilters) {
    filter.addEventListener("click", () => {
      logFilter = filter.dataset.filter;
      for (const button of el.logFilters) {
        button.setAttribute("aria-pressed", String(button.dataset.filter === logFilter));
      }
      for (const row of $$(".log-row", el.logBody)) {
        row.hidden = logFilter !== "ALL" && row.dataset.source !== logFilter;
      }
      logStickToBottom = true;
      el.logBody.scrollTop = el.logBody.scrollHeight;
    });
  }

  el.logBody.addEventListener("scroll", () => {
    logStickToBottom =
      el.logBody.scrollHeight - el.logBody.scrollTop - el.logBody.clientHeight < 28;
  });

  el.clearLogBtn.addEventListener("click", () => {
    el.logBody.replaceChildren();
    logStickToBottom = true;
    addLog("SYS", "运行日志已清空");
  });

  el.fsConnectBtn.addEventListener("click", () => {
    if (fs.es) {
      fsDisconnect();
      return;
    }
    fsConnect();
  });

  el.fsEndpoint.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      fsConnect();
    }
  });

  for (const button of el.fsStateButtons) {
    button.addEventListener("click", () => sendFsEvent(button.dataset.fsEvent));
  }

  el.fsFaceSend.addEventListener("click", () => sendFace(el.fsFaceInput.value.trim()));

  el.fsFaceInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      sendFace(el.fsFaceInput.value.trim());
    }
  });

  el.fsFaceAuto.addEventListener("click", releaseFace);

  el.fsOrderAdd.addEventListener("click", () => {
    if (fs.rows.length >= 4) {
      toast("最多 4 行", "warn");
      return;
    }
    fs.rows.push({ item: "paper", qty: 1, source: "S3", stock: "unknown" });
    renderOrderRows();
  });

  el.fsOrderPush.addEventListener("click", pushOrder);

  window.addEventListener("beforeunload", () => {
    if (fs.es) {
      fs.es.close();
    }
    stopVoiceOnExit();
    if (state.camera.stream) {
      state.camera.stream.getTracks().forEach((track) => track.stop());
    }
  });

  /* ── Initial state ────────────────────────────────────── */

  buildWaveform();
  updateCameraUI();
  setBrightness(88, { commit: false });
  setAccent("plain", { commit: false });
  showModePanel("face");
  setPower(true, { commit: false });
  startWaveAnimation();
  updateVoiceStatusUI();
  renderHistory();
  el.syncLabel.textContent = "未接入";
  updateScreenMeta();

  renderOrderRows();
  try {
    const saved = window.localStorage.getItem("zhike.fs.base");
    if (saved) {
      el.fsEndpoint.value = saved;
    }
  } catch (err) {
    /* 拿不到 localStorage 就用默认地址 */
  }

  addLog("SYS", "ATLAS 控制台已启动 · LOCAL DEMO");
  addLog("SYS", "任务链路按配置接入视觉与主运动服务 · 请查看任务面板状态", "warn");
  addLog("VISION", "相机按MCP配置供图，未接入时显示占位画面", "success");
  addLog("DISPLAY", "显示屏控制直连前台屏 · 800×800 / HDMI-1-0", "success");
  addLog("ASR", `语音服务连接中 · 本地 Paraformer + UnderstandingAgent · ${VOICE_BASE}`);

  // 任务面板通过语音服务的同帧理解结果接入主运动服务
  startVoicePolling();
  fsConnect();
})();

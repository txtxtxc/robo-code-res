/* Task handoff uses the same backend as microphone/camera. No browser tokens. */
(() => {
  "use strict";
  const base = window.location.port === "8791" ? "" : "http://127.0.0.1:8791";
  const status = document.getElementById("taskState");
  const preview = document.getElementById("taskPreview");
  let current = null;
  let busy = false;
  let polling = false;
  function show(value) {
    current = value;
    status.textContent = "任务状态：" + (value.state || "unknown") + (value.error ? " · " + value.error : "");
    preview.textContent = JSON.stringify(value, null, 2);
  }
  async function request(path, body) {
    const response = await fetch(base + "/api/tasks/" + path, {
      cache: "no-store", method: body === undefined ? "GET" : "POST",
      headers: {"Content-Type": "application/json"}, body: body === undefined ? undefined : JSON.stringify(body)
    });
    const result = await response.json();
    if (!response.ok || result.ok === false) throw new Error(result.error || result.message || "请求失败");
    return result;
  }
  const actions = {taskPrepare: "prepare", taskConfirm: "confirm", taskArm: "arm", taskDispatch: "dispatch", taskStop: "stop"};
  for (const [id, action] of Object.entries(actions)) {
    document.getElementById(id).addEventListener("click", async () => {
      if (busy && action !== "stop") return;
      const operator = document.getElementById("taskOperator").checked;
      if ((action === "arm" || action === "dispatch") && !operator) {
        status.textContent = "请先确认现场条件。"; return;
      }
      busy = true;
      try {
        const result = await request(action, {context: current?.confirmation || {}, operator_confirm: operator});
        if (action === "arm") {
          status.textContent = result.ok ? "主运动服务已授权，请再次核对清单后执行。" : "授权失败";
        } else show(result);
      } catch (error) {
        status.textContent = error.message;
      } finally {busy = false;}
    });
  }
  async function poll() {
    if (busy || polling || document.hidden) return;
    polling = true;
    try {show(await request("state"));}
    catch (error) {status.textContent = "任务链路：" + error.message;}
    finally {polling = false;}
  }
  poll(); setInterval(poll, 2000);
})();

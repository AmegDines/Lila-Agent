/* API client: every request carries the browser's local calendar date. */
(function (global) {
  "use strict";

  const SESSION_KEY = "lila_session_id";

  function localDateHeader() {
    try {
      return global.LilaDates ? global.LilaDates.todayISO() : "";
    } catch (_err) {
      return "";
    }
  }

  function getSessionId() {
    try {
      let id = global.localStorage.getItem(SESSION_KEY);
      if (!id) {
        id = (global.crypto && global.crypto.randomUUID)
          ? global.crypto.randomUUID()
          : `sess-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
        global.localStorage.setItem(SESSION_KEY, id);
      }
      return id;
    } catch (_err) {
      return "default";
    }
  }

  async function request(path, options) {
    const opts = Object.assign({}, options || {});
    const extraHeaders = opts.headers || {};
    const isFormData = typeof FormData !== "undefined" && opts.body instanceof FormData;
    const headers = {
      "X-Client-Date": localDateHeader(),
    };
    if (!isFormData && opts.body && typeof opts.body === "string") {
      headers["Content-Type"] = "application/json";
    }
    opts.headers = Object.assign(headers, extraHeaders);

    const response = await fetch(path, opts);
    let data = {};
    try {
      data = await response.json();
    } catch (_err) {
      data = {};
    }
    if (!response.ok) {
      const error = new Error(data.detail || `Request failed (${response.status})`);
      error.status = response.status;
      error.data = data;
      throw error;
    }
    return data;
  }

  async function transcribeAudio(blob, filename) {
    const form = new FormData();
    form.append("audio", blob, filename || "voice.webm");
    return request("/api/transcribe", { method: "POST", body: form });
  }

  function getState() {
    return request("/api/state", { cache: "no-store" });
  }

  function getTasks() {
    // Bypass browser HTTP cache so removed/completed rows never linger.
    return request("/api/tasks", { cache: "no-store" });
  }

  function createTask(payload) {
    return request("/api/tasks", {
      method: "POST",
      body: JSON.stringify(payload || {}),
    });
  }

  function getStatus() {
    return request("/api/status", { cache: "no-store" });
  }

  function getGreeting(hour) {
    const query = (hour !== undefined && hour !== null)
      ? `?hour=${encodeURIComponent(hour)}`
      : "";
    return request(`/api/greeting${query}`, { cache: "no-store" });
  }

  function getAnalyze() {
    return request("/api/analyze");
  }

  function sendChat(message) {
    return request("/api/chat", {
      method: "POST",
      body: JSON.stringify({
        message,
        session_id: getSessionId(),
        client_date: localDateHeader(),
      }),
    });
  }

  function toggleTask(taskId, completed) {
    return request("/api/tasks/toggle", {
      method: "POST",
      body: JSON.stringify({ task_id: taskId, completed: Boolean(completed) }),
    });
  }

  function undoTask() {
    return request("/api/tasks/undo", { method: "POST" });
  }

  function deleteTask(taskId) {
    return request(`/api/tasks/${encodeURIComponent(taskId)}`, { method: "DELETE" });
  }

  function deleteGoal(goalId) {
    return request(`/api/goals/${encodeURIComponent(goalId)}`, { method: "DELETE" });
  }

  function deleteCV(filename) {
    return request(`/api/cv/${encodeURIComponent(filename)}`, { method: "DELETE" });
  }

  function uploadCV(file) {
    const form = new FormData();
    form.append("file", file);
    return request("/api/cv/upload", { method: "POST", body: form });
  }

  global.LilaApi = {
    request,
    getSessionId,
    transcribeAudio,
    getState,
    getTasks,
    createTask,
    getStatus,
    getGreeting,
    getAnalyze,
    sendChat,
    toggleTask,
    undoTask,
    deleteTask,
    deleteGoal,
    deleteCV,
    uploadCV,
  };
})(window);

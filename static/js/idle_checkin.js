/* Proactive idle check-ins: after a configurable period of no user activity,
 * Lila speaks a short, natural English prompt. This module never touches the
 * microphone, never starts capture, and pauses while TTS is speaking, while
 * the user is typing/recording, or while the browser tab is hidden.
 */
(function (global) {
  "use strict";

  const STORAGE_KEY = "lila_idle_checkin_enabled";
  const DEFAULT_IDLE_MS = 180000;        // 3 minutes of inactivity
  const MAX_CONSECUTIVE_CHECKINS = 3;    // cap until the user interacts again
  const TYPING_QUIET_MS = 3500;

  const BASE_PROMPTS = [
    "Still there? Let me know if you'd like to check today's tasks, add something new, or switch to the interview section.",
    "Just checking in. I can review today's task plan, add a new task, or open the interview section whenever you are ready.",
    "I am still here if you need me. Tell me when you want to plan tasks, review weekly goals, or practice an interview.",
  ];

  let enabled = true;
  let idleMs = DEFAULT_IDLE_MS;
  let maxConsecutive = MAX_CONSECUTIVE_CHECKINS;
  let consecutiveCount = 0;
  let lastActivityAt = Date.now();
  let timerId = null;
  let typing = false;
  let typingTimer = null;
  let speaking = false;
  let initialized = false;

  const $ = (id) => document.getElementById(id);

  function loadEnabled() {
    try {
      const raw = global.localStorage.getItem(STORAGE_KEY);
      if (raw === "0") return false;
      if (raw === "1") return true;
    } catch (_err) { /* storage unavailable */ }
    return true;
  }

  function saveEnabled() {
    try {
      global.localStorage.setItem(STORAGE_KEY, enabled ? "1" : "0");
    } catch (_err) { /* storage unavailable */ }
  }

  function updateButton() {
    const btn = $("idleCheckinBtn");
    if (!btn) return;
    const label = `Check-ins: ${enabled ? "ON" : "OFF"}`;
    const span = btn.querySelector("span");
    if (span) span.textContent = label;
    else btn.textContent = label;
    btn.setAttribute("aria-pressed", String(enabled));
    btn.title = enabled
      ? "Proactive idle check-ins on (click to mute)"
      : "Proactive idle check-ins muted (click to enable)";
  }

  function audioIsPlaying() {
    const players = [$("ttsPlayer"), $("ivAudio")];
    return players.some((el) => el && !el.paused && !el.ended);
  }

  function isTtsActive() {
    if (speaking) return true;
    if (global.speechSynthesis && global.speechSynthesis.speaking) return true;
    return audioIsPlaying();
  }

  function isVoiceBusy() {
    if (document.querySelector("#micBtn.recording, #ivMicBtn.recording")) return true;
    const chatStatus = $("chatVoiceStatus");
    const chatText = (chatStatus && chatStatus.textContent) || "";
    if (/listening|thinking|speaking/i.test(chatText)) return true;
    const ivStatus = $("ivStateLabel");
    const ivText = (ivStatus && ivStatus.textContent) || "";
    if (/listening|thinking|speaking/i.test(ivText)) return true;
    const sendBtn = $("sendBtn");
    if (sendBtn && sendBtn.disabled) return true;
    return false;
  }

  function isPaused() {
    if (!enabled || document.hidden) return true;
    if (isTtsActive() || isVoiceBusy() || typing) return true;
    if (global.LilaApp && !global.LilaApp.getVoiceMode()) return true;
    return false;
  }

  function clearTimer() {
    if (timerId !== null) {
      global.clearTimeout(timerId);
      timerId = null;
    }
  }

  function scheduleNext(delay) {
    clearTimer();
    if (!enabled || document.hidden) return;
    if (consecutiveCount >= maxConsecutive) return;
    const wait = delay !== undefined
      ? delay
      : Math.max(1000, idleMs - (Date.now() - lastActivityAt));
    timerId = global.setTimeout(tick, Math.max(200, wait));
  }

  function tick() {
    timerId = null;
    if (!enabled) return;
    if (consecutiveCount >= maxConsecutive) return;
    if (document.hidden) return;
    if (isPaused()) {
      // Paused state: do not countdown or increment the consecutive cap.
      lastActivityAt = Date.now();
      scheduleNext();
      return;
    }
    const remaining = idleMs - (Date.now() - lastActivityAt);
    if (remaining > 0) {
      scheduleNext(remaining);
      return;
    }
    deliverCheckIn();
  }

  function pickPrompt() {
    const index = Math.min(consecutiveCount, BASE_PROMPTS.length - 1);
    return BASE_PROMPTS[Math.max(0, index)];
  }

  async function deliverCheckIn() {
    if (isPaused() || consecutiveCount >= maxConsecutive) {
      scheduleNext();
      return;
    }
    consecutiveCount += 1;
    lastActivityAt = Date.now();
    let text = pickPrompt();

    try {
      if (global.LilaApi && global.LilaApi.getTasks) {
        const data = await global.LilaApi.getTasks();
        const tasks = ((data && data.tasks) || []).filter(
          (task) => task && (task.status || "pending") !== "completed"
        );
        if (tasks.length && tasks[0].title) {
          text = `Still there? You still have "${tasks[0].title}" on today's list. Let me know if you'd like to check today's tasks, add something new, or switch to the interview section.`;
        }
      }
    } catch (_err) {
      /* use the generic check-in prompt */
    }

    if (!enabled || document.hidden || isTtsActive() || isVoiceBusy()) {
      if (consecutiveCount > 0) consecutiveCount -= 1;
      scheduleNext();
      return;
    }

    if (global.LilaChatView && global.LilaChatView.appendMessage) {
      try { global.LilaChatView.appendMessage("ai", text); } catch (_err) { /* ignore */ }
    } else if (global.LilaUtils && global.LilaUtils.showToast) {
      global.LilaUtils.showToast(text);
    }
    speakCheckIn(text);
  }

  function speakCheckIn(text) {
    if (!global.LilaUtils || !global.LilaUtils.speakWithBrowserTTS) {
      if (enabled && consecutiveCount < maxConsecutive) scheduleNext();
      return;
    }
    speaking = true;
    let finished = false;
    const done = () => {
      if (finished) return;
      finished = true;
      speaking = false;
      if (enabled && consecutiveCount < maxConsecutive) scheduleNext();
    };
    global.LilaUtils.speakWithBrowserTTS(text, {
      onStart: () => { speaking = true; },
      onDone: done,
    });
    // Safety net if a browser drops TTS callbacks (e.g. blocked autoplay).
    global.setTimeout(() => {
      if (!finished) done();
    }, 15000);
  }

  function markActivity() {
    lastActivityAt = Date.now();
    consecutiveCount = 0;
    if (!enabled) return;
    if (document.hidden) return;
    scheduleNext();
  }

  function noteTyping() {
    typing = true;
    lastActivityAt = Date.now();
    consecutiveCount = 0;
    if (typingTimer !== null) global.clearTimeout(typingTimer);
    typingTimer = global.setTimeout(() => {
      typing = false;
      typingTimer = null;
      if (enabled && !isPaused()) scheduleNext();
    }, TYPING_QUIET_MS);
    if (enabled && !document.hidden) scheduleNext();
  }

  function setSpeaking(active) {
    speaking = Boolean(active);
    if (speaking) {
      lastActivityAt = Date.now();
    } else if (enabled && !document.hidden) {
      scheduleNext();
    }
  }

  function setEnabled(value) {
    enabled = Boolean(value);
    saveEnabled();
    updateButton();
    if (!enabled) {
      clearTimer();
      return;
    }
    lastActivityAt = Date.now();
    consecutiveCount = 0;
    if (!document.hidden) scheduleNext();
  }

  function configure(options) {
    const opts = options || {};
    if (opts.idleMs && opts.idleMs > 0) idleMs = opts.idleMs;
    if (opts.maxConsecutive && opts.maxConsecutive > 0) maxConsecutive = opts.maxConsecutive;
    if (enabled && !document.hidden) scheduleNext();
  }

  function init() {
    if (initialized) return;
    initialized = true;
    enabled = loadEnabled();
    updateButton();

    const btn = $("idleCheckinBtn");
    if (btn) {
      btn.addEventListener("click", () => setEnabled(!enabled));
    }

    document.addEventListener("pointerdown", markActivity, true);
    document.addEventListener("keydown", (event) => {
      markActivity();
      const target = event.target;
      const tag = target && target.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") noteTyping();
    }, true);
    document.addEventListener("input", (event) => {
      const target = event.target;
      const tag = target && target.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA") noteTyping();
      else markActivity();
    }, true);

    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        clearTimer();
      } else {
        lastActivityAt = Date.now();
        if (enabled) scheduleNext();
      }
    });

    ["ttsPlayer", "ivAudio"].forEach((id) => {
      const el = $(id);
      if (!el) return;
      el.addEventListener("play", () => setSpeaking(true));
      el.addEventListener("ended", () => setSpeaking(false));
      el.addEventListener("pause", () => {
        if (!audioIsPlaying()) setSpeaking(false);
      });
    });

    lastActivityAt = Date.now();
    consecutiveCount = 0;
    if (enabled) scheduleNext();
  }

  global.LilaIdleCheckin = {
    init,
    setEnabled,
    isEnabled: () => enabled,
    markActivity,
    setSpeaking,
    configure,
    getConsecutiveCount: () => consecutiveCount,
    DEFAULT_IDLE_MS,
    MAX_CONSECUTIVE_CHECKINS,
  };
})(window);

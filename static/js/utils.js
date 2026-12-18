/* Shared UI helpers: escaping, markdown sanitising, toasts, and TTS fallback. */
(function (global) {
  "use strict";

  function escapeHtml(value) {
    return String(value === null || value === undefined ? "" : value).replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[ch]));
  }

  function showToast(message, isError) {
    const container = document.getElementById("toastContainer");
    if (!container) return;
    const toast = document.createElement("div");
    toast.className = `toast${isError ? " error" : ""}`;
    toast.textContent = message;
    container.appendChild(toast);
    global.setTimeout(() => toast.remove(), 3800);
  }

  function sanitizeMarkdown(markdownText) {
    const safeRaw = escapeHtml(markdownText);
    const html = typeof global.marked !== "undefined"
      ? global.marked.parse(safeRaw)
      : safeRaw.replace(/\n/g, "<br>");
    const parsed = new DOMParser().parseFromString(html, "text/html");
    const allowedTags = new Set([
      "P", "BR", "STRONG", "EM", "DEL", "BLOCKQUOTE", "UL", "OL", "LI",
      "H1", "H2", "H3", "H4", "H5", "H6", "HR", "TABLE", "THEAD", "TBODY",
      "TR", "TH", "TD", "PRE", "CODE", "A",
    ]);
    parsed.body.querySelectorAll("*").forEach((el) => {
      if (!allowedTags.has(el.tagName)) {
        el.replaceWith(parsed.createTextNode(el.textContent || ""));
        return;
      }
      Array.from(el.attributes).forEach((attr) => {
        const safeLink = el.tagName === "A" && attr.name === "href" && /^(https?:|mailto:)/i.test(attr.value);
        if (!safeLink) el.removeAttribute(attr.name);
      });
    });
    return parsed.body.innerHTML;
  }

  function getTimeGreeting() {
    const hr = new Date().getHours();
    if (hr < 12) return "Good morning, sir";
    if (hr < 17) return "Good afternoon, sir";
    return "Good evening, sir";
  }

  function getMaleVoice() {
    if (!("speechSynthesis" in global)) return null;
    const voices = global.speechSynthesis.getVoices() || [];
    const enVoices = voices.filter((v) => /^en/i.test(v.lang));
    const malePattern = /(david|mark|george|daniel|guy|andrew|ryan|james|alex|richard|thomas|male)/i;
    return enVoices.find((v) => malePattern.test(v.name)) || enVoices[0] || voices[0] || null;
  }

  function speakWithBrowserTTS(text, callbacks) {
    const cb = callbacks || {};
    if (!("speechSynthesis" in global) || !text) {
      if (cb.onDone) cb.onDone();
      return;
    }
    global.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    const male = getMaleVoice();
    if (male) utter.voice = male;
    utter.pitch = 0.88;
    utter.rate = 1.0;
    utter.onstart = () => { if (cb.onStart) cb.onStart(); };
    utter.onend = () => { if (cb.onDone) cb.onDone(); };
    utter.onerror = () => { if (cb.onDone) cb.onDone(); };
    global.speechSynthesis.speak(utter);
  }

  global.LilaUtils = {
    escapeHtml,
    showToast,
    sanitizeMarkdown,
    getTimeGreeting,
    getMaleVoice,
    speakWithBrowserTTS,
  };
})(window);

/* App shell: SPA view routing (Chat / Interview / Analyze), voice mode, sidebar, history. */
(function (global) {
  "use strict";

  const VIEWS = ["chat", "interview", "analyze"];
  const TITLES = {
    chat: "Daily Planner & Career Coach",
    interview: "1-on-1 Interview Studio",
    analyze: "Analyze — On-Demand Insights",
  };

  let currentView = null;
  let voiceModeActive = true;

  const $ = (id) => document.getElementById(id);

  function routeFromLocation() {
    const path = (global.location.pathname || "/").replace(/\/+$/, "") || "/";
    if (path === "/interview") return "interview";
    if (global.location.hash === "#interview") return "interview";
    if (global.location.hash === "#analyze") return "analyze";
    return "chat";
  }

  function toggleSidebar(open) {
    const sidebar = $("sidebar");
    const backdrop = $("sidebarBackdrop");
    if (sidebar) sidebar.classList.toggle("open", Boolean(open));
    if (backdrop) backdrop.classList.toggle("open", Boolean(open));
  }

  function updateVoiceButtons() {
    const on = voiceModeActive;
    const topBtn = $("voiceModeBtn");
    if (topBtn) {
      const span = topBtn.querySelector("span");
      if (span) span.textContent = `Voice Mode: ${on ? "ON" : "OFF"}`;
      topBtn.title = on ? "Voice output on (click to mute)" : "Voice output off (click to enable)";
      topBtn.style.borderColor = on ? "var(--teal-border)" : "var(--border)";
      topBtn.style.color = on ? "var(--teal)" : "var(--text-secondary)";
      topBtn.style.background = on ? "var(--teal-soft)" : "var(--bg-surface)";
    }
    const ivBtn = $("ivVoiceModeBtn");
    if (ivBtn) {
      ivBtn.textContent = `Voice: ${on ? "ON" : "OFF"}`;
      ivBtn.style.color = on ? "var(--teal)" : "var(--text-secondary)";
      ivBtn.style.borderColor = on ? "var(--teal-border)" : "var(--border)";
      ivBtn.style.background = on ? "var(--teal-soft)" : "var(--bg-subtle)";
    }
  }

  function toggleVoiceMode() {
    voiceModeActive = !voiceModeActive;
    updateVoiceButtons();
    if (global.LilaChatView) global.LilaChatView.onVoiceModeChange(voiceModeActive);
    if (global.LilaInterviewView) global.LilaInterviewView.onVoiceModeChange(voiceModeActive);
    return voiceModeActive;
  }

  function setView(view, updateHistory) {
    const next = VIEWS.includes(view) ? view : "chat";
    const shouldPush = updateHistory !== false;

    if (currentView && currentView !== next) {
      if (currentView === "chat" && global.LilaChatView) global.LilaChatView.onHide();
      if (currentView === "interview" && global.LilaInterviewView) global.LilaInterviewView.onHide();
    }

    const changed = currentView !== next;
    currentView = next;

    VIEWS.forEach((name) => {
      const el = $(`view-${name}`);
      if (el) el.classList.toggle("active", name === next);
    });
    document.querySelectorAll(".nav-tab[data-nav]").forEach((btn) => {
      const active = btn.getAttribute("data-nav") === next;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-current", active ? "page" : "false");
    });

    const title = $("topbarTitle");
    if (title) {
      title.textContent = TITLES[next];
      title.classList.toggle("view-label", next === "analyze");
    }

    toggleSidebar(false);

    if (shouldPush) {
      const targetPath = next === "interview" ? "/interview" : "/";
      const targetHash = next === "analyze" ? "#analyze" : "";
      const targetUrl = `${targetPath}${targetHash}`;
      const currentUrl = `${global.location.pathname}${global.location.hash}`;
      if (currentUrl !== targetUrl) {
        global.history.pushState({ view: next }, "", targetUrl);
      }
    }

    if (next === "interview" && global.LilaInterviewView) global.LilaInterviewView.onShow();
    if (next === "analyze" && global.LilaAnalyzeView) global.LilaAnalyzeView.onShow();
    if (next === "chat" && changed && global.LilaChatView) {
      const input = $("chatInput");
      if (input) input.focus();
    }
  }

  function navigateTo(view) {
    const target = VIEWS.includes(view) ? view : "chat";
    if (currentView === target) {
      if (target === "analyze" && global.LilaAnalyzeView) global.LilaAnalyzeView.onShow();
      if (target === "interview" && global.LilaInterviewView) global.LilaInterviewView.onShow();
      return;
    }
    setView(target, true);
  }

  function init() {
    if (global.LilaChatView) global.LilaChatView.init();
    if (global.LilaInterviewView) global.LilaInterviewView.init();
    if (global.LilaAnalyzeView) global.LilaAnalyzeView.init();
    if (global.LilaTasks) global.LilaTasks.init();

    const topVoiceBtn = $("voiceModeBtn");
    if (topVoiceBtn) topVoiceBtn.addEventListener("click", toggleVoiceMode);
    const ivVoiceBtn = $("ivVoiceModeBtn");
    if (ivVoiceBtn) ivVoiceBtn.addEventListener("click", toggleVoiceMode);

    const mobileMenuBtn = $("mobileMenuBtn");
    if (mobileMenuBtn) mobileMenuBtn.addEventListener("click", () => toggleSidebar(true));
    const backdrop = $("sidebarBackdrop");
    if (backdrop) backdrop.addEventListener("click", () => toggleSidebar(false));

    document.addEventListener("click", (event) => {
      const nav = event.target.closest("[data-nav]");
      if (!nav) return;
      event.preventDefault();
      navigateTo(nav.getAttribute("data-nav"));
    });

    global.addEventListener("popstate", () => {
      setView(routeFromLocation(), false);
    });

    updateVoiceButtons();
    if (global.LilaTasks) global.LilaTasks.refreshState();
    if (global.LilaIdleCheckin) global.LilaIdleCheckin.init();
    setView(routeFromLocation(), false);
  }

  // Expose small globals for inline-free legacy entrypoints.
  global.toggleSidebar = toggleSidebar;
  global.toggleVoiceMode = toggleVoiceMode;
  global.openInterview = () => navigateTo("interview");

  global.LilaApp = {
    init,
    navigateTo,
    setView,
    toggleVoiceMode,
    toggleSidebar,
    getVoiceMode: () => voiceModeActive,
    getCurrentView: () => currentView,
    routeFromLocation,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})(window);

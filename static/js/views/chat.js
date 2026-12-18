/* Main chat view: messaging, voice capture status, TTS playback, explicit navigation. */
(function (global) {
  "use strict";

  let isSending = false;
  let voiceInput = null;
  let welcomeTemplate = "";
  let msgCounter = 0;
  let startupGreetingText = "";
  let startupGreetingStarted = false;
  let greetingCleanup = null;

  function setGlobalSpeaking(active) {
    if (global.LilaIdleCheckin && global.LilaIdleCheckin.setSpeaking) {
      global.LilaIdleCheckin.setSpeaking(Boolean(active));
    }
  }

  function markUserActivity() {
    if (global.LilaIdleCheckin && global.LilaIdleCheckin.markActivity) {
      global.LilaIdleCheckin.markActivity();
    }
  }

  function setVoiceStatus(state, text) {
    const el = document.getElementById("chatVoiceStatus");
    if (!el) return;
    el.className = `voice-status${state && state !== "idle" ? ` ${state}` : ""}`;
    el.textContent = text || "Voice ready.";
  }

  function setGreeting() {
    const greeting = global.LilaUtils.getTimeGreeting();
    const heroEl = document.getElementById("heroGreeting");
    if (heroEl) heroEl.textContent = `${greeting}. Ready to focus?`;
  }

  function applyStartupGreetingText(text) {
    const heroEl = document.getElementById("heroGreeting");
    if (heroEl) heroEl.textContent = text;
    else if (global.LilaUtils) global.LilaUtils.showToast(text);
  }

  function waitForGreetingGesture() {
    if (greetingCleanup || startupGreetingStarted) return;
    const events = ["pointerdown", "click", "keydown"];
    const handler = () => {
      if (greetingCleanup) greetingCleanup();
      if (!startupGreetingStarted && startupGreetingText) {
        attemptGreetingSpeech(true);
      }
    };
    greetingCleanup = () => {
      events.forEach((name) => document.removeEventListener(name, handler, true));
      greetingCleanup = null;
    };
    events.forEach((name) => document.addEventListener(name, handler, true));
  }

  function attemptGreetingSpeech(fromUserGesture) {
    if (!startupGreetingText || startupGreetingStarted) return;
    if (!("speechSynthesis" in global)) {
      startupGreetingStarted = true;
      if (greetingCleanup) greetingCleanup();
      return;
    }
    if (global.LilaApp && !global.LilaApp.getVoiceMode()) return;
    setGlobalSpeaking(true);
    global.LilaUtils.speakWithBrowserTTS(startupGreetingText, {
      onStart: () => {
        startupGreetingStarted = true;
        if (greetingCleanup) greetingCleanup();
      },
      onDone: () => {
        startupGreetingStarted = true;
        if (greetingCleanup) greetingCleanup();
        setGlobalSpeaking(false);
      },
    });
    if (!fromUserGesture) {
      global.setTimeout(() => {
        if (startupGreetingStarted) return;
        const speakingNow = Boolean(global.speechSynthesis && global.speechSynthesis.speaking);
        if (speakingNow) {
          startupGreetingStarted = true;
          if (greetingCleanup) greetingCleanup();
          return;
        }
        waitForGreetingGesture();
      }, 650);
    }
  }

  function initStartupGreeting() {
    const hour = new Date().getHours();
    const salutation = hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening";
    const fallback = `${salutation}! I'm ready. What would you like to work on today?`;
    startupGreetingText = fallback;
    applyStartupGreetingText(fallback);
    // If the browser blocks autoplay TTS, the very first user gesture speaks
    // the greeting; the text was already displayed immediately above.
    waitForGreetingGesture();

    if (global.LilaApi && global.LilaApi.getGreeting) {
      global.LilaApi.getGreeting(hour).then((data) => {
        const text = (data && (data.spoken_text || data.greeting)) || fallback;
        startupGreetingText = text;
        applyStartupGreetingText(text);
        if (!startupGreetingStarted) attemptGreetingSpeech(false);
      }).catch(() => {
        if (!startupGreetingStarted) attemptGreetingSpeech(false);
      });
    } else {
      attemptGreetingSpeech(false);
    }
  }

  function appendMessage(role, markdownText, audioB64, audioMime) {
    const hero = document.getElementById("welcomeHero");
    if (hero) hero.remove();
    const scroll = document.getElementById("chatScroll");
    if (!scroll) return;

    const row = document.createElement("div");
    row.className = `msg-row ${role}`;
    row.id = `msg-row-${++msgCounter}`;

    const bodyHtml = role === "ai"
      ? global.LilaUtils.sanitizeMarkdown(markdownText)
      : global.LilaUtils.escapeHtml(markdownText);

    const wrap = document.createElement("div");
    wrap.className = "bubble-wrap";
    wrap.innerHTML = `<div class="bubble">${bodyHtml}</div>`;

    if (role === "ai") {
      const actions = document.createElement("div");
      actions.className = "msg-actions";

      const copyBtn = document.createElement("button");
      copyBtn.className = "mini-action-btn";
      copyBtn.type = "button";
      copyBtn.textContent = "Copy";
      copyBtn.addEventListener("click", () => {
        if (navigator.clipboard) {
          navigator.clipboard.writeText(markdownText || "").then(() => {
            global.LilaUtils.showToast("Copied to clipboard.");
          }).catch(() => {});
        }
      });
      actions.appendChild(copyBtn);

      if (audioB64) {
        const playBtn = document.createElement("button");
        playBtn.className = "mini-action-btn";
        playBtn.type = "button";
        playBtn.textContent = "Play Audio";
        playBtn.addEventListener("click", () => playAudio(audioB64, audioMime, ""));
        actions.appendChild(playBtn);
      }
      wrap.appendChild(actions);
    }

    const avatar = document.createElement("div");
    avatar.className = `avatar ${role}`;
    avatar.textContent = role === "ai" ? "AI" : "YOU";

    row.appendChild(avatar);
    row.appendChild(wrap);
    scroll.appendChild(row);
    scroll.scrollTop = scroll.scrollHeight;
  }

  function showTypingIndicator() {
    const hero = document.getElementById("welcomeHero");
    if (hero) hero.remove();
    const scroll = document.getElementById("chatScroll");
    if (!scroll) return;
    const row = document.createElement("div");
    row.className = "msg-row ai";
    row.id = "typingRow";
    row.innerHTML = `
      <div class="avatar ai">AI</div>
      <div class="bubble-wrap">
        <div class="bubble"><div class="typing-dots"><span></span><span></span><span></span></div></div>
      </div>`;
    scroll.appendChild(row);
    scroll.scrollTop = scroll.scrollHeight;
  }

  function removeTypingIndicator() {
    const el = document.getElementById("typingRow");
    if (el) el.remove();
  }

  function playAudio(b64, mime, fallbackText) {
    if (!global.LilaApp.getVoiceMode()) return;
    const player = document.getElementById("ttsPlayer");
    const fallback = fallbackText || "";
    let fellBack = false;

    const speakFallback = () => {
      if (fellBack) return;
      fellBack = true;
      global.LilaUtils.speakWithBrowserTTS(fallback, {
        onStart: () => {
          setGlobalSpeaking(true);
          setVoiceStatus("speaking", "Speaking...");
        },
        onDone: () => {
          setGlobalSpeaking(false);
          setVoiceStatus("idle", "Voice ready.");
        },
      });
    };

    if (b64 && player) {
      if ("speechSynthesis" in global) global.speechSynthesis.cancel();
      player.onplay = () => {
        setGlobalSpeaking(true);
        setVoiceStatus("speaking", "Speaking...");
      };
      player.onended = () => {
        player.onended = null;
        player.onerror = null;
        setGlobalSpeaking(false);
        setVoiceStatus("idle", "Voice ready.");
      };
      player.onerror = () => {
        player.onerror = null;
        player.onended = null;
        setGlobalSpeaking(false);
        if (fallback) speakFallback();
        else setVoiceStatus("idle", "Voice ready.");
      };
      player.src = `data:${mime || "audio/wav"};base64,${b64}`;
      const playPromise = player.play();
      if (playPromise && typeof playPromise.catch === "function") {
        playPromise.catch(() => {
          if (fallback) speakFallback();
          else setVoiceStatus("idle", "Voice ready.");
        });
      }
      return;
    }
    if (fallback) {
      speakFallback();
    } else {
      setVoiceStatus("idle", "Voice ready.");
    }
  }

  function sendQuick(text) {
    if (isSending) return;
    const input = document.getElementById("chatInput");
    if (input) input.value = text;
    sendMessage();
  }

  async function applyChatResponse(data) {
    appendMessage("ai", data.reply_markdown || "", data.audio_b64 || "", data.audio_mime || "");

    if (global.LilaTasks && Array.isArray(data.tasks)) {
      global.LilaTasks.applyPartial({ tasks: data.tasks });
    }

    // Chat can create, complete, remove, or undo tasks: always re-fetch the
    // authoritative active task snapshot instead of trusting stale UI state.
    const refreshPromise = global.LilaTasks
      ? global.LilaTasks.refreshState()
      : Promise.resolve();

    // Strict in-tab navigation: only explicit backend navigation commands open Interview.
    if (data.navigate_to === "interview") {
      global.LilaApp.navigateTo("interview");
    } else {
      playAudio(data.audio_b64 || "", data.audio_mime || "", data.voice_summary || "");
    }
    if (voiceInput) voiceInput.resumeListening();
    await refreshPromise;
  }

  async function sendMessage() {
    if (isSending) return;
    const input = document.getElementById("chatInput");
    const sendBtn = document.getElementById("sendBtn");
    const micBtn = document.getElementById("micBtn");
    if (!input || !sendBtn) return;
    const text = input.value.trim();
    if (!text) return;
    markUserActivity();

    // A typed/quick send while the mic is actively capturing cancels that
    // capture so it can never submit a second, duplicate message later.
    if (voiceInput && voiceInput.recording) voiceInput.pauseCapture();

    input.value = "";
    isSending = true;
    sendBtn.disabled = true;
    if (micBtn) micBtn.disabled = true;
    setVoiceStatus("thinking", "Thinking...");
    appendMessage("user", text);
    showTypingIndicator();

    try {
      const data = await global.LilaApi.sendChat(text);
      removeTypingIndicator();
      await applyChatResponse(data);
    } catch (err) {
      removeTypingIndicator();
      appendMessage("ai", `**Error:** ${(err && err.message) || "Unable to process request."}`);
      setVoiceStatus("idle", "Voice ready.");
    } finally {
      isSending = false;
      sendBtn.disabled = false;
      if (micBtn) micBtn.disabled = false;
      input.focus();
    }
  }

  function resetChat() {
    if (global.LilaApp && global.LilaApp.getCurrentView() !== "chat") {
      global.LilaApp.navigateTo("chat");
    }
    const scroll = document.getElementById("chatScroll");
    if (!scroll) return;
    if (welcomeTemplate) {
      scroll.innerHTML = welcomeTemplate;
      setGreeting();
    } else {
      scroll.querySelectorAll(".msg-row").forEach((el) => el.remove());
    }
    removeTypingIndicator();
    setVoiceStatus("idle", "Voice ready.");
  }

  function init() {
    const scroll = document.getElementById("chatScroll");
    if (scroll) welcomeTemplate = scroll.innerHTML;
    setGreeting();

    const input = document.getElementById("chatInput");
    const sendBtn = document.getElementById("sendBtn");
    if (input) {
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter" && !event.shiftKey) {
          event.preventDefault();
          sendMessage();
        }
      });
    }
    if (sendBtn) sendBtn.addEventListener("click", sendMessage);

    if (scroll) {
      scroll.addEventListener("click", (event) => {
        const quick = event.target.closest("[data-quick]");
        if (quick) {
          event.preventDefault();
          const text = quick.getAttribute("data-quick") || "";
          if (text) sendQuick(text);
        }
      });
    }

    const micBtn = document.getElementById("micBtn");
    if (micBtn) {
      voiceInput = new global.LilaVoice.VoiceInput({
        micButton: micBtn,
        onTranscript: async (text) => {
          if (input) input.value = text;
          await sendMessage();
        },
        onStateChange: (state, message) => {
          if (state === "listening" || state === "thinking") markUserActivity();
          if (state === "listening") setVoiceStatus("listening", "Listening...");
          else if (state === "thinking") setVoiceStatus("thinking", "Thinking...");
          else if (state === "error") setVoiceStatus("idle", message || "Voice input error.");
          else setVoiceStatus("idle", message || "Voice ready.");
        },
        onError: (message) => global.LilaUtils.showToast(message || "Voice input error.", true),
      });
      micBtn.addEventListener("click", () => voiceInput.toggle());
    }

    const newChatBtn = document.getElementById("newChatBtn");
    if (newChatBtn) newChatBtn.addEventListener("click", resetChat);

    setVoiceStatus("idle", "Voice ready.");
    initStartupGreeting();
  }

  function onHide() {
    if (voiceInput) voiceInput.cancel();
    const player = document.getElementById("ttsPlayer");
    if (player) {
      try { player.pause(); } catch (_err) { /* ignore */ }
    }
    if ("speechSynthesis" in global) global.speechSynthesis.cancel();
    setGlobalSpeaking(false);
    setVoiceStatus("idle", "Voice ready.");
  }

  function onVoiceModeChange(enabled) {
    if (!enabled) {
      const player = document.getElementById("ttsPlayer");
      if (player) { try { player.pause(); } catch (_err) { /* ignore */ } }
      if ("speechSynthesis" in global) global.speechSynthesis.cancel();
      if (voiceInput && (voiceInput.recording || voiceInput.thinking)) voiceInput.cancel();
      setGlobalSpeaking(false);
      setVoiceStatus("idle", "Voice output off.");
    } else {
      setVoiceStatus("idle", "Voice ready.");
    }
  }

  global.LilaChatView = {
    init,
    appendMessage,
    sendMessage,
    sendQuick,
    resetChat,
    playAudio,
    onHide,
    onVoiceModeChange,
    setVoiceStatus,
  };
})(window);

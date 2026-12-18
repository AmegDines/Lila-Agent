/* In-tab Interview Studio view: setup, live turn loop, voice capture, critique panels. */
(function (global) {
  "use strict";

  let sessionId = "";
  let currentQuestion = "";
  let turnCount = 0;
  let busy = false;
  let lastSuggestions = [];
  let lastAudioB64 = "";
  let lastAudioMime = "";
  let lastSpokenText = "";
  let voiceInput = null;
  let initialized = false;

  const esc = (value) => global.LilaUtils.escapeHtml(value);
  const $ = (id) => document.getElementById(id);

  function reactor() { return $("ivReactorStage"); }
  function audioEl() { return $("ivAudio"); }

  function setStudioState(kind, label) {
    const pill = $("ivStatePill");
    const stateLabel = $("ivStateLabel");
    if (stateLabel) stateLabel.textContent = label;
    if (!pill) return;
    pill.classList.remove("active", "thinking", "listening", "speaking", "error");
    if (kind && kind !== "idle") {
      pill.classList.add("active");
      pill.classList.add(kind);
    }
  }

  function stopAudioPlayback() {
    const audio = audioEl();
    if (audio) {
      try { audio.pause(); } catch (_err) { /* ignore */ }
    }
    if ("speechSynthesis" in global) global.speechSynthesis.cancel();
    const stage = reactor();
    if (stage) stage.classList.remove("speaking");
  }

  function speakFallback(text) {
    if (!text) {
      setStudioState("idle", "YOUR TURN — SPEAK OR TYPE RESPONSE");
      return;
    }
    global.LilaUtils.speakWithBrowserTTS(text, {
      onStart: () => {
        const stage = reactor();
        if (stage) stage.classList.add("speaking");
        setStudioState("speaking", "LILA INTERVIEWER SPEAKING...");
      },
      onDone: () => {
        const stage = reactor();
        if (stage) stage.classList.remove("speaking");
        setStudioState("idle", "YOUR TURN — SPEAK OR TYPE RESPONSE");
      },
    });
  }

  function playInterviewAudio(b64, mime, spoken) {
    if (!global.LilaApp.getVoiceMode()) {
      setStudioState("idle", "YOUR TURN — SPEAK OR TYPE RESPONSE");
      return;
    }
    const audio = audioEl();
    let fellBack = false;

    const useFallback = () => {
      if (fellBack) return;
      fellBack = true;
      if (audio) { audio.onended = null; audio.onerror = null; }
      speakFallback(spoken || "");
    };

    if (audio && b64) {
      if ("speechSynthesis" in global) global.speechSynthesis.cancel();
      audio.onplay = () => {
        const stage = reactor();
        if (stage) stage.classList.add("speaking");
        setStudioState("speaking", "AI INTERVIEWER SPEAKING...");
      };
      audio.onended = () => {
        const stage = reactor();
        if (stage) stage.classList.remove("speaking");
        setStudioState("idle", "YOUR TURN — SPEAK OR TYPE RESPONSE");
      };
      audio.onerror = () => useFallback();
      audio.src = `data:${mime || "audio/wav"};base64,${b64}`;
      const playPromise = audio.play();
      if (playPromise && typeof playPromise.catch === "function") playPromise.catch(() => useFallback());
      return;
    }
    if (spoken) useFallback();
    else setStudioState("idle", "YOUR TURN — SPEAK OR TYPE RESPONSE");
  }

  function replayAudio() {
    if (!lastAudioB64 && !lastSpokenText) return;
    if (!global.LilaApp.getVoiceMode()) {
      setStudioState("idle", "VOICE MODE OFF — TEXT MODE READY");
      global.LilaUtils.showToast("Turn Voice Mode on to replay audio.");
      return;
    }
    stopAudioPlayback();
    playInterviewAudio(lastAudioB64, lastAudioMime, lastSpokenText);
  }

  function copySuggestions() {
    if (!lastSuggestions.length) return;
    if (navigator.clipboard) {
      navigator.clipboard.writeText(lastSuggestions.map((s) => `• ${s}`).join("\n"))
        .then(() => global.LilaUtils.showToast("Copied CV suggestions."))
        .catch(() => {});
    }
  }

  function setBusy(value) {
    busy = value;
    const startBtn = $("ivStartBtn");
    const submitBtn = $("ivSubmitBtn");
    const micBtn = $("ivMicBtn");
    const answerInput = $("ivAnswerInput");
    if (startBtn) startBtn.disabled = value;
    if (submitBtn) submitBtn.disabled = value;
    if (micBtn) micBtn.disabled = value;
    if (answerInput) answerInput.disabled = value;
  }

  function showQuestionError(message) {
    const box = $("ivQuestionBox");
    if (box) box.innerHTML = `<span style="color:var(--danger);font-weight:600;">${esc(message)}</span>`;
  }

  async function loadCVOptions() {
    const sel = $("ivCvSelect");
    if (!sel) return;
    try {
      const data = await global.LilaApi.getState();
      const previous = sel.value;
      const cvs = data.cvs || [];
      sel.innerHTML = "";
      const autoOpt = document.createElement("option");
      autoOpt.value = "";
      autoOpt.textContent = "Auto-Select Best CV for JD";
      sel.appendChild(autoOpt);
      cvs.forEach((name) => {
        const opt = document.createElement("option");
        opt.value = name;
        opt.textContent = name;
        sel.appendChild(opt);
      });
      sel.value = cvs.includes(previous) ? previous : "";
    } catch (_err) {
      /* CV list is best-effort; backend reports missing CV on start. */
    }
  }

  async function callInterviewTurn(userAnswer) {
    if (busy) return;
    setBusy(true);

    const payload = {
      session_id: sessionId,
      jd_text: $("ivJdInput") ? $("ivJdInput").value : "",
      level: parseInt(($("ivLevelSelect") && $("ivLevelSelect").value) || "1", 10),
      user_answer: userAnswer || "",
      last_question: currentQuestion,
      forced_cv_name: $("ivCvSelect") ? $("ivCvSelect").value : "",
    };

    try {
      const data = await global.LilaApi.request("/api/interview/turn", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      if (data.detail) {
        showQuestionError(`Error: ${data.detail}`);
        setStudioState("error", "ERROR");
        return;
      }

      sessionId = data.session_id || sessionId;
      currentQuestion = data.next_question || "";
      turnCount += 1;
      const badge = $("ivTurnBadge");
      if (badge) badge.textContent = `Question ${turnCount}`;

      const matchCard = $("ivMatchStatus");
      if (matchCard) {
        matchCard.classList.add("visible");
        matchCard.innerHTML = `
          <div><strong>Locked CV:</strong> ${esc(data.selected_cv)}</div>
          <div style="color:var(--teal);font-weight:600;">JD Alignment: ${esc(data.match_score)}% match</div>
        `;
      }

      lastAudioB64 = data.audio_b64 || "";
      lastAudioMime = data.audio_mime || "";
      lastSpokenText = data.voice_summary || data.next_question || "";

      const replayHtml = (lastAudioB64 || lastSpokenText)
        ? `<button type="button" class="replay-btn" data-action="replay">Replay Audio</button>`
        : "";
      const box = $("ivQuestionBox");
      if (box) {
        box.innerHTML = `
          <div class="q-meta">
            <span class="q-label">Active Question ${turnCount}</span>
            ${replayHtml}
          </div>
          <div>${esc(data.next_question || "")}</div>
        `;
      }

      if (userAnswer) {
        const feedbackBox = $("ivFeedbackBox");
        if (feedbackBox) {
          feedbackBox.innerHTML = `<div class="score-badge">SCORE: ${esc(data.evaluation_score)} / 10</div><div>${esc(data.answer_feedback || "")}</div>`;
        }
      }

      const suggestions = data.cv_update_suggestions || [];
      if (suggestions.length > 0) {
        lastSuggestions = suggestions;
        const copyBtn = $("ivCopyDiffsBtn");
        if (copyBtn) copyBtn.style.display = "inline-block";
        const diffBox = $("ivCvDiffBox");
        if (diffBox) diffBox.innerHTML = suggestions.map((s) => `<div class="diff-item">${esc(s)}</div>`).join("");
      }

      if (lastAudioB64 || lastSpokenText) playInterviewAudio(lastAudioB64, lastAudioMime, lastSpokenText);
      else setStudioState("idle", "YOUR TURN — SPEAK OR TYPE RESPONSE");
    } catch (_err) {
      showQuestionError("Network error communicating with backend.");
      setStudioState("error", "ERROR");
    } finally {
      setBusy(false);
    }
  }

  async function startInterview() {
    if (busy) return;
    if (voiceInput && (voiceInput.recording || voiceInput.thinking)) voiceInput.cancel();
    const jdInput = $("ivJdInput");
    if (jdInput && !jdInput.value.trim()) {
      showQuestionError("Paste a target Job Description on the left first, sir.");
      global.LilaUtils.showToast("Paste a target Job Description first, sir.", true);
      return;
    }
    sessionId = "";
    currentQuestion = "";
    turnCount = 0;
    lastSuggestions = [];
    lastAudioB64 = "";
    lastAudioMime = "";
    lastSpokenText = "";
    const badge = $("ivTurnBadge");
    if (badge) badge.textContent = "Question 0";
    const copyBtn = $("ivCopyDiffsBtn");
    if (copyBtn) copyBtn.style.display = "none";
    const feedbackBox = $("ivFeedbackBox");
    if (feedbackBox) feedbackBox.textContent = "Answer evaluations and technical scoring will appear here after each turn.";
    const diffBox = $("ivCvDiffBox");
    if (diffBox) diffBox.textContent = "Tailored bullet-point edits to align your CV with this JD will appear automatically.";
    stopAudioPlayback();
    setStudioState("thinking", "MATCHING CV & GENERATING QUESTION 1...");
    await callInterviewTurn("");
  }

  async function submitAnswer(explicitText) {
    if (busy) return;
    const input = $("ivAnswerInput");
    const ans = (explicitText !== undefined ? explicitText : (input ? input.value : "")).trim();
    if (!ans) return;
    if (voiceInput && voiceInput.recording) voiceInput.cancel();
    if (input) input.value = "";
    stopAudioPlayback();
    setStudioState("thinking", "EVALUATING RESPONSE & UPDATING CV DIFFS...");
    await callInterviewTurn(ans);
  }

  function cancelCapture() {
    if (voiceInput) voiceInput.cancel();
    stopAudioPlayback();
  }

  function toggleVoiceAnswer() {
    if (!voiceInput || busy) return;
    const starting = !voiceInput.recording && !voiceInput.thinking;
    if (starting) {
      stopAudioPlayback();
    }
    voiceInput.toggle();
  }

  function init() {
    if (initialized) return;
    initialized = true;

    const startBtn = $("ivStartBtn");
    if (startBtn) startBtn.addEventListener("click", startInterview);
    const submitBtn = $("ivSubmitBtn");
    if (submitBtn) submitBtn.addEventListener("click", () => submitAnswer());
    const answerInput = $("ivAnswerInput");
    if (answerInput) {
      answerInput.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          submitAnswer();
        }
      });
    }
    const copyBtn = $("ivCopyDiffsBtn");
    if (copyBtn) copyBtn.addEventListener("click", copySuggestions);
    const questionBox = $("ivQuestionBox");
    if (questionBox) {
      questionBox.addEventListener("click", (event) => {
        const replay = event.target.closest('[data-action="replay"]');
        if (replay) replayAudio();
      });
    }

    const micBtn = $("ivMicBtn");
    if (micBtn) {
      voiceInput = new global.LilaVoice.VoiceInput({
        micButton: micBtn,
        onTranscript: async (text) => {
          if (busy) {
            global.LilaUtils.showToast("Please wait for the current turn to finish, sir.");
            return;
          }
          if (answerInput) answerInput.value = text;
          await submitAnswer(text);
        },
        onStateChange: (state) => {
          if (state === "listening") setStudioState("listening", "LISTENING TO YOUR ANSWER...");
          else if (state === "thinking") setStudioState("thinking", "THINKING...");
          else if (state === "error") setStudioState("error", "VOICE INPUT ERROR");
          else if (state === "idle") {
            if (!busy && !(audioEl() && !audioEl().paused)) {
              setStudioState("idle", turnCount > 0 ? "YOUR TURN — SPEAK OR TYPE RESPONSE" : "PASTE A JD AND INITIALIZE SESSION");
            }
          }
        },
        onError: (message) => {
          global.LilaUtils.showToast(message || "Voice input error.", true);
        },
      });
      micBtn.addEventListener("click", toggleVoiceAnswer);
    }

    const audio = audioEl();
    if (audio) {
      audio.addEventListener("play", () => {
        const stage = reactor();
        if (stage) stage.classList.add("speaking");
        setStudioState("speaking", "AI INTERVIEWER SPEAKING...");
      });
    }

    setStudioState("idle", "PASTE A JD AND INITIALIZE SESSION");
  }

  function onShow() {
    loadCVOptions();
  }

  function onHide() {
    cancelCapture();
  }

  function onVoiceModeChange(enabled) {
    if (!enabled) {
      cancelCapture();
      setStudioState("idle", turnCount > 0 ? "VOICE MODE OFF — TEXT MODE READY" : "VOICE MODE OFF — TEXT MODE READY");
    }
  }

  function getSessionId() {
    return sessionId;
  }

  global.LilaInterviewView = {
    init,
    onShow,
    onHide,
    onVoiceModeChange,
    startInterview,
    submitAnswer,
    replayAudio,
    copySuggestions,
    loadCVOptions,
    cancelCapture,
    getSessionId,
    setStudioState,
  };
})(window);

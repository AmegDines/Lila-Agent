/* Voice input controller with Web Audio VAD, automatic silence detection,
 * automatic stop/submit, and silent discard of empty/silent captures.
 *
 * - MediaRecorder path: AnalyserNode RMS check every 100ms. Four seconds of
 *   silence ends the current utterance; the mic resumes after the response.
 * - Silence/empty captures are discarded without calling the STT endpoint.
 */
(function (global) {
  "use strict";

  const SILENCE_MS = 4000;
  const SILENCE_TRAILING_MS = 350;   // trailing buffer after silence before stop
  const MIN_CLIP_MS = 500;           // discard sub-0.5s accidental captures
  const MAX_RECORD_MS = 15000;       // hard safety cap on long speech
  const NO_SPEECH_MS = 4000;
  const VAD_INTERVAL_MS = 100;       // live volume sampling interval
  const VAD_RMS_THRESHOLD = 0.018;   // minimum normalized RMS for real speech
  const VAD_MIN_VOICED_FRAMES = 2;   // ignore single-frame clicks/pops
  const NO_SPEECH_MESSAGE = "Listening stopped after 4 seconds of silence.";

  function measureRms(analyser, buffer) {
    analyser.getByteTimeDomainData(buffer);
    let sum = 0;
    for (let i = 0; i < buffer.length; i += 1) {
      const sample = (buffer[i] - 128) / 128;
      sum += sample * sample;
    }
    return Math.sqrt(sum / buffer.length);
  }

  function isVoiceOffCommand(text) {
    let normalized = String(text || "")
      .toLowerCase()
      .replace(/[^a-z\s]/g, " ")
      .replace(/\s+/g, " ")
      .trim();
    normalized = normalized.replace(/^(?:(?:hey|hi)\s+)?(?:lyla|laila|lila)\s+/, "");
    return ["mic off", "go to sleep", "stop listening"].includes(normalized);
  }

  class VoiceInput {
    constructor(options) {
      const opts = options || {};
      this.micButton = opts.micButton || null;
      this.onTranscript = opts.onTranscript || (async () => {});
      this.onStateChange = opts.onStateChange || (() => {});
      this.onError = opts.onError || (() => {});
      this.silenceMs = opts.silenceMs || SILENCE_MS;
      this.maxRecordMs = opts.maxRecordMs || MAX_RECORD_MS;
      this.noSpeechMs = opts.noSpeechMs || NO_SPEECH_MS;

      this.recording = false;
      this.thinking = false;
      this.stopping = false;
      this.source = null;
      this.recognition = null;
      this.mediaRecorder = null;
      this.stream = null;
      this.audioContext = null;
      this.analyser = null;
      this.audioChunks = [];
      this.finalTranscript = "";
      this.interimTranscript = "";
      this.latestTranscript = "";
      this.speechStarted = false;
      this.voicedFrames = 0;
      this.lastVoiceAt = 0;
      this.maxRms = 0;
      this.recordStartedAt = 0;
      this.trailingScheduled = false;
      this.submitted = false;
      this.timers = {};
      this._runId = 0;
      this.manualMuted = false;
      this.micEnabled = true;
      this._bindFirstGesture();
    }

    _setTimer(name, fn, delay) {
      this._clearTimer(name);
      this.timers[name] = global.setTimeout(fn, delay);
    }

    _clearTimer(name) {
      const id = this.timers[name];
      if (id !== undefined && id !== null) {
        global.clearTimeout(id);
        global.clearInterval(id);
        delete this.timers[name];
      }
    }

    _clearAllTimers() {
      Object.keys(this.timers).forEach((name) => this._clearTimer(name));
    }

    _emitState(state, message) {
      try {
        this.onStateChange(state, message || "");
      } catch (_err) { /* ignore UI callback errors */ }
    }

    _bindFirstGesture() {
      const unlock = (event) => {
        if (this.recording || this.thinking || this.manualMuted) return;
        if (this.micButton && event.target && this.micButton.contains(event.target)) return;
        this._clearFirstGesture();
        this._startActiveListening();
      };
      this.firstGestureHandler = unlock;
      document.addEventListener("pointerdown", unlock, true);
      document.addEventListener("keydown", unlock, true);
      ["ttsPlayer", "ivAudio"].forEach((id) => {
        const player = document.getElementById(id);
        if (player) player.addEventListener("play", () => this._pauseForTts());
      });
      document.addEventListener("visibilitychange", () => {
        if (document.hidden && this.recording) this._pauseForTts();
        else if (!document.hidden && this.micEnabled && !this.manualMuted && !this.recording && !this.thinking) {
          this._scheduleListening(this._runId);
        }
      });
      this._emitState("idle", "Click anywhere or tap the mic to start listening.");
    }

    _clearFirstGesture() {
      if (!this.firstGestureHandler) return;
      document.removeEventListener("pointerdown", this.firstGestureHandler, true);
      document.removeEventListener("keydown", this.firstGestureHandler, true);
      this.firstGestureHandler = null;
    }

    _startActiveListening() {
      this._clearFirstGesture();
      if (!this.manualMuted && this.micEnabled && !this.recording && !this.thinking) this.start();
    }

    _pauseForTts() {
      if (!this.recording || !this.micEnabled || this.manualMuted) return;
      this._runId += 1;
      this._clearAllTimers();
      this._abortCaptureHandles();
      this.audioChunks = [];
      this._cleanupAudio();
      this._resetCore();
      this._resetMicUI();
      this._emitState("thinking", "Speaking...");
      this._scheduleListening(this._runId);
    }

    _scheduleListening(runId) {
      if (!this.micEnabled || this.manualMuted || runId !== this._runId || document.hidden) return;
      if (this._ttsIsActive()) {
        this._setTimer("resumeListening", () => this._scheduleListening(runId), 100);
        return;
      }
      this._setTimer("resumeListening", () => {
        if (!this.micEnabled || this.manualMuted || runId !== this._runId || document.hidden) return;
        if (this._ttsIsActive()) {
          this._scheduleListening(runId);
          return;
        }
        this.start();
      }, 300);
    }

    _stopListening(message) {
      this.manualMuted = true;
      this.micEnabled = false;
      this._clearFirstGesture();
      this._runId += 1;
      this._clearAllTimers();
      this._abortCaptureHandles();
      this.audioChunks = [];
      this._cleanupAudio();
      this._resetCore();
      this._resetMicUI();
      this._emitState("idle", message || "Microphone stopped.");
    }

    _resetMicUI() {
      if (!this.micButton) return;
      this.micButton.classList.remove("recording");
      this.micButton.setAttribute("aria-pressed", "false");
    }

    _setListeningUI() {
      if (this.micButton) {
        this.micButton.classList.add("recording");
        this.micButton.setAttribute("aria-pressed", "true");
      }
      this._emitState("listening", "Listening...");
      this.timers.ttsMonitor = global.setInterval(() => {
        if (this.recording && (document.hidden || this._ttsIsActive())) this._pauseForTts();
      }, 100);
    }

    _setThinkingUI() {
      this._resetMicUI();
      this._emitState("thinking", "Thinking...");
    }

    _resetCore() {
      this.recording = false;
      this.thinking = false;
      this.stopping = false;
      this.submitted = true;
      this.source = null;
      this.speechStarted = false;
      this.voicedFrames = 0;
      this.lastVoiceAt = 0;
      this.maxRms = 0;
      this.recordStartedAt = 0;
      this.trailingScheduled = false;
      this.finalTranscript = "";
      this.interimTranscript = "";
      this.latestTranscript = "";
    }

    _cleanupAudio() {
      if (this.audioContext) {
        try { this.audioContext.close(); } catch (_err) { /* ignore */ }
        this.audioContext = null;
      }
      this.analyser = null;
      if (this.stream) {
        try { this.stream.getTracks().forEach((track) => track.stop()); } catch (_err) { /* ignore */ }
        this.stream = null;
      }
    }

    _abortCaptureHandles() {
      const rec = this.recognition;
      this.recognition = null;
      if (rec) {
        rec.onstart = null;
        rec.onspeechstart = null;
        rec.onresult = null;
        rec.onerror = null;
        rec.onend = null;
        try { rec.abort(); } catch (_err) { /* ignore */ }
      }
      const recorder = this.mediaRecorder;
      this.mediaRecorder = null;
      if (recorder) {
        recorder.ondataavailable = null;
        recorder.onstop = null;
        try {
          if (recorder.state !== "inactive") recorder.stop();
        } catch (_err) { /* ignore */ }
      }
    }

    _fail(message) {
      const text = message || "Voice input error.";
      this.micEnabled = false;
      this.manualMuted = true;
      this._runId += 1;
      this._clearAllTimers();
      this._clearFirstGesture();
      this._abortCaptureHandles();
      this.audioChunks = [];
      this._cleanupAudio();
      this._resetCore();
      this._resetMicUI();
      this._emitState("error", text);
      try { this.onError(text); } catch (_err) { /* ignore */ }
    }

    _discardCapture(message) {
      this._stopListening(message || NO_SPEECH_MESSAGE);
    }

    async toggle() {
      if (this.recording) {
        this.manualMuted = true;
        this.micEnabled = false;
        this.stopAndSubmit();
        return;
      }
      if (this.thinking) {
        this._stopListening("Microphone stopped.");
        return;
      }
      this.manualMuted = false;
      this.micEnabled = true;
      this._startActiveListening();
    }

    pauseCapture() {
      if (!this.recording) return;
      this._runId += 1;
      this._clearAllTimers();
      this._abortCaptureHandles();
      this.audioChunks = [];
      this._cleanupAudio();
      this._resetCore();
      this._resetMicUI();
      this._emitState("thinking", "Sending your message...");
    }

    resumeListening() {
      this._scheduleListening(this._runId);
    }

    _ttsIsActive() {
      const players = ["ttsPlayer", "ivAudio"].map((id) => document.getElementById(id));
      if (players.some((player) => player && !player.paused && !player.ended)) return true;
      const synthesis = global.speechSynthesis;
      return Boolean(synthesis && (synthesis.speaking || synthesis.pending));
    }

    async start() {
      if (this.recording || this.thinking) return;
      this._runId += 1;
      const runId = this._runId;
      this.submitted = false;
      this.stopping = false;
      this.speechStarted = false;
      this.voicedFrames = 0;
      this.lastVoiceAt = 0;
      this.maxRms = 0;
      this.recordStartedAt = 0;
      this.trailingScheduled = false;
      this.finalTranscript = "";
      this.interimTranscript = "";
      this.latestTranscript = "";

      const AudioCtx = global.AudioContext || global.webkitAudioContext;
      const canRecord = Boolean(
        global.navigator &&
        global.navigator.mediaDevices &&
        global.navigator.mediaDevices.getUserMedia &&
        typeof global.MediaRecorder !== "undefined" &&
        AudioCtx
      );
      if (canRecord) {
        await this._startMediaRecorder(runId);
        return;
      }
      this._startSpeechRecognition(runId);
    }

    /* ---------------- MediaRecorder + Web Audio VAD path ---------------- */

    async _startMediaRecorder(runId) {
      let stream;
      try {
        stream = await global.navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          },
        });
      } catch (_err) {
        if (runId === this._runId) this._fail("Microphone permission denied or unavailable.");
        return;
      }
      if (runId !== this._runId) {
        try { stream.getTracks().forEach((track) => track.stop()); } catch (_err) { /* ignore */ }
        return;
      }
      this.stream = stream;

      const mimeTypes = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"];
      const supported = mimeTypes.find((type) => (
        global.MediaRecorder.isTypeSupported && global.MediaRecorder.isTypeSupported(type)
      ));
      let recorder;
      try {
        recorder = supported
          ? new global.MediaRecorder(stream, { mimeType: supported })
          : new global.MediaRecorder(stream);
      } catch (_err) {
        this._fail("Could not initialize audio recording.");
        return;
      }

      this.source = "media";
      this.mediaRecorder = recorder;
      this.audioChunks = [];
      this.recording = true;
      this.thinking = false;
      this.submitted = false;
      this.stopping = false;
      this.speechStarted = false;
      this.voicedFrames = 0;
      this.lastVoiceAt = 0;
      this.maxRms = 0;
      this.recordStartedAt = Date.now();
      this.trailingScheduled = false;

      recorder.ondataavailable = (event) => {
        if (event.data && event.data.size > 0) this.audioChunks.push(event.data);
      };
      recorder.onstop = () => {
        if (runId !== this._runId) return;
        this._handleMediaStop();
      };

      this._setListeningUI();
      try {
        recorder.start(200);
      } catch (_err) {
        this._fail("Could not start audio recording.");
        return;
      }

      if (!this._startSilenceMonitor(stream, runId)) {
        this._fail("Could not initialize microphone voice detection.");
        return;
      }

      this._setTimer("noSpeech", () => {
        if (runId !== this._runId || !this.recording || this.speechStarted) return;
        this._discardCapture(NO_SPEECH_MESSAGE);
      }, this.noSpeechMs);
      this._setTimer("max", () => {
        if (runId === this._runId && this.recording) this.stopAndSubmit();
      }, this.maxRecordMs);
    }

    _startSilenceMonitor(stream, runId) {
      const AudioCtx = global.AudioContext || global.webkitAudioContext;
      if (!AudioCtx) return false;
      try {
        const ctx = new AudioCtx();
        this.audioContext = ctx;
        if (ctx.state === "suspended" && ctx.resume) {
          const resumePromise = ctx.resume();
          if (resumePromise && typeof resumePromise.catch === "function") {
            resumePromise.catch(() => {});
          }
        }
        const source = ctx.createMediaStreamSource(stream);
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 1024;
        analyser.smoothingTimeConstant = 0.2;
        source.connect(analyser);
        this.analyser = analyser;

        const buffer = new Uint8Array(analyser.fftSize);
        const silenceMs = this.silenceMs;
        const monitor = global.setInterval(() => {
          if (!this.recording || runId !== this._runId || !this.analyser) return;
          const rms = measureRms(this.analyser, buffer);
          const now = Date.now();
          if (rms > this.maxRms) this.maxRms = rms;

          if (rms >= VAD_RMS_THRESHOLD) {
            // Voice resumed: cancel any pending trailing-buffer finalize.
            this._clearTimer("trailing");
            this.trailingScheduled = false;
            if (!this.speechStarted) {
              this.voicedFrames += 1;
              if (this.voicedFrames >= VAD_MIN_VOICED_FRAMES) {
                this.speechStarted = true;
                this.lastVoiceAt = now;
                this._clearTimer("noSpeech");
              }
            } else {
              this.lastVoiceAt = now;
            }
          } else if (!this.speechStarted) {
            this.voicedFrames = 0;
          } else if ((now - this.lastVoiceAt) >= silenceMs) {
            // Continuous silence after real speech: wait a short trailing
            // buffer, then finalize and auto-submit without manual Stop.
            if (!this.trailingScheduled) {
              this.trailingScheduled = true;
              this._setTimer("trailing", () => {
                if (runId !== this._runId || !this.recording) return;
                this.trailingScheduled = false;
                this.stopAndSubmit();
              }, SILENCE_TRAILING_MS);
            }
          }
        }, VAD_INTERVAL_MS);
        this.timers.monitor = monitor;
        return true;
      } catch (_err) {
        this.analyser = null;
        return false;
      }
    }

    stopAndSubmit() {
      if (!this.recording) return;
      const source = this.source;
      const transcript = (this.latestTranscript || this.finalTranscript || "").trim();

      // Never submit a silent/empty/too-short capture to Whisper.
      if (source === "media" && (
        !this.speechStarted ||
        this.maxRms < VAD_RMS_THRESHOLD ||
        (this.recordStartedAt && (Date.now() - this.recordStartedAt) < MIN_CLIP_MS)
      )) {
        this._discardCapture(NO_SPEECH_MESSAGE);
        return;
      }
      if (source === "speech" && !this.speechStarted && !transcript) {
        this._discardCapture(NO_SPEECH_MESSAGE);
        return;
      }

      this.recording = false; // immediately prevents duplicate stop/submit
      this._clearAllTimers();
      this._setThinkingUI();

      if (source === "media") {
        this.thinking = true;
        const recorder = this.mediaRecorder;
        if (recorder && recorder.state !== "inactive") {
          try {
            recorder.stop();
          } catch (_err) {
            this._handleMediaStop();
          }
        } else {
          this._handleMediaStop();
        }
        return;
      }

      if (source === "speech") {
        this.thinking = true;
        this.stopping = true;
        this._stopSpeechRecognition();
      }
    }

    async _handleMediaStop() {
      const runId = this._runId;
      const recorder = this.mediaRecorder;
      const mime = (recorder && recorder.mimeType) || "audio/webm";
      const chunks = this.audioChunks.slice();
      this.audioChunks = [];
      this.mediaRecorder = null;
      this.source = null;
      this._cleanupAudio();

      const blob = new Blob(chunks, { type: mime });
      const clipMs = this.recordStartedAt ? (Date.now() - this.recordStartedAt) : 0;
      // Strict client gate: discard sub-0.5s takes and near-zero RMS energy
      // before any network request so Whisper never sees silent audio.
      if (
        !blob.size ||
        !this.speechStarted ||
        this.maxRms < VAD_RMS_THRESHOLD ||
        (clipMs && clipMs < MIN_CLIP_MS)
      ) {
        this._discardCapture(NO_SPEECH_MESSAGE);
        return;
      }
      const ext = mime.includes("mp4") ? "mp4" : "webm";
      this.thinking = true;
      this._setThinkingUI();
      try {
        const data = await global.LilaApi.transcribeAudio(blob, `voice.${ext}`);
        if (runId !== this._runId) return;
        const text = ((data && data.transcript) || "").trim();
        if (!data || data.no_speech || !text) {
          this._discardCapture((data && data.message) || NO_SPEECH_MESSAGE);
          return;
        }
        if (isVoiceOffCommand(text)) {
          this._stopListening("Microphone stopped.");
          return;
        }
        this.submitted = true;
        await this.onTranscript(text);
        this._scheduleListening(runId);
      } catch (err) {
        if (runId === this._runId) {
          this._fail(err && err.message ? err.message : "Transcription failed.");
        }
      } finally {
        this.thinking = false;
      }
    }

    /* ---------------- SpeechRecognition path ---------------- */

    _startSpeechRecognition(runId) {
      const SpeechRec = global.SpeechRecognition || global.webkitSpeechRecognition;
      if (!SpeechRec) {
        this._fail("Voice input is not supported in this browser.");
        return;
      }
      let rec;
      try {
        rec = new SpeechRec();
      } catch (_err) {
        this._fail("Could not initialize speech recognition.");
        return;
      }
      rec.lang = "en-IN";
      rec.continuous = false;      // never keep an open continuous mic loop
      rec.interimResults = true;   // partial text lets us reset the silence timer
      rec.maxAlternatives = 1;

      this.source = "speech";
      this.recognition = rec;
      this.recording = true;
      this.thinking = false;
      this.stopping = false;
      this.submitted = false;
      this.speechStarted = false;
      this.finalTranscript = "";
      this.interimTranscript = "";
      this.latestTranscript = "";

      rec.onstart = () => {
        if (runId === this._runId) this._setListeningUI();
      };
      rec.onspeechstart = () => {
        if (runId !== this._runId || !this.recording) return;
        this.speechStarted = true;
        this._clearTimer("noSpeech");
        this._scheduleSilenceStop(runId);
      };
      rec.onresult = (event) => {
        if (runId !== this._runId || this.submitted || this.source !== "speech") return;
        if (!this.recording && !this.stopping) return;
        let interim = "";
        let finalText = "";
        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          const result = event.results[i];
          const transcript = (result[0] && result[0].transcript) || "";
          if (result.isFinal) finalText += transcript;
          else interim += transcript;
        }
        if (finalText.trim()) {
          this.finalTranscript = `${this.finalTranscript} ${finalText}`.trim();
        }
        this.interimTranscript = interim.trim();
        const combined = `${this.finalTranscript} ${this.interimTranscript}`.trim();
        if (!combined) return;

        this.latestTranscript = combined;
        this.speechStarted = true;
        this._clearTimer("noSpeech");
        if (this.stopping) {
          // Final/partial result arrived after .stop(): submit immediately.
          this._submitSpeechTranscript(combined);
          return;
        }
        this._scheduleSilenceStop(runId);
      };
      rec.onerror = (event) => {
        if (runId !== this._runId) return;
        const code = event && event.error;
        if (code === "aborted" || code === "no-speech") return;
        this._fail(`Voice input error: ${code || "unavailable"}`);
      };
      rec.onend = () => {
        if (runId !== this._runId) return;
        this._onRecognitionEnd(rec);
      };

      this._setListeningUI();
      try {
        rec.start();
      } catch (_err) {
        this._fail("Could not start speech recognition.");
        return;
      }
      this._setTimer("noSpeech", () => {
        if (runId !== this._runId || !this.recording || this.speechStarted) return;
        this._discardCapture(NO_SPEECH_MESSAGE);
      }, this.noSpeechMs);
      this._setTimer("max", () => {
        if (runId === this._runId && this.recording) this.stopAndSubmit();
      }, this.maxRecordMs);
    }

    _scheduleSilenceStop(runId) {
      if (!this.recording || this.submitted) return;
      this._setTimer("silence", () => {
        if (runId === this._runId && this.recording && !this.submitted) {
          this.stopAndSubmit();
        }
      }, this.silenceMs);
    }

    _stopSpeechRecognition() {
      const rec = this.recognition;
      const transcript = (this.latestTranscript || this.finalTranscript || "").trim();
      if (rec) {
        try { rec.stop(); } catch (_err) { /* onend may not fire */ }
      }
      if (transcript) {
        // Immediately submit the known final/partial transcript after auto-stop.
        this._submitSpeechTranscript(transcript);
        return;
      }
      const runId = this._runId;
      // Wait briefly for a final result; otherwise discard the empty capture.
      this._setTimer("speechEndFallback", () => {
        if (runId !== this._runId || this.submitted) return;
        const finalText = (this.latestTranscript || this.finalTranscript || "").trim();
        if (finalText) {
          this._submitSpeechTranscript(finalText);
          return;
        }
        this._discardCapture(NO_SPEECH_MESSAGE);
      }, 600);
    }

    _onRecognitionEnd(rec) {
      if (this.recognition && this.recognition !== rec) return;
      if (this.recognition === rec) this.recognition = null;
      if (this.submitted) return;
      const transcript = (this.latestTranscript || this.finalTranscript || "").trim();
      if (this.source === "speech" && transcript) {
        this._submitSpeechTranscript(transcript);
        return;
      }
      if (this.source === "speech") {
        this._discardCapture(NO_SPEECH_MESSAGE);
      }
    }

    async _submitSpeechTranscript(text) {
      const clean = String(text || "").trim();
      if (!clean) {
        this._discardCapture(NO_SPEECH_MESSAGE);
        return;
      }
      if (this.submitted) return;
      this.submitted = true;
      this.recording = false;
      this.thinking = true;
      this.stopping = false;
      this._clearAllTimers();
      this.recognition = null;
      this.source = null;
      this._cleanupAudio();
      this._setThinkingUI();
      try {
        if (isVoiceOffCommand(clean)) {
          this._stopListening("Microphone stopped.");
          return;
        }
        await this.onTranscript(clean);
        this._scheduleListening(this._runId);
      } catch (err) {
        this._fail(err && err.message ? err.message : "Unable to send voice input.");
      } finally {
        this.thinking = false;
      }
    }

    cancel() {
      this.manualMuted = true;
      this.micEnabled = false;
      this._clearFirstGesture();
      this._runId += 1;
      this._clearAllTimers();
      this._abortCaptureHandles();
      this.audioChunks = [];
      this._cleanupAudio();
      this._resetCore();
      this._resetMicUI();
      this._emitState("idle", "Voice ready.");
    }
  }

  global.LilaVoice = {
    VoiceInput,
    SILENCE_MS,
    SILENCE_TRAILING_MS,
    MIN_CLIP_MS,
    NO_SPEECH_MS,
    VAD_RMS_THRESHOLD,
  };
})(window);

/* Sidebar / workspace tasks, goals, CV vault, and status. */
(function (global) {
  "use strict";

  const esc = (value) => global.LilaUtils.escapeHtml(value);
  let state = { tasks: null, goals: null, cvs: null, canUndo: false, lastCompletedTitle: "", today: "" };
  const pendingActions = new Set();

  function dedupeTasksById(tasks) {
    const seen = new Set();
    const unique = [];
    (Array.isArray(tasks) ? tasks : []).forEach((task) => {
      if (!task || task.id === undefined || task.id === null) return;
      if (task.status === "completed") return;
      const key = String(task.id);
      if (seen.has(key)) return;
      seen.add(key);
      unique.push(task);
    });
    return unique;
  }

  function renderTasks(tasks) {
    const list = document.getElementById("taskList");
    const count = document.getElementById("taskCount");
    const dateLabel = document.getElementById("taskDateLabel");
    if (dateLabel && state.today) dateLabel.textContent = global.LilaDates.formatDisplay(state.today);
    if (!list) return;

    // Always clear the container before painting a fresh server snapshot.
    list.innerHTML = "";
    const uniqueTasks = dedupeTasksById(tasks);
    if (uniqueTasks.length === 0) {
      if (count) count.textContent = "0";
      list.innerHTML = `<span class="empty-note">No tasks scheduled for today.</span>`;
      return;
    }
    if (count) count.textContent = String(uniqueTasks.length);
    list.innerHTML = uniqueTasks.map((task) => `
      <div class="task-item ${task.status === "completed" ? "done" : ""}" data-task-id="${esc(task.id)}">
        <label class="task-main">
          <input type="checkbox" ${task.status === "completed" ? "checked" : ""} data-task-toggle="${esc(task.id)}" />
          <div>
            <div class="task-text">${esc(task.title)}</div>
            <div class="task-meta">
              <span class="prio-pill">P${esc(task.priority_rank)}</span>
              <span class="mins-pill">${esc(task.estimated_mins || 45)}m</span>
            </div>
          </div>
        </label>
        <button class="del-btn" data-task-delete="${esc(task.id)}" title="Delete task" aria-label="Delete task">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/></svg>
        </button>
      </div>`).join("");
  }

  function renderGoals(goals) {
    const list = document.getElementById("goalList");
    const count = document.getElementById("goalCount");
    if (!list) return;
    if (!goals || goals.length === 0) {
      if (count) count.textContent = "0";
      list.innerHTML = `<span class="empty-note">No weekly goals set yet.</span>`;
      return;
    }
    if (count) count.textContent = String(goals.length);
    list.innerHTML = goals.map((goal) => `
      <div class="goal-pill">
        <div>
          <strong>${esc(goal.goal_text)}</strong>
          <span class="goal-hours">Target: ${esc(goal.target_hours)} hrs/wk</span>
        </div>
        <button class="del-btn" data-goal-delete="${esc(goal.id)}" title="Delete goal" aria-label="Delete goal">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/></svg>
        </button>
      </div>`).join("");
  }

  function renderCVs(cvs) {
    const list = document.getElementById("cvList");
    const count = document.getElementById("cvCount");
    if (!list) return;
    if (!cvs || cvs.length === 0) {
      if (count) count.textContent = "0";
      list.innerHTML = `<span class="empty-note">Upload PDF, DOCX, TXT, or MD resumes.</span>`;
      return;
    }
    if (count) count.textContent = String(cvs.length);
    list.innerHTML = cvs.map((name) => `
      <div class="cv-chip">
        <span class="cv-name" title="${esc(name)}">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
          ${esc(name)}
        </span>
        <button class="del-btn" data-cv-delete="${esc(name)}" title="Remove CV" aria-label="Remove CV">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/></svg>
        </button>
      </div>`).join("");
  }

  function renderUndo() {
    const btn = document.getElementById("undoBtn");
    if (!btn) return;
    btn.hidden = !state.canUndo;
    btn.title = state.lastCompletedTitle ? `Undo completing: ${state.lastCompletedTitle}` : "Undo last completion";
  }

  function renderAll() {
    renderTasks(state.tasks);
    renderGoals(state.goals);
    renderCVs(state.cvs);
    renderUndo();
  }

  async function refreshStatus() {
    try {
      const status = await global.LilaApi.getStatus();
      const pill = document.getElementById("sandboxPill");
      if (!pill) return;
      const providers = [];
      if (status.groq_configured) providers.push("Groq");
      if (status.gemini_configured) providers.push("Gemini");
      const label = providers.length ? `Sandbox · ${providers.join(" + ")}` : "Sandbox · No AI Key";
      const span = pill.querySelector("span");
      if (span) span.textContent = label;
    } catch (_err) {
      /* status pill is best-effort */
    }
  }

  async function refreshState() {
    try {
      // /api/tasks is the authoritative active-task snapshot; /api/state
      // supplies goals, CVs, and undo metadata. Both bypass HTTP cache.
      const [data, taskData] = await Promise.all([
        global.LilaApi.getState(),
        global.LilaApi.getTasks().catch(() => null),
      ]);
      const serverTasks = taskData && Array.isArray(taskData.tasks)
        ? taskData.tasks
        : (data.tasks || []);
      state = {
        tasks: serverTasks,
        goals: data.goals || [],
        cvs: data.cvs || [],
        canUndo: Boolean(data.can_undo),
        lastCompletedTitle: data.last_completed_title || "",
        today: data.today || (taskData && taskData.start) || global.LilaDates.todayISO(),
      };
      renderAll();
      refreshStatus();
      return data;
    } catch (_err) {
      global.LilaUtils.showToast("Failed to sync workspace state.", true);
      return null;
    }
  }

  function applyPartial(data) {
    if (!data) return;
    if (Array.isArray(data.tasks)) state.tasks = data.tasks;
    if (Array.isArray(data.goals)) state.goals = data.goals;
    if (data.can_undo !== undefined) state.canUndo = Boolean(data.can_undo);
    if (data.last_completed_title !== undefined) state.lastCompletedTitle = data.last_completed_title || "";
    renderAll();
  }

  async function toggleTask(taskId, completed) {
    const key = `toggle:${taskId}`;
    if (pendingActions.has(key)) return;
    pendingActions.add(key);
    const target = document.querySelector(`[data-task-toggle="${String(taskId).replace(/"/g, "")}"]`);
    if (target) target.disabled = true;
    try {
      const data = await global.LilaApi.toggleTask(taskId, completed);
      if (completed && data.completed_task) {
        const title = data.completed_task.title;
        state.canUndo = true;
        state.lastCompletedTitle = title;
        global.LilaUtils.showToast(`Completed "${title}". Say or type "undo" to restore.`);
      }
      await refreshState();
    } catch (err) {
      global.LilaUtils.showToast(err.message || "Could not update task.", true);
      await refreshState();
    } finally {
      pendingActions.delete(key);
    }
  }

  async function deleteTask(taskId) {
    const key = `delete:${taskId}`;
    if (pendingActions.has(key)) return;
    pendingActions.add(key);
    try {
      await global.LilaApi.deleteTask(taskId);
      global.LilaUtils.showToast("Task removed.");
      await refreshState();
    } catch (err) {
      global.LilaUtils.showToast(err.message || "Could not delete task.", true);
      await refreshState();
    } finally {
      pendingActions.delete(key);
    }
  }

  async function deleteGoal(goalId) {
    try {
      await global.LilaApi.deleteGoal(goalId);
      global.LilaUtils.showToast("Weekly goal removed.");
      await refreshState();
    } catch (err) {
      global.LilaUtils.showToast(err.message || "Could not delete goal.", true);
    }
  }

  async function deleteCV(filename) {
    try {
      const data = await global.LilaApi.deleteCV(filename);
      state.cvs = data.cvs || [];
      renderCVs(state.cvs);
      global.LilaUtils.showToast(`Removed ${filename} from CV Vault.`);
    } catch (err) {
      global.LilaUtils.showToast(err.message || "Could not remove CV.", true);
    }
  }

  async function uploadCV(file) {
    if (!file) return;
    try {
      const data = await global.LilaApi.uploadCV(file);
      global.LilaUtils.showToast(`Uploaded ${data.filename}`);
      if (global.LilaChatView) {
        global.LilaChatView.appendMessage("ai", `Stored **${data.filename}** securely in your local CV Vault.`);
      }
      state.cvs = data.cvs || [];
      renderCVs(state.cvs);
    } catch (err) {
      global.LilaUtils.showToast(err.message || "CV upload failed.", true);
    }
  }

  async function undoLastTask() {
    const key = "undo";
    if (pendingActions.has(key)) return;
    const btn = document.getElementById("undoBtn");
    pendingActions.add(key);
    if (btn) btn.disabled = true;
    try {
      const data = await global.LilaApi.undoTask();
      if (data.restored_task) {
        const title = data.restored_task.title;
        global.LilaUtils.showToast(`Restored "${title}".`);
        if (global.LilaChatView) {
          global.LilaChatView.appendMessage("ai", `Restored **${title}** to your active tasks.`);
        }
      } else {
        global.LilaUtils.showToast("There is no completed task to undo.");
      }
      await refreshState();
    } catch (err) {
      global.LilaUtils.showToast(err.message || "Could not undo task.", true);
      await refreshState();
    } finally {
      pendingActions.delete(key);
      if (btn) btn.disabled = false;
    }
  }

  function init() {
    const taskList = document.getElementById("taskList");
    if (taskList) {
      taskList.addEventListener("change", (event) => {
        const target = event.target;
        if (target && target.matches("[data-task-toggle]")) {
          toggleTask(target.getAttribute("data-task-toggle"), target.checked);
        }
      });
      taskList.addEventListener("click", (event) => {
        const btn = event.target.closest("[data-task-delete]");
        if (btn) deleteTask(btn.getAttribute("data-task-delete"));
      });
    }
    const goalList = document.getElementById("goalList");
    if (goalList) {
      goalList.addEventListener("click", (event) => {
        const btn = event.target.closest("[data-goal-delete]");
        if (btn) deleteGoal(btn.getAttribute("data-goal-delete"));
      });
    }
    const cvList = document.getElementById("cvList");
    if (cvList) {
      cvList.addEventListener("click", (event) => {
        const btn = event.target.closest("[data-cv-delete]");
        if (btn) deleteCV(btn.getAttribute("data-cv-delete"));
      });
    }
    const cvInput = document.getElementById("cvInput");
    if (cvInput) {
      cvInput.addEventListener("change", (event) => {
        const file = event.target.files && event.target.files[0];
        event.target.value = "";
        uploadCV(file);
      });
    }
    const undoBtn = document.getElementById("undoBtn");
    if (undoBtn) undoBtn.addEventListener("click", undoLastTask);
  }

  global.LilaTasks = {
    init,
    refreshState,
    refreshStatus,
    renderAll,
    applyPartial,
    toggleTask,
    deleteTask,
    deleteGoal,
    deleteCV,
    uploadCV,
    undoLastTask,
    getState: () => state,
  };
})(window);

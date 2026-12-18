/* On-demand Analyze view: Interview Analysis + Task Analysis with real SQLite data. */
(function (global) {
  "use strict";

  let lastData = null;
  let loading = false;
  let resizeTimer = null;
  let initialized = false;

  const esc = (value) => global.LilaUtils.escapeHtml(value);
  const $ = (id) => document.getElementById(id);

  function metricCard(label, value, note) {
    return `
      <div class="metric-card">
        <div class="metric-label">${esc(label)}</div>
        <div class="metric-value">${esc(value)}</div>
        ${note ? `<div class="metric-note">${esc(note)}</div>` : ""}
      </div>`;
  }

  function gapList(gaps, kind) {
    if (!gaps || gaps.length === 0) return "";
    const items = gaps.map((gap) => {
      if (kind === "interview") {
        const label = gap.type === "communication" ? "Communication gap" : "Skill gap";
        const severityClass = gap.type === "communication" ? "medium" : "";
        return `
          <li class="gap-item">
            <span class="gap-title">${esc(gap.area || label)}</span>
            <span class="gap-severity ${severityClass}">${esc(label)}</span>
            <span class="gap-severity ${severityClass}">Score ${esc(gap.turn_score)}/10</span>
            <div class="gap-detail">${esc(gap.evidence || "")}</div>
            <span class="gap-rec">Fix: ${esc(gap.recommendation || "")}</span>
          </li>`;
      }
      const severity = gap.severity === "high" ? "high" : "medium";
      return `
        <li class="gap-item">
          <span class="gap-title">${esc(gap.area || "Productivity gap")}</span>
          <span class="gap-severity ${severity === "medium" ? "medium" : ""}">${esc(severity)}</span>
          <div class="gap-detail">${esc(gap.detail || "")}</div>
        </li>`;
    }).join("");
    return `<ul class="gap-list">${items}</ul>`;
  }

  function renderInterview(data) {
    const body = $("interviewAnalysisBody");
    if (!body) return;
    if (!data || !data.has_data) {
      body.innerHTML = `
        <div class="empty-state">
          <strong>No interview data yet</strong>
          <p>${esc((data && data.gap_note) || "Complete an interview session to see score trends and gaps.")}</p>
        </div>`;
      return;
    }

    const hasTrend = (data.trend || []).length > 0;
    const hasSections = (data.section_scores || []).length > 0;
    body.innerHTML = `
      <div class="metric-grid">
        ${metricCard("Average Score", `${data.average_score}/10`, `${data.average_score_pct}% · best ${data.best_score}/10`)}
        ${metricCard("Latest Score", `${data.latest_score}/10`, "Most recent answer")}
        ${metricCard("Total Turns", String(data.total_turns), `${data.sessions_count} session(s)`)}
        ${metricCard("Your Voice Gaps", String((data.gaps || []).length), data.gaps && data.gaps.length ? "Review focus areas below" : "No low scores yet")}
      </div>
      <div class="chart-grid">
        <div class="chart-card">
          <h4><span>Score Trend Over Time</span><span>avg / 10 daily</span></h4>
          ${hasTrend
            ? `<canvas id="ivTrendChart" aria-label="Interview score trend chart"></canvas>`
            : `<div class="empty-state"><p>No trend points yet.</p></div>`}
        </div>
        <div class="chart-card">
          <h4><span>Average Score by Interview Section</span><span>level / 10</span></h4>
          ${hasSections
            ? `<canvas id="ivSectionChart" aria-label="Interview section averages chart"></canvas>`
            : `<div class="empty-state"><p>No section scores yet.</p></div>`}
        </div>
      </div>
      <div class="section-block-title">Skill &amp; Communication Gaps</div>
      ${(data.gaps || []).length > 0
        ? gapList(data.gaps, "interview")
        : `<div class="empty-state"><p>${esc(data.gap_note || "No gaps identified yet.")}</p></div>`}
    `;
  }

  function renderTask(data) {
    const body = $("taskAnalysisBody");
    if (!body) return;
    if (!data || !data.has_data) {
      body.innerHTML = `
        <div class="empty-state">
          <strong>No task data yet</strong>
          <p>${esc((data && data.gap_note) || "Add and complete tasks to see completion trends and productivity gaps.")}</p>
        </div>`;
      return;
    }

    const overdue = data.overdue_tasks || [];
    const overdueHtml = overdue.length > 0
      ? `
        <div class="section-block-title">Overdue Tasks</div>
        <table class="overdue-table">
          <thead><tr><th>Task</th><th>Scheduled</th><th>Priority</th><th>Days overdue</th></tr></thead>
          <tbody>
            ${overdue.map((task) => `
              <tr>
                <td>${esc(task.title)}</td>
                <td>${esc(task.task_date)}</td>
                <td>P${esc(task.priority_rank)}</td>
                <td>${esc(task.days_overdue)}</td>
              </tr>`).join("")}
          </tbody>
        </table>`
      : "";

    body.innerHTML = `
      <div class="metric-grid">
        ${metricCard("Completion Rate", `${data.completion_rate_pct}%`, `${data.completed_tasks} of ${data.total_tasks} task(s) completed`)}
        ${metricCard("Pending Today", String(data.today_pending), `${data.pending_tasks} pending total`)}
        ${metricCard("Overdue Tasks", String(data.overdue_count), data.overdue_count ? "Past their scheduled date" : "Nothing overdue")}
        ${metricCard("Daily Consistency", `${data.daily_consistency_pct}%`, `${data.current_streak_days}-day completion streak`)}
      </div>
      <div class="chart-grid">
        <div class="chart-card">
          <h4><span>Daily Completion Rate</span><span>last 14 local days</span></h4>
          <canvas id="taskDailyChart" aria-label="Daily task completion chart"></canvas>
        </div>
        <div class="chart-card">
          <h4><span>Weekly Consistency</span><span>last 8 Mon–Sun weeks</span></h4>
          <canvas id="taskWeeklyChart" aria-label="Weekly consistency chart"></canvas>
        </div>
      </div>
      ${overdueHtml}
      <div class="section-block-title">Productivity Gaps</div>
      ${(data.productivity_gaps || []).length > 0
        ? gapList(data.productivity_gaps, "task")
        : `<div class="empty-state"><p>${esc(data.gap_note || "No major productivity gaps detected.")}</p></div>`}
    `;
  }

  function drawCharts(data) {
    if (!data || !global.LilaCharts) return;
    const iv = data.interview || {};
    if (iv.has_data) {
      const trend = iv.trend || [];
      const trendCanvas = $("ivTrendChart");
      if (trendCanvas) {
        global.LilaCharts.drawLineChart(trendCanvas, {
          labels: trend.map((item) => item.label || item.date),
          values: trend.map((item) => item.average_score),
          max: 10,
          color: "#4f46e5",
          fill: "rgba(79, 70, 229, 0.10)",
        });
      }
      const sections = iv.section_scores || [];
      const sectionCanvas = $("ivSectionChart");
      if (sectionCanvas) {
        global.LilaCharts.drawBarChart(sectionCanvas, {
          labels: sections.map((item) => `L${item.level} ${item.section || ""}`),
          values: sections.map((item) => item.average_score),
          max: 10,
          color: "#4f46e5",
        });
      }
    }

    const task = data.task || {};
    if (task.has_data) {
      const daily = task.daily_completion || [];
      const dailyCanvas = $("taskDailyChart");
      if (dailyCanvas) {
        global.LilaCharts.drawBarChart(dailyCanvas, {
          labels: daily.map((item) => item.label || item.date),
          values: daily.map((item) => item.completion_rate_pct),
          max: 100,
          color: "#0d9488",
        });
      }
      const weekly = task.weekly_consistency || [];
      const weeklyCanvas = $("taskWeeklyChart");
      if (weeklyCanvas) {
        global.LilaCharts.drawBarChart(weeklyCanvas, {
          labels: weekly.map((item) => item.label || item.week_start),
          values: weekly.map((item) => item.completion_rate_pct),
          max: 100,
          color: "#0d9488",
        });
      }
    }
  }

  function render(data) {
    renderInterview(data.interview);
    renderTask(data.task);
    drawCharts(data);
    const updated = $("analyzeUpdated");
    if (updated) {
      updated.textContent = `Updated ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
    }
  }

  function renderPlaceholder(message) {
    ["interviewAnalysisBody", "taskAnalysisBody"].forEach((id) => {
      const el = $(id);
      if (el) el.innerHTML = `<div class="analysis-loading">${esc(message)}</div>`;
    });
  }

  async function refresh() {
    if (loading) return;
    loading = true;
    const btn = $("analyzeRefreshBtn");
    if (btn) btn.disabled = true;
    if (!lastData) renderPlaceholder("Analyzing your local SQLite records...");
    else {
      const updated = $("analyzeUpdated");
      if (updated) updated.textContent = "Refreshing...";
    }
    try {
      const data = await global.LilaApi.getAnalyze();
      lastData = data;
      render(data);
    } catch (err) {
      if (!lastData) renderPlaceholder(`Could not load analysis: ${(err && err.message) || "unknown error"}`);
      global.LilaUtils.showToast((err && err.message) || "Could not load analysis.", true);
    } finally {
      loading = false;
      if (btn) btn.disabled = false;
    }
  }

  function init() {
    if (initialized) return;
    initialized = true;
    const btn = $("analyzeRefreshBtn");
    if (btn) btn.addEventListener("click", refresh);
    global.addEventListener("resize", () => {
      if (!lastData) return;
      global.clearTimeout(resizeTimer);
      resizeTimer = global.setTimeout(() => drawCharts(lastData), 150);
    });
  }

  function onShow() {
    refresh();
  }

  global.LilaAnalyzeView = {
    init,
    onShow,
    refresh,
  };
})(window);

/* Lightweight dependency-free canvas charts for the Analyze view. */
(function (global) {
  "use strict";

  function prepareCanvas(canvas) {
    const dpr = global.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const width = Math.max(260, Math.round(rect.width || canvas.clientWidth || 600));
    const height = Math.max(180, Math.round(rect.height || canvas.clientHeight || 220));
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    return { ctx, width, height };
  }

  function drawAxes(ctx, width, height, labels, maxValue, pad, color) {
    const left = pad.left;
    const right = width - pad.right;
    const top = pad.top;
    const bottom = height - pad.bottom;
    const chartW = Math.max(1, right - left);
    const chartH = Math.max(1, bottom - top);

    ctx.font = "10px Inter, system-ui, sans-serif";
    ctx.fillStyle = "#64748b";
    ctx.strokeStyle = "#e2e8f0";
    ctx.lineWidth = 1;

    const steps = 4;
    for (let i = 0; i <= steps; i += 1) {
      const y = top + (chartH * (steps - i)) / steps;
      ctx.beginPath();
      ctx.moveTo(left, y);
      ctx.lineTo(right, y);
      ctx.stroke();
      const value = (maxValue * i) / steps;
      ctx.textAlign = "right";
      ctx.textBaseline = "middle";
      ctx.fillText(String(Math.round(value)), left - 6, y);
    }

    const count = labels.length;
    if (count > 0) {
      const maxLabels = 8;
      const step = Math.max(1, Math.ceil(count / maxLabels));
      ctx.textAlign = "center";
      ctx.textBaseline = "top";
      labels.forEach((label, index) => {
        if (index % step !== 0 && index !== count - 1) return;
        const x = count === 1 ? left + chartW / 2 : left + (chartW * index) / (count - 1);
        ctx.fillStyle = "#94a3b8";
        ctx.fillText(String(label).slice(0, 12), x, bottom + 8);
      });
    }
    return { left, right, top, bottom, chartW, chartH };
  }

  function drawLineChart(canvas, options) {
    if (!canvas) return;
    const values = (options.values || []).map((v) => Number(v) || 0);
    const labels = options.labels || [];
    const { ctx, width, height } = prepareCanvas(canvas);
    if (!values.length) return;
    const maxValue = Number(options.max) > 0 ? Number(options.max) : Math.max(1, ...values);
    const pad = { left: 34, right: 14, top: 14, bottom: 28 };
    const area = drawAxes(ctx, width, height, labels, maxValue, pad, options.color);
    const color = options.color || "#4f46e5";
    const fill = options.fill || "rgba(79, 70, 229, 0.10)";

    const points = values.map((value, index) => {
      const x = values.length === 1
        ? area.left + area.chartW / 2
        : area.left + (area.chartW * index) / (values.length - 1);
      const ratio = Math.max(0, Math.min(1, value / maxValue));
      const y = area.bottom - ratio * area.chartH;
      return { x, y, value };
    });

    ctx.beginPath();
    points.forEach((point, index) => {
      if (index === 0) ctx.moveTo(point.x, point.y);
      else ctx.lineTo(point.x, point.y);
    });
    ctx.lineTo(points[points.length - 1].x, area.bottom);
    ctx.lineTo(points[0].x, area.bottom);
    ctx.closePath();
    ctx.fillStyle = fill;
    ctx.fill();

    ctx.beginPath();
    points.forEach((point, index) => {
      if (index === 0) ctx.moveTo(point.x, point.y);
      else ctx.lineTo(point.x, point.y);
    });
    ctx.strokeStyle = color;
    ctx.lineWidth = 2.2;
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.stroke();

    points.forEach((point) => {
      ctx.beginPath();
      ctx.arc(point.x, point.y, 3.4, 0, Math.PI * 2);
      ctx.fillStyle = "#ffffff";
      ctx.fill();
      ctx.lineWidth = 2;
      ctx.strokeStyle = color;
      ctx.stroke();
    });
  }

  function drawBarChart(canvas, options) {
    if (!canvas) return;
    const values = (options.values || []).map((v) => Number(v) || 0);
    const labels = options.labels || [];
    const { ctx, width, height } = prepareCanvas(canvas);
    if (!values.length) return;
    const maxValue = Number(options.max) > 0 ? Number(options.max) : Math.max(1, ...values);
    const pad = { left: 34, right: 14, top: 14, bottom: 28 };
    const area = drawAxes(ctx, width, height, labels, maxValue, pad, options.color);
    const color = options.color || "#0d9488";
    const slot = area.chartW / Math.max(1, values.length);
    const barWidth = Math.max(8, Math.min(34, slot * 0.62));

    values.forEach((value, index) => {
      const ratio = Math.max(0, Math.min(1, value / maxValue));
      const barHeight = ratio * area.chartH;
      const x = values.length === 1
        ? area.left + area.chartW / 2 - barWidth / 2
        : area.left + slot * index + (slot - barWidth) / 2;
      const y = area.bottom - barHeight;
      ctx.fillStyle = Array.isArray(options.colors) && options.colors[index]
        ? options.colors[index]
        : color;
      ctx.beginPath();
      if (ctx.roundRect) {
        const r = Math.min(5, barWidth / 2, Math.max(0, barHeight));
        ctx.roundRect(x, y, barWidth, Math.max(1, barHeight), [r, r, 0, 0]);
      } else {
        ctx.rect(x, y, barWidth, Math.max(1, barHeight));
      }
      ctx.fill();
    });
  }

  function clearCanvas(canvas) {
    if (!canvas) return;
    const { ctx, width, height } = prepareCanvas(canvas);
    ctx.clearRect(0, 0, width, height);
  }

  global.LilaCharts = {
    drawLineChart,
    drawBarChart,
    clearCanvas,
  };
})(window);

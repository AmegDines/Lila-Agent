/* Shared local-date utility (never uses UTC toISOString for calendar dates). */
(function (global) {
  "use strict";

  function pad(value) {
    return String(value).padStart(2, "0");
  }

  function formatLocalDate(date) {
    const d = date instanceof Date ? date : new Date(date);
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  }

  function todayISO() {
    return formatLocalDate(new Date());
  }

  function parseISODate(value) {
    if (!value || typeof value !== "string") return null;
    const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(value.trim());
    if (!match) return null;
    const d = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
    if (Number.isNaN(d.getTime())) return null;
    return d;
  }

  function addDays(isoDate, days) {
    const base = parseISODate(isoDate) || new Date();
    const d = new Date(base.getFullYear(), base.getMonth(), base.getDate());
    d.setDate(d.getDate() + Number(days || 0));
    return formatLocalDate(d);
  }

  function weekBounds(isoDate) {
    const base = parseISODate(isoDate) || new Date();
    const d = new Date(base.getFullYear(), base.getMonth(), base.getDate());
    const offset = (d.getDay() + 6) % 7; // Monday = 0
    const monday = new Date(d.getFullYear(), d.getMonth(), d.getDate() - offset);
    const sunday = new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + 6);
    return { start: formatLocalDate(monday), end: formatLocalDate(sunday) };
  }

  function monthBounds(isoDate) {
    const base = parseISODate(isoDate) || new Date();
    const first = new Date(base.getFullYear(), base.getMonth(), 1);
    const last = new Date(base.getFullYear(), base.getMonth() + 1, 0);
    return { start: formatLocalDate(first), end: formatLocalDate(last) };
  }

  function formatDisplay(isoDate) {
    const d = parseISODate(isoDate);
    if (!d) return isoDate || "";
    return d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric", year: "numeric" });
  }

  function formatShort(isoDate) {
    const d = parseISODate(isoDate);
    if (!d) return isoDate || "";
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }

  global.LilaDates = {
    formatLocalDate,
    todayISO,
    parseISODate,
    addDays,
    weekBounds,
    monthBounds,
    formatDisplay,
    formatShort,
  };
})(window);

"use strict";
const $ = (id) => document.getElementById(id);
const set = (id, value) => {
  $(id).textContent = value;
};
const node = (tag, text) => Object.assign(document.createElement(tag), { textContent: text });
const select = $("locality-select");
const form = $("report-form");
const arrivalDate = $("arrival-date");
const input = $("arrival-time");
const historyMonth = $("history-month");
const groupHistory = $("group-history");
const requestedDemo = new URLSearchParams(location.search).get("demo") === "1";
// Only the published static dashboard uses the separate API. Local copies stay local.
const apiOrigin = location.origin === "https://radhadevangam-ops.github.io"
  ? "https://paani-yjo1.onrender.com" : "";
if (apiOrigin) $("admin").href = apiOrigin + "/app/admin.html";
const opening = () => $("dashboard").classList.contains("opening");
const HOUR = 3600000;
const DAY = 24 * HOUR;
const demoKey = "paani-demo-v2";
const receiptsKey = "paani-receipts-v1";
const scenarios = {
  start: ["Start with 3 arrivals", "3 సరఫరాలతో మొదలు", [24, 24]],
  repeat: ["Same time reported twice", "ఒకే సమయానికి రెండు నివేదికలు", [24, 24, 0]],
  switch: ["AM to PM after two blank days", "రెండు రోజుల విరామం తర్వాత AM నుంచి PM", [24, 84, 10/60, 10/60]],
  breaks: ["One and two days without reports", "ఒక రోజు, రెండు రోజులు నివేదికలు లేవు", [24, 48, 72, 24]],
  original: ["Original example", "మొదటి ఉదాహరణ", [48, 50]],
  miss: ["One long gap", "ఒక పెద్ద విరామం", [24, 24, 48, 24, 24, 24, 24]],
  mixed: ["Variable gaps", "మారే విరామాలు", [24, 26, 20, 28, 21, 27, 22, 24]],
  trend: ["Growing gaps", "పెరిగే విరామాలు", [23, 23.25, 23.5, 23.75, 24, 24.25, 24.5, 24.75]],
  alternating: ["Alternating 6 AM and 11 AM", "ఉదయం 6, 11 మారుతూ", [29, 19, 29, 19, 29, 19, 29]],
  interrupted: [
    "Interrupted morning pattern",
    "మధ్యలో మారిన ఉదయపు క్రమం",
    [29, 19, 29, 19, 24, 29, 19, 29, 19, 29, 24, 19, 29],
  ],
  weekly: ["Weekly pattern", "వారపు క్రమం", Array(3).fill([29, 19, 24, 27, 21, 30, 18]).flat()],
  weekgaps: ["Weekly pattern with missing days", "కొన్ని రోజులు వివరాలు లేని వారపు క్రమం"],
  irregular: ["6 AM, midnight, 11 AM", "ఉదయం 6, అర్ధరాత్రి, ఉదయం 11", [18, 35]],
  change: ["Schedule change", "సమయ మార్పు", [24, 24, 24, 24, 24, 24, 36, 36, 36]],
  recent: ["Recent gaps matter", "ఇటీవలి విరామాలు", [24, 24, 24, 24, 24, 26, 25]],
  uneven: ["Uneven gaps across days", "మారే సరఫరా సమయాలు", [6, 43, 5.75, 17]],
  overlap: ["Four reports, one arrival", "నాలుగు నివేదికలు, ఒకే సరఫరా", [0.2, 0.2, 0.2]],
  homes: ["Three homes per supply", "ఒక్కో సరఫరాకు మూడు ఇళ్లు",
    [10, 30, 1405, 5, 10, 1420, 10, 30].map((minutes) => minutes / 60)],
  empty: ["Start empty", "ఖాళీగా మొదలు", []],
};
let telugu = false;
try {
  telugu = localStorage.getItem("paani-language") === "te";
} catch {}
const t = (en, te) => (telugu ? te : en);
let demo = requestedDemo,
  busy = false,
  config,
  state,
  places = [],
  lastRead,
  pending;
let receipts = [];
// An explicit time (including Use now) belongs to the resident until the date changes.
let timeMode = "today";
let readVersion = 0;
let refreshing = false;
let slowStart = false;
function readSession(key) {
  try {
    return JSON.parse(sessionStorage.getItem(key));
  } catch {
    return null;
  }
}
function writeSession(key, value) {
  try {
    sessionStorage.setItem(key, JSON.stringify(value));
  } catch {}
}
const storedReceipts = readSession(receiptsKey);
if (Array.isArray(storedReceipts))
  receipts = storedReceipts.filter((r) => r && Number.isInteger(r.report_id));
const istDate = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Kolkata",
  day: "numeric",
  month: "short",
});
const istFull = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Kolkata",
  day: "numeric",
  month: "short",
  year: "numeric",
});
const istTelugu = new Intl.DateTimeFormat("te-IN", {
  timeZone: "Asia/Kolkata",
  day: "numeric",
  month: "short",
  year: "numeric",
});
const istClock = new Intl.DateTimeFormat("en-US", {
  timeZone: "Asia/Kolkata",
  hour: "numeric",
  minute: "2-digit",
  hour12: true,
});
const clock = (value) => istClock.format(new Date(value));
function forecastClock(value) {
  // Round the display only, without moving an estimate into the next IST half-day.
  const ms = Date.parse(value);
  const minute = Math.round(ms / 60000) * 60000;
  const halfDay = (time) => Math.floor((time + 330 * 60000) / (12 * HOUR));
  return clock(halfDay(ms) === halfDay(minute) ? minute : ms);
}
const istWithSeconds = new Intl.DateTimeFormat("en-US", {
  timeZone: "Asia/Kolkata", hour: "numeric", minute: "2-digit", second: "2-digit", hour12: true,
});
// Two reports a minute apart can have a midpoint on the half-minute.
const arrivalClock = (value) => {
  const instant = new Date(value);
  return (instant.getSeconds() ? istWithSeconds : istClock).format(instant);
};
const date = (value, year = false) => (telugu ? istTelugu : year ? istFull : istDate).format(new Date(value));
const stamp = (value) => (value ? date(value) + " · " + clock(value) : "—");
const localInput = (ms) => new Date(ms + 330 * 60000).toISOString().slice(0, 16);
const localDay = (ms) => localInput(ms).slice(0, 10);
const hours = (x) =>
  x == null ? "—" : x > 0 && x < 0.01 ? t("< 1 min", "< 1 నిమి") : Number(x.toFixed(2)) + t(" h", " గం.");
const minutes = (n) => (n == null ? "—" : n + t(" min", " నిమి."));
function gapText(x) {
  if (x == null) return "—";
  const total = Math.round(x * 60);
  const h = Math.floor(total / 60);
  const m = total % 60;
  if (!m) return hours(h);
  if (!h) return minutes(m);
  return t(h + "h " + m + "m", h + " గం. " + m + " నిమి.");
}
const rule = (key) =>
  ({
    median: t("Median", "మధ్యగతం"),
    mean: t("Mean", "సగటు"),
    last_interval: t("Last gap", "చివరి విరామం"),
    recent_weighted: t("Recent average", "తాజా సగటు"),
    cycle: t("Repeating gaps", "పునరావృతం"),
    weekday: t("Weekday", "వారంలో రోజు"),
    similar_start: t("Similar start times", "ఇలాంటి ప్రారంభ సమయాలు"),
    recent_clock: t("Recent arrival times", "ఇటీవలి సరఫరా సమయాలు"),
    policy: "PAANI",
  })[key];
const area = (p) =>
  ["string", "Pilot area", "Village water supply"].includes(p.name)
    ? t("Village water supply", "గ్రామ నీటి సరఫరా")
    : p.name;
const direction = (key) =>
  ({
    early: t("early", "ముందు"),
    late: t("late", "ఆలస్యం"),
    on_time: t("On time", "సమయానికి"),
  })[key];
const errorText = (item) =>
  !item.direction
    ? "—"
    : item.direction === "on_time"
      ? direction(item.direction)
      : hours(item.error_hours) + " " + direction(item.direction);
function setLabels() {
  document.documentElement.lang = t("en", "te");
  document.querySelectorAll("[data-te]").forEach((el) => {
    el.dataset.en ??= el.textContent;
    el.textContent = t(el.dataset.en, el.dataset.te);
  });
  set("language", t("తెలుగు", "English"));
  $("language").lang = t("te", "en");
  $("duration").placeholder = t("e.g. 30", "ఉదా. 30");
  $("prev-day").setAttribute("aria-label", t("Previous day", "ముందు రోజు"));
  $("next-day").setAttribute("aria-label", t("Next day", "తరువాతి రోజు"));
  $("guide").setAttribute("aria-label", t("How it works", "ఇది ఎలా పనిచేస్తుంది"));
  $("dismiss").setAttribute("aria-label", t("Close", "మూసివేయండి"));
  document
    .querySelectorAll("[data-dismiss]")
    .forEach((button) => button.setAttribute("aria-label", t("Close", "మూసివేయండి")));
  $("qr-image").alt = t("QR code for the PAANI resident page", "PAANI నివాసుల పేజీ QR కోడ్");
  $("refresh").setAttribute("aria-label", t("Refresh reports", "తాజా వివరాలు"));
  $("refresh").title = $("refresh").getAttribute("aria-label");
  document.title =
    "PAANI · " + (demo ? t("Simulation", "నమూనా") : t("Water supply tracker", "నీటి సరఫరా వివరాలు"));
  if (opening()) openingMessage();
  set(
    "mode",
    demo ? t("Simulation · Test data", "నమూనా · పరీక్ష డేటా")
      : places.length ? t("Resident reports", "నివాసుల నివేదికలు")
        : t("Local water supply", "స్థానిక నీటి సరఫరా"),
  );
  set("pick-label", demo ? t("Test scenario", "ఉదాహరణ") : t("Locality", "ప్రాంతం"));
  set(
    "form-title",
    demo ? t("Add a test arrival", "నమూనా సరఫరా") : t("Report an arrival", "నీరు వచ్చినట్లు నమోదు చేయండి"),
  );
  set(
    "submit-label",
    demo ? t("Add simulated report", "నమూనా చేర్చండి") : t("Submit report", "నివేదిక పంపండి"),
  );
  bounds();
  set(
    "first",
    demo
      ? t("Add a test arrival to start this simulation.", "పరీక్ష కోసం నమూనా చేర్చండి.")
      : t(
          "The first report from this area will appear here.",
          "మీ ప్రాంతం నుంచి తొలి నివేదిక ఇక్కడ కనిపిస్తుంది.",
        ),
  );
  if (demo) {
    for (const opt of select.options) opt.textContent = scenarios[opt.value][telugu ? 1 : 0];
  } else {
    for (const [i, p] of places.entries()) select.options[i].textContent = area(p);
    if (places.length === 1) set("single", area(places[0]));
  }
}

async function api(path, body, timeout = 65000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  let response, data;
  try {
    response = await fetch(apiOrigin + path, {
      cache: "no-store",
      credentials: "omit",
      signal: controller.signal,
      headers: { Accept: "application/json", ...(body ? { "Content-Type": "application/json" } : {}) },
      ...(body
        ? {
            method: "POST",
            body: JSON.stringify(body),
          }
        : {}),
    });
    data = await response.json();
  } catch {
    throw Error(
      body && path.startsWith("/reports")
        ? t(
            "Could not confirm the change. Refresh the history before trying again.",
            "మార్పు జరిగిందో తెలియలేదు. మళ్లీ పంపే ముందు చరిత్రను చూడండి.",
          )
        : t(
            "Could not connect to PAANI. Check your connection and try again.",
            "కనెక్షన్ చూసి మళ్లీ ప్రయత్నించండి.",
          ),
    );
  } finally {
    clearTimeout(timer);
  }
  if (!response.ok) {
    const te = {
      404: "వివరాలు అందుబాటులో లేవు. రద్దు సమయం ముగిసి ఉండొచ్చు.",
      409: "వివరాలను సరిచూసి మళ్లీ ప్రయత్నించండి.",
      422: "సమయం, తేదీ, నిమిషాలను తనిఖీ చేయండి.",
      429: "కొద్దిసేపు ఆగి మళ్లీ ప్రయత్నించండి.",
    };
    throw Object.assign(
      Error(
        t(
          typeof data.detail === "string" ? data.detail : "Could not load reports.",
          te[response.status] || "వివరాలు అందుబాటులో లేవు. మళ్లీ ప్రయత్నించండి.",
        ),
      ),
      { status: response.status, periodCheck: data.detail?.code === "check_period" ? data.detail : null },
    );
  }
  return data;
}

// A sleeping host can return temporary HTML or fail CORS before FastAPI is ready.
// Retry only the read-only startup check. Never replay a report or an alert.
async function connect() {
  const until = Date.now() + 90000;
  for (let delay = 1500; ; delay = Math.min(delay * 2, 10000)) {
    try {
      const info = await api("/health", undefined, Math.max(1, until - Date.now()));
      if (info.status === "running" && typeof info.resident_configured === "boolean") return info;
      throw Error(t("Could not load PAANI. Try again.", "మళ్లీ ప్రయత్నించండి."));
    } catch (error) {
      if (navigator.onLine === false || Date.now() + delay >= until ||
          (error.status && error.status < 500)) throw error;
      await new Promise((resolve) => setTimeout(resolve, delay));
    }
  }
}

function openingMessage() {
  if (!$("notice").hidden) {
    set("prediction", t("Unable to connect", "కనెక్ట్ కాలేదు"));
    set("range", t("Check your connection and try again.", "ఇంటర్నెట్ కనెక్షన్ చూసి మళ్లీ ప్రయత్నించండి."));
    return;
  }
  set("prediction", demo
    ? t("Loading simulation…", "నమూనా తెస్తున్నాం…")
    : t("Checking reports…", "నివేదికలు చూస్తున్నాం…"));
  if (slowStart) {
    set("range", t(
      "Still connecting. This can take about a minute.",
      "కనెక్ట్ అవుతోంది. ఒక నిమిషం పట్టవచ్చు.",
    ));
    return;
  }
  set("range", demo ? "" : t(
    "You can enter the arrival time while we connect.",
    "వివరాలు వచ్చేలోపు నీరు వచ్చిన సమయం నమోదు చేయవచ్చు.",
  ));
}
function seed(key) {
  if (key === "empty") return [];
  if (key === "weekgaps") {
    // Four weeks starting Tuesday, 1 December. Six dates have no report.
    const start = Date.parse("2026-12-01T00:00:00+05:30");
    const hours = [18, 11, 19, 6, 9, 14, 7];
    return Array.from({ length: 28 }, (_, i) => i)
      .filter((i) => ![2, 5, 8, 14, 17, 25].includes(i))
      .map((i) => ({
        actual_arrival: new Date(start + i * DAY + hours[i % 7] * HOUR).toISOString(),
        duration_minutes: 45,
      }));
  }
  let ms = Date.parse(key === "original" ? "2026-12-12T06:00:00+05:30" : "2026-12-01T06:00:00+05:30");
  return [0, ...scenarios[key][2]].map((gap, i) => ({
    actual_arrival: new Date((ms += gap * HOUR)).toISOString(),
    duration_minutes: key === "overlap" ? 180 : key === "original" && i < 2 ? 60 : 90,
  }));
}
function fill(gap) {
  if (demo) {
    const latest = state.prediction.latest_arrival || state.reports[0]?.actual_arrival;
    const value = latest ? localInput(Date.parse(latest) + gap * HOUR) : "2026-12-01T06:00";
    [arrivalDate.value, input.value] = value.split("T");
    $("duration").value = 90;
  } else {
    timeMode = "today";
    arrivalDate.value = localDay(Date.now());
    suggestTimes();
  }
  bounds();
}
function selectTime(value) {
  timeMode = "manual";
  input.value = value;
  markTime();
  message();
}
function markTime() {
  for (const button of $("reported-times").children)
    button.setAttribute("aria-pressed", String(button.value === input.value));
}
function suggestTimes() {
  const day = arrivalDate.value;
  const times = new Map();
  if (!demo && day && state) {
    // History is ordered by arrival. The newest submission may describe an earlier time.
    for (const row of [...state.reports].sort((a, b) => b.id - a.id)) {
      const ms = Date.parse(row.actual_arrival);
      const [dateKey, time] = localInput(ms).split("T");
      if (dateKey !== day || ms > Date.now() || times.has(time)) continue;
      times.set(time, clock(ms));
      if (times.size === 3) break;
    }
  }
  const list = $("reported-times");
  $("time-suggestions").hidden = times.size === 0;
  set("suggestion-label", times.size
    ? t("Reported times · ", "నమోదైన సమయాలు · ") + date(day + "T00:00:00+05:30")
    : "");
  list.replaceChildren();
  for (const [value, label] of times) {
    const button = node("button", label);
    button.type = "button";
    button.value = value;
    button.disabled = busy;
    button.onclick = () => selectTime(value);
    list.append(button);
  }
  const suggestion = list.firstElementChild?.value || "";
  if (!demo && timeMode !== "manual" && !$("confirm").open && input.value !== suggestion)
    input.value = suggestion;
  markTime();
}
function bounds() {
  const [today, now] = localInput(Date.now()).split("T");
  const day = arrivalDate.value;
  arrivalDate.max = demo ? "2100-12-31" : today;
  // Only today's clock is capped at the current IST minute.
  input.max = !demo && day === today ? now : "23:59";
  const locked = arrivalDate.disabled || !day;
  $("prev-day").disabled = locked || day <= arrivalDate.min;
  $("next-day").disabled = locked || day >= arrivalDate.max;
  set("form-note", demo
    ? t("Test reports stay out of public history.", "నమూనాలు ప్రజల నివేదికల్లో చేరవు.")
    : day && day >= arrivalDate.min && day < today
      ? t("Earlier arrival · ", "గత సరఫరా · ") + date(day + "T00:00:00+05:30", true)
      : !$("time-suggestions").hidden
        ? t("Check the suggested time or enter when water reached you.",
            "సూచించిన సమయాన్ని చూడండి లేదా మీ ఇంటికి నీరు వచ్చిన సమయాన్ని నమోదు చేయండి.")
        : t("Enter today’s arrival or choose an earlier date.", "ఈ రోజు లేదా గతంలో నీరు వచ్చిన తేదీని ఎంచుకోండి."));
}
function dayChanged() {
  if (!demo) {
    timeMode = "selected";
    suggestTimes();
  }
  bounds();
  message();
}
function shiftDay(step) {
  if (!arrivalDate.value || arrivalDate.disabled) return;
  // A native date control represents a calendar date at UTC midnight.
  arrivalDate.valueAsNumber += step * DAY;
  dayChanged();
}
function message(value = "", error = false) {
  set("report-message", value);
  $("report-message").classList.toggle("error", error);
}
function warn(error) {
  set("warning", error.message);
  $("notice").hidden = false;
  if (opening()) openingMessage();
}
function lock(on) {
  busy = on;
  for (const el of [
    select,
    $("refresh"),
    $("retry"),
    ...form.elements,
    ...document.querySelectorAll("#receipts button"),
  ])
    el.disabled = on;
  $("lang").disabled = on && !opening();
  $("refresh").disabled = on || refreshing;
  if (opening() && !demo) {
    arrivalDate.disabled = input.disabled = $("duration").disabled = $("now").disabled = false;
  }
  bounds();
  $("save").disabled = on || !state;
  $("dashboard").setAttribute("aria-busy", String(on));
}

function drawSpan(p, visible) {
  const box = $("time-span");
  const example = p.timing === "uncertain" && p.recent_gap_example;
  const start = example ? example.start : p.prediction_window_start;
  const end = example ? example.end : p.prediction_window_end;
  box.hidden = !visible || !start || !end;
  if (box.hidden) return;
  set(
    "span-label",
    example
      ? t("If recent gaps repeat · IST", "ఇటీవలి విరామాలు మళ్లీ వస్తే · IST")
      : t("Estimated arrival window · IST", "నీరు వచ్చే అంచనా పరిధి · IST"),
  );
  const compact = window.matchMedia("(max-width: 620px)").matches;
  for (const [id, value] of [
    ["span-start", start],
    ["span-end", end],
  ]) {
    $(id).dateTime = value;
    set(id, compact ? date(value) + "\n" + clock(value) : stamp(value));
  }
  set(
    "span-note",
    example
      ? t(
          "Example using the shortest and longest of the last " +
            example.gap_count +
            " gaps. Water could arrive earlier or later.",
          "చివరి " +
            example.gap_count +
            " విరామాల్లో అతి తక్కువ, అతి ఎక్కువ సమయాలతో లెక్కించిన ఉదాహరణ. నీరు ముందుగా లేదా తర్వాత కూడా రావచ్చు.",
        )
      : t(
          "Based on past forecast errors. Water could arrive outside this window.",
          "గత అంచనాల తేడాల ఆధారంగా చూపే పరిధి. నీరు ముందుగా లేదా తర్వాత కూడా రావచ్చు.",
        ),
  );
}
function weekdayNote(when, samples) {
  const weekday = new Intl.DateTimeFormat(t("en-IN", "te-IN"), {
    timeZone: "Asia/Kolkata", weekday: "long",
  }).format(new Date(when));
  return t(
    "Based on " + samples + " past " + weekday + "s. Supply is unconfirmed.",
    weekday + " నమోదైన " + samples + " సరఫరాల ఆధారంగా అంచనా. సరఫరా ఖాయం కాదు.",
  );
}
function drawEstimate(p) {
  const when = p.predicted_next_arrival;
  const range = p.prediction_window_start;
  const until = p.recent_gap_example?.end || p.prediction_window_end || when;
  const now = Date.now();
  const expired = Boolean(!demo && when && Date.parse(until) <= now);
  const hidden = comparison.concealed();
  const outlook = expired && !hidden && p.weekday_outlook;
  const outlookTime = Date.parse(outlook?.predicted_at);
  const showOutlook = outlookTime > now && localDay(outlookTime) === localDay(now);
  const uncertain = p.timing === "uncertain" || p.timing === "broad";
  const disputed = ["mixed", "checking", "provisional"].includes(p.period_evidence);
  const timed = Boolean(when && !hidden && !disputed && !uncertain && p.timing !== "date_only");
  $("round-actions").hidden = !hidden;
  drawSpan(p, !hidden && !expired);
  const span = gapText(p.recent_gap_min) + " – " + gapText(p.recent_gap_max);
  const showRecent = uncertain || p.timing === "date_only";
  const slot = p.forecast_period;
  const skipped = p.skipped_days || 0;
  $("schedule-note").hidden = !skipped;
  if (skipped) set("schedule-note", t(
    skipped + (skipped === 1 ? " day had" : " days had") + " no reports. Water may still have arrived.",
    skipped + " రోజులకు నివేదికలు లేవు. ఆ రోజుల్లో కూడా నీరు వచ్చి ఉండొచ్చు.",
  ));
  set(
    "show-estimate",
    showRecent ? t("Show details", "వివరాలు చూడండి") : t("Show PAANI’s estimate", "PAANI అంచనా చూడండి"),
  );
  set(
    "gap-label",
    !hidden && !showOutlook && showRecent
      ? skipped ? t("Adjusted gaps", "సవరించిన విరామాలు") : t("Recent gaps", "తాజా విరామాలు")
      : t("Estimated gap", "అంచనా వ్యవధి"),
  );
  set("gap", hidden || showOutlook ? "—" : showRecent ? span : gapText(p.next_gap_hours));
  set("latest", p.latest_arrival
    ? date(p.latest_arrival) + " · " + arrivalClock(p.latest_arrival)
    : t("No reports", "వివరాలు లేవు"));
  set("events", String(p.observations));
  set("prediction-label", showOutlook
    ? t("If water arrives today", "ఈ రోజు నీరు వస్తే")
    : expired && !hidden
    ? t("Past estimate", "గత అంచనా")
    : t("Next expected arrival", "తదుపరి నీటి సరఫరా అంచనా"));
  $("prediction").classList.toggle("has-time", timed || showOutlook);
  $("prediction").classList.toggle("past", expired && !hidden && !showOutlook);
  $("progress").hidden = p.observations >= 2;
  $("progress").classList.toggle("partial", p.observations === 1);
  set("stage", t(p.observations + " of 2 arrivals", "2లో " + p.observations + " నమోదయ్యాయి"));
  set("day", "");
  if (hidden) {
    set(
      "prediction",
      showRecent ? t("Timing uncertain", "సమయం అనిశ్చితం") : t("Forecast ready", "అంచనా సిద్ధంగా ఉంది"),
    );
    set(
      "range",
      showRecent
        ? t(
            "We can’t give a precise time. See the details or enter your own estimate first.",
            "ఖచ్చితమైన సమయం చెప్పలేం. వివరాలు చూడండి లేదా ముందుగా మీ అంచనా పంపండి.",
          )
        : t(
            "See PAANI’s forecast or enter your own time first.",
            "PAANI అంచనా చూడండి లేదా ముందుగా మీ అంచనా పంపండి.",
          ),
    );
  } else if (!when) {
    set(
      "prediction",
      p.observations
        ? t("One more arrival", "మరోసారి నమోదు కావాలి")
        : t("Waiting for reports", "నివేదికల కోసం వేచి ఉన్నాం"),
    );
    set(
      "range",
      p.observations
        ? t(
            "A different supply event will give us the first estimate.",
            "మరోసారి నీరు వచ్చినపుడు మొదటి అంచనా తెలుస్తుంది.",
          )
        : t(
            "We need two separate water arrivals to estimate the next one.",
            "తదుపరి అంచనాకు రెండు వేర్వేరు సరఫరాల వివరాలు కావాలి.",
          ),
    );
  } else if (showOutlook) {
    set("prediction", forecastClock(outlook.predicted_at));
    set("day", date(outlook.predicted_at, true) + " · IST");
    set("range", weekdayNote(outlook.predicted_at, outlook.samples));
  } else if (expired) {
    // Backfilled reports can yield a past estimate. Keep its actual date.
    const blank = (Date.parse(localDay(Date.now())) - Date.parse(localDay(Date.parse(p.latest_arrival)))) / DAY - 1;
    const shortBreak = blank === 1 || blank === 2;
    set("prediction", timed ? forecastClock(when) : t("Timing uncertain", "సమయం అనిశ్చితం"));
    set("day", date(when, true) + (timed ? " · IST" : ""));
    set("range", shortBreak ? t(
      "No reports for " + blank + (blank === 1 ? " full day." : " full days.") + " Today’s supply is unconfirmed.",
      "గత " + blank + " పూర్తి రోజుల్లో నివేదికలు లేవు. ఈ రోజు సరఫరా గురించి ఇంకా తెలియదు.",
    ) : t(
      "No current forecast. Report a recent arrival to update the estimate.",
      "ప్రస్తుత అంచనా లేదు. కొత్త అంచనా కోసం ఇటీవల నీరు వచ్చిన సమయం నమోదు చేయండి.",
    ));
  } else if (p.period_evidence === "weekday_unknown") {
    set("prediction", t("Timing uncertain", "సమయం అనిశ్చితం"));
    set("range", t(
      "Times vary by weekday. We need more matching reports for " +
        new Intl.DateTimeFormat("en-IN", { timeZone: "Asia/Kolkata", weekday: "long" }).format(new Date(Date.parse(p.latest_arrival) + DAY)) + ".",
      "వారంలో ఒక్కో రోజు నీరు వచ్చే సమయం వేరుగా ఉంది. ఆ రోజుకు మరిన్ని వివరాలు కావాలి.",
    ));
  } else if (p.period_evidence === "mixed") {
    set("prediction", t("AM or PM?", "AM లేదా PM?"));
    set("range", t(
      "Reports differ by about 12 hours. We need another report to tell which time to use.",
      "నివేదికల్లో దాదాపు 12 గంటల తేడా ఉంది. సమయం అంచనా వేయడానికి మరో నివేదిక కావాలి.",
    ));
  } else if (p.period_evidence === "checking" || p.period_evidence === "provisional") {
    set("prediction", t("Possible change to " + slot, slot + "కు మారి ఉండొచ్చు"));
    set("range", t(
      "The latest time differs from the earlier schedule. A similar report would help confirm the change.",
      "తాజా సమయం మునుపటి కంటే భిన్నంగా ఉంది. మరో నివేదికతో మార్పును నిర్ధారించవచ్చు.",
    ));
  } else if (p.timing === "uncertain") {
    set("prediction", slot ? t(slot + " likely", slot + "లో రావచ్చు") : t("Timing uncertain", "సమయం అనిశ్చితం"));
    const needed = p.checks_for_range - p.backtest_count;
    set(
      "range",
      needed > 0
        ? t(
            "Recent gaps vary. We need " +
              needed +
              (needed === 1 ? " more distinct arrival" : " more distinct arrivals") +
              " to check for a forecast window.",
            "విరామాలు మారుతున్నాయి. అంచనా పరిధిని లెక్కించడానికి మరో " +
              needed +
              " వేర్వేరు సరఫరాల వివరాలు కావాలి.",
          )
        : t(
            "Recent arrivals have been too irregular for a reliable forecast.",
            "ఇటీవలి సరఫరా సమయాల్లో తేడా ఎక్కువగా ఉంది. నమ్మదగిన అంచనా ఇవ్వలేం.",
          ),
    );
  } else if (p.timing === "date_only") {
    set("prediction", t("Around ", "సుమారు ") + date(when, true) + (slot ? " · " + slot : ""));
    set(
      "range",
      t(
        "Past errors give no useful time range. The exact time is uncertain.",
        "గత పొరపాట్లతో స్పష్టమైన పరిధి తెలియలేదు. సమయం ఖచ్చితంగా చెప్పలేం.",
      ),
    );
  } else {
    set("prediction", uncertain ? t("Wide time range", "విస్తృత సమయ పరిధి") : forecastClock(when));
    const pattern =
      p.forecast_method === "weekday"
        ? t("Weekly pattern", "వారపు క్రమం")
        : t(
            "A pattern repeats every " + p.pattern_period + " arrivals",
            "ప్రతి " + p.pattern_period + " సరఫరాలకు ఒకే క్రమం",
          );
    set("day", uncertain ? "" : date(when, true) + " · IST");
    if (p.forecast_method === "weekday" && p.weekday_samples) {
      set("range", weekdayNote(when, p.weekday_samples));
    } else if (p.period_evidence === "shift") {
      set("range", t(
        "Reports agree on a change to " + slot + ". The exact time may vary.",
        slot + " నివేదికలు కొత్త సమయాన్ని సూచిస్తున్నాయి. ఇది తొలి అంచనా మాత్రమే.",
      ));
    } else if (p.period_evidence === "stronger_group") {
      set("range", t(
        "More reports agree on " + slot + ". The other time stays in history.",
        slot + " సమయానికి ఎక్కువ నివేదికలు సరిపోలాయి. మరో సమయం చరిత్రలో ఉంటుంది.",
      ));
    } else if (range) {
      set(
        "range",
        p.pattern_period
          ? pattern + "."
          : uncertain
            ? t(
                "Past errors were large. Check the window below.",
                "గత అంచనాల్లో తేడా ఎక్కువగా ఉంది. కింద సమయ పరిధి చూడండి.",
              )
            : t("See the estimated window below.", "అంచనా సమయ పరిధి కింద చూడండి."),
      );
    } else if (p.pattern_period) {
      set("range", pattern + t(". The next arrival can still vary.", ". వచ్చే సమయం మారవచ్చు."));
    } else if (p.timing === "steady") {
      set("range", t(
        "Recent arrivals have been regular. The next time can still vary.",
        "ఇటీవల నీరు క్రమంగా వచ్చింది. తదుపరి సమయం మారవచ్చు.",
      ));
    } else {
      set(
        "range",
        t(
          "Early estimate. We need more reports to show a time range.",
          "తొలి అంచనా మాత్రమే. పరిధికి మరిన్ని నివేదికలు కావాలి.",
        ),
      );
    }
  }
}
function row(id, cells) {
  const tr = document.createElement("tr");
  for (const cell of cells) tr.append(node("td", cell));
  $(id).append(tr);
  return tr;
}
function drawGroupNote(p) {
  const groups = p.arrival_groups;
  const last = groups?.[groups.length - 1];
  $("group-note").hidden = !last || last.report_count < 2;
  if ($("group-note").hidden) return;
  const time = arrivalClock(last.actual_arrival);
  if (last.distinct_start_count === 1) {
    set("group-description", t(
      last.report_count + " reports at " + time + " count as one water arrival.",
      time + "కు వచ్చిన " + last.report_count + " నివేదికలను ఒకే సరఫరాగా లెక్కించాం.",
    ));
    return;
  }
  const span = arrivalClock(last.first) + " – " + arrivalClock(last.last);
  set("group-description", t(
    last.report_count + " reports for the last supply (" + span + "). PAANI used " + time + ".",
    "చివరి సరఫరాకు " + last.report_count + " నివేదికలు (" + span + "). లెక్కకు తీసుకున్న సమయం " + time + ".",
  ));
}
function drawHistory() {
  const groups = state.prediction.arrival_groups || [];
  const canGroup = groups.some((group) => group.report_count > 1);
  groupHistory.hidden = !canGroup;
  if (!canGroup) groupHistory.setAttribute("aria-pressed", "false");
  const grouped = groupHistory.getAttribute("aria-pressed") === "true";
  const reports = grouped ? [...groups].reverse() : state.reports;
  set("count", state.reports.length);
  set("history-quantity", grouped ? t("Reports", "నివేదికలు") : t("Duration", "వ్యవధి"));
  $("no-reports").hidden = Boolean(reports.length);
  $("arrivals-list").hidden = !reports.length;
  const selected = historyMonth.value;
  const months = new Set(reports.map((r) => localDay(Date.parse(r.actual_arrival)).slice(0, 7)));
  $("history-filter").hidden = !canGroup && months.size < 2;
  $("month-label").hidden = historyMonth.hidden = months.size < 2;
  const formatter = new Intl.DateTimeFormat(t("en-IN", "te-IN"), {
    timeZone: "Asia/Kolkata", year: "numeric", month: "long",
  });
  historyMonth.replaceChildren(new Option(t("All months", "అన్ని నెలలు"), ""));
  for (const month of months) {
    const label = formatter.format(new Date(month + "-01T00:00:00+05:30"));
    historyMonth.add(new Option(label, month));
  }
  if (months.size > 1 && months.has(selected)) historyMonth.value = selected;
  drawRows(reports, grouped);
}
function drawRows(reports, grouped) {
  $("reports").replaceChildren();
  const month = historyMonth.value;
  let count = 0;
  reports.forEach((r, i) => {
    const start = Date.parse(r.actual_arrival);
    if (month && !localDay(start).startsWith(month)) return;
    count++;
    // Filtering changes only what is visible, never the gap across a month boundary.
    const tr = row("reports", [
      date(start, true),
      arrivalClock(start),
      grouped ? r.report_count : minutes(r.duration_minutes),
      i + 1 < reports.length
        ? gapText((start - Date.parse(reports[i + 1].actual_arrival)) / HOUR)
        : "—",
    ]);
    if (r.added_later) tr.cells[0].append(node("span", t("Added later", "తర్వాత నమోదు")));
  });
  set("month-count", grouped
    ? t(count + (count === 1 ? " arrival" : " arrivals"), count + " సరఫరాలు")
    : t(count + (count === 1 ? " report" : " reports"), count + " నివేదికలు"));
  set(
    "history-note",
    grouped ? t(
      "Each row is one supply. The report count includes repeats. PAANI uses each distinct time once to calculate the middle time.",
      "ఒక్కో వరుస ఒక్కో సరఫరా. అన్ని నివేదికలూ లెక్కిస్తాం. మధ్య సమయం కోసం ఒకే సమయాన్ని ఒక్కసారే వాడతాం.",
    ) : t(
      "Up to 250 recent reports. Gap is the time since the previous reported start. Nearby reports can count as one arrival.",
      "తాజా 250 నివేదికల వరకు చూపుతాం. విరామం అంటే గత నివేదికలోని ప్రారంభం నుంచి గడిచిన సమయం. దగ్గర సమయాల్లో వచ్చిన నివేదికలను ఒకే సరఫరాగా లెక్కించవచ్చు.",
    ),
  );
}
historyMonth.onchange = () => {
  if (state) drawHistory();
};
groupHistory.onclick = () => {
  if (!state) return;
  groupHistory.setAttribute("aria-pressed", String(groupHistory.getAttribute("aria-pressed") !== "true"));
  drawHistory();
};
function stats(id, summary) {
  $(id).replaceChildren();
  if (!summary?.count) return;
  for (const [label, value] of [
    [t("Scored", "పరీక్షలు"), summary.count],
    [t("Forecast early", "ముందు"), summary.early],
    [t("On time", "సమయానికి"), summary.on_time],
    [t("Forecast late", "ఆలస్యం"), summary.late],
    [t("Mean absolute error", "సగటు తేడా"), hours(summary.mae_hours)],
    [t("Largest miss", "గరిష్ఠ తేడా"), hours(summary.worst_error_hours)],
  ]) {
    const cell = node("div", label);
    cell.append(node("strong", value));
    $(id).append(cell);
  }
}
function drawChecks(p) {
  const count = p.backtest_count;
  $("scores").replaceChildren();
  $("trials").replaceChildren();
  $("detail").hidden = !count;
  stats("replay-summary", p.backtest_summary);
  const chosen = p.forecast_method
    ? t("Current rule · ", "ప్రస్తుత పద్ధతి · ") + rule(p.forecast_method) + ". "
    : "";
  set(
    "checks-note",
    chosen +
      (count
        ? t(
            "Checks use the actual time between reports, including blank days. Shorter bars mean smaller average errors in hours.",
            "పొరపాట్ల లెక్కల్లో నివేదికలు లేని రోజులతో సహా అసలు విరామాలే వాడతాం. చిన్న పట్టీ అంటే సగటు పొరపాటు తక్కువ.",
          )
        : t(
            "The first check needs four separate arrivals. Two gaps set the estimate and the third tests it.",
            "తొలి పరీక్షకు నాలుగు వేర్వేరు సరఫరాలు కావాలి. రెండు విరామాలతో అంచనా వేసి, మూడో దానితో పరీక్షిస్తాం.",
          )),
  );
  if (!count) return;
  const results = p.backtest_mae_hours;
  const max = Math.max(0.001, ...Object.values(results));
  for (const key of ["policy", "median", "mean", "last_interval", "recent_weighted"]) {
    if (results[key] == null) continue;
    const block = document.createElement("div");
    block.className = "score";
    const bar = document.createElement("progress");
    bar.max = max;
    bar.value = results[key];
    bar.setAttribute("aria-hidden", "true");
    block.append(node("span", rule(key)), bar, node("strong", hours(results[key])));
    $("scores").append(block);
  }
  for (const trial of p.trials)
    row("trials", [
      "#" + trial.report_number,
      rule(trial.method),
      hours(trial.predicted_hours),
      hours(trial.actual_hours),
      errorText(trial),
    ]);
}
function drawLedger(data) {
  stats("ledger-summary", data.ledger_summary);
  $("ledger").replaceChildren();
  $("ledger-table").hidden = !data.ledger.length;
  set(
    "saved-note",
    data.ledger.length
      ? t(
          "More reports for one supply can change the live estimate. The original forecast stays here. Only forecasts made before the next arrival are scored. Totals cover all matches. The table shows the latest 25 forecasts.",
          "ఒకే సరఫరాకు మరిన్ని నివేదికలు వస్తే తాజా అంచనా మారవచ్చు. మొదటి అంచనా ఇక్కడే ఉంటుంది. నీరు రాకముందే వేసిన అంచనాలను మాత్రమే లెక్కిస్తాం. పట్టికలో తాజా 25 అంచనాలు, పైన అన్ని ఫలితాలు కనిపిస్తాయి.",
        )
      : t(
          "No forecasts saved yet. After two arrivals, PAANI saves its next estimate if that time is still ahead.",
          "ఇంకా అంచనాలు లేవు. రెండుసార్లు నీరు వచ్చిన తర్వాత, తదుపరి అంచనా భవిష్యత్తులో ఉంటే దాన్ని భద్రపరుస్తాం.",
        ),
  );
  const labels = {
    pending: t("Waiting", "వేచి ఉన్నాం"),
    matched: t("Matched", "పోల్చాం"),
    late: t("Backfilled", "తరువాత నమోదు"),
    revised: t("Revised", "సవరణ"),
    excluded: t("Excluded", "తొలగించాం"),
  };
  const withheld = ["uncertain", "broad", "date_only"].includes(data.prediction.timing);
  for (const f of data.ledger)
    row("ledger", [
      stamp(f.issued_at),
      f.status !== "pending"
        ? stamp(f.predicted_at)
        : comparison.concealed()
          ? t("Hidden", "దాచాం")
          : withheld
            ? t("Timing uncertain", "సమయం అనిశ్చితం")
            : stamp(f.predicted_at),
      stamp(f.actual_arrival),
      labels[f.status],
      errorText(f),
    ]);
}
function render(data) {
  state = data;
  $("dashboard").classList.remove("opening");
  drawEstimate(data.prediction);
  comparison.draw();
  drawGroupNote(data.prediction);
  drawHistory();
  drawChecks(data.prediction);
  if (!demo) {
    suggestTimes();
    bounds();
    drawLedger(data);
    drawReceipts();
    set("updated", t("Updated ", "తాజా వివరాలు ") + clock(lastRead) + " IST");
  } else $("time-suggestions").hidden = true;
  $("dashboard").hidden = false;
}
function activate(tab, focus = false) {
  for (const button of document.querySelectorAll('[role="tab"]')) {
    const active = button === tab;
    button.tabIndex = active ? 0 : -1;
    button.setAttribute("aria-selected", String(active));
    $(button.getAttribute("aria-controls")).hidden = !active;
  }
  if (focus) tab.focus();
}
for (const tab of document.querySelectorAll('[role="tab"]')) {
  tab.onclick = () => activate(tab);
  tab.onkeydown = (e) => {
    const tabs = [...document.querySelectorAll('[role="tab"]:not([hidden])')];
    const moves = {
      ArrowLeft: -1,
      ArrowRight: 1,
      Home: -tabs.indexOf(tab),
      End: tabs.length - 1 - tabs.indexOf(tab),
    };
    if (!Object.hasOwn(moves, e.key)) return;
    e.preventDefault();
    activate(tabs[(tabs.indexOf(tab) + moves[e.key] + tabs.length) % tabs.length], true);
  };
}

function drawReceipts() {
  $("receipts").replaceChildren();
  receipts = receipts.filter((r) => r.until > Date.now());
  writeSession(receiptsKey, receipts);
  for (const receipt of receipts.filter((r) => r.locality_id === Number(select.value))) {
    const div = document.createElement("div");
    div.className = "receipt";
    const button = node("button", t("Undo report", "రద్దు చేయండి"));
    button.onclick = () => undo(receipt);
    div.append(
      node(
        "span",
        (receipt.same_time ? t("Same time saved again · ", "అదే సమయం మళ్లీ నమోదైంది · ") : t("Saved · ", "నమోదైంది · ")) +
          stamp(receipt.time) +
          t(" IST. Undo until ", " IST. రద్దు గడువు ") +
          clock(receipt.until) +
          " IST.",
      ),
      button,
    );
    $("receipts").append(div);
  }
}
// Record at most one opening per navigation. Never fetch totals on dashboard refresh.
let viewRecorded = false;
async function recordPageView() {
  if (demo || !state || document.hidden || viewRecorded) return;
  viewRecorded = true;
  if (
    new URLSearchParams(location.search).get("preview") === "1" ||
    navigator.doNotTrack === "1" ||
    navigator.globalPrivacyControl
  ) return;
  try {
    const { token } = await api("/visits?open=1");
    if (token) await api("/visits", { token });
  } catch {
    // A counter outage must never interrupt water reports.
  }
}
async function refreshData({ background = false, saved = false } = {}) {
  const version = ++readVersion;
  const lid = select.value;
  refreshing = true;
  $("refresh").disabled = true;
  if (saved) set("updated", t("Updating forecast…", "అంచనా సవరిస్తున్నాం…"));
  try {
    const data = await api("/localities/" + lid + "/overview");
    // A newer save, undo or area selection can overtake an outstanding read.
    if (version !== readVersion || lid !== select.value) return;
    lastRead = Date.now();
    render(data);
    void recordPageView();
  } catch (err) {
    if (version !== readVersion || lid !== select.value) return;
    if (!background) throw err;
    if (saved) set("updated", t("Refresh needed", "మళ్లీ లోడ్ చేయండి"));
    warn(saved ? Error(t(
      "Change saved. Refresh to update the forecast and history.",
      "మార్పు నమోదైంది. తాజా అంచనా, చరిత్ర కోసం మళ్లీ లోడ్ చేయండి.",
    )) : err);
  } finally {
    if (version === readVersion) {
      refreshing = false;
      $("refresh").disabled = busy;
    }
  }
}
async function replay(reports) {
  const data = await api("/demo/replay", { reports });
  writeSession(demoKey, { key: select.value, reports });
  render(data);
  fill(24);
}
async function load(reset = true) {
  if (busy || !select.value) return;
  if (!reset && state && !demo) {
    if (refreshing) return;
    $("notice").hidden = true;
    return refreshData({ background: true });
  }
  lock(true);
  $("notice").hidden = true;
  if (reset) {
    state = null;
    form.reset();
    historyMonth.value = "";
    groupHistory.setAttribute("aria-pressed", "false");
    message();
    $("dashboard").hidden = true;
    $("detail").open = false;
    $("loading").hidden = false;
    activate($("tab-arrivals"));
  }
  try {
    if (demo) {
      await replay(seed(select.value));
    } else {
      await refreshData();
      if (reset) fill();
    }
  } catch (err) {
    warn(err);
  } finally {
    $("loading").hidden = true;
    lock(false);
  }
}

async function init() {
  lock(true);
  $("notice").hidden = true;
  $("practice").hidden = demo;
  $("access").hidden = demo;
  $("show-qr").hidden = demo;
  if (!demo && timeMode === "today" && !arrivalDate.value) fill();
  slowStart = false;
  setLabels();
  const reminder = setTimeout(() => {
    slowStart = true;
    if (opening()) openingMessage();
  }, 8000);
  try {
    config = await connect();
    demo = requestedDemo || !config.resident_configured;
    document.body.classList.toggle("demo", demo);
    $("practice").hidden = demo;
    $("resident-view").hidden = !demo || !config.resident_configured;
    $("place-icon")
      .querySelector("use")
      .setAttribute("href", demo ? "#flask" : "#pin");
    $("helpers").hidden = !demo;
    $("duration").required = demo;
    $("duration-hint").hidden = demo;
    $("now").hidden = demo;
    $("tab-saved").hidden = demo;
    $("sync").hidden = demo;
    $("access").hidden = demo;
    $("show-qr").hidden = demo;
    $("admin").hidden = demo || !config.admin_configured;
    $("open-alerts").disabled = true;
    select.replaceChildren();
    places = [];
    if (demo) {
      for (const [key, scenario] of Object.entries(scenarios)) select.add(new Option(scenario[0], key));
    } else {
      places = await api("/localities");
      if (!places.length)
        throw Error(
          t(
            "No areas are available yet. You can still try the simulation.",
            "ప్రాంతాలు ఇంకా అందుబాటులో లేవు. నమూనా చూడండి.",
          ),
        );
      for (const p of places) select.add(new Option(area(p), p.id));
      const target = new URLSearchParams(location.search).get("locality");
      if (places.some((p) => String(p.id) === target)) select.value = target;
      $("open-alerts").disabled = false;
    }
    $("picker").hidden = !demo && places.length === 1;
    $("single").hidden = !$("picker").hidden;
    document.querySelector(".dot").hidden = false;
    setLabels();
    if (demo) {
      const selected = new URLSearchParams(location.search).get("scenario");
      const saved = readSession(demoKey);
      if (selected && Object.hasOwn(scenarios, selected)) {
        select.value = selected;
        await replay(seed(selected));
      } else if (saved && Object.hasOwn(scenarios, saved.key) && Array.isArray(saved.reports)) {
        select.value = saved.key;
        try {
          await replay(saved.reports);
        } catch (e) {
          if (![409, 422].includes(e.status)) throw e;
          await replay(seed(select.value));
        }
      } else await replay(seed(select.value));
    } else {
      await refreshData();
      bounds();
    }
  } catch (err) {
    warn(err);
  } finally {
    clearTimeout(reminder);
    $("loading").hidden = true;
    lock(false);
  }
}
function afterWrite(ok) {
  message(ok);
  activate($("tab-arrivals"));
  drawReceipts();
  drawHistory();
  suggestTimes();
  // The receipt confirms the write. The next entry can start while PAANI
  // refreshes the authoritative grouping, forecast and comparison scores.
  void refreshData({ background: true, saved: true });
}
async function undo(r) {
  if (busy || demo) return;
  lock(true);
  $("notice").hidden = true;
  try {
    await api("/reports/" + r.report_id + "/undo", {
      locality_id: r.locality_id,
      undo_token: r.undo_token,
    });
    receipts = receipts.filter((item) => item !== r);
    state.reports = state.reports.filter((item) => item.id !== r.report_id);
    afterWrite(t("Report removed from public history.", "నివేదికను చరిత్ర నుంచి తీసేశాం."));
  } catch (err) {
    if (err.status === 404) receipts = receipts.filter((item) => item !== r);
    drawReceipts();
    message(err.message, true);
  } finally {
    lock(false);
  }
}
async function submit(entry) {
  if (busy) return;
  lock(true);
  $("notice").hidden = true;
  message();
  const label = $("submit-label").textContent;
  set("submit-label", t("Saving…", "నమోదు చేస్తున్నాం…"));
  try {
    if (demo) {
      const rows = state.reports.map(({ actual_arrival, duration_minutes }) => ({
        actual_arrival,
        duration_minutes,
      }));
      await replay([...rows, entry]);
      message(t("Added to the simulation only.", "నమూనాలో మాత్రమే చేర్చాం."));
      activate($("tab-checks"));
    } else {
      const start = Date.now();
      const receipt = await api("/reports", entry);
      if (receipt.undo_token)
        receipts.unshift({ ...receipt, until: start + 600000, time: entry.actual_arrival });
      form.reset();
      const saved = Date.parse(entry.actual_arrival);
      const earlier = localDay(saved) < localDay(Date.now());
      // Mirror only a server-confirmed row. Keep private undo details out of history.
      state.reports = [
        { id: receipt.report_id, actual_arrival: entry.actual_arrival,
          duration_minutes: entry.duration_minutes, added_later: earlier },
        ...state.reports.filter((row) => row.id !== receipt.report_id),
      ].sort((a, b) => Date.parse(b.actual_arrival) - Date.parse(a.actual_arrival) || b.id - a.id)
        .slice(0, 250);
      timeMode = earlier ? "selected" : "today";
      arrivalDate.value = localDay(saved);
      bounds();
      historyMonth.value = "";
      afterWrite(receipt.same_time
        ? t("Report saved. Matching times count as one arrival.",
            "నివేదిక నమోదైంది. ఒకే సమయానికి వచ్చిన నివేదికలను ఒకే సరఫరాగా లెక్కిస్తాం.")
        : earlier
          ? t("Saved for " + date(saved, true) + ".", date(saved, true) + " వివరాలు నమోదయ్యాయి.")
          : t("Report saved.", "నివేదిక నమోదైంది."));
    }
  } catch (err) {
    if (!demo && err.periodCheck) {
      message();
      reviewReport(entry, err.periodCheck);
    } else message(err.message, true);
  } finally {
    set("submit-label", label);
    lock(false);
  }
}
form.onsubmit = (event) => {
  event.preventDefault();
  if (busy || !state || !select.value) return;
  const ms = Date.parse(arrivalDate.value + "T" + input.value + "+05:30");
  if (!Number.isFinite(ms) || (!demo && ms > Date.now())) {
    message(
      t(
        "Choose a date and time when water has already arrived.",
        "నీరు ఇప్పటికే వచ్చిన తేదీ, సమయాన్ని ఎంచుకోండి.",
      ),
      true,
    );
    return;
  }
  const entry = {
    actual_arrival: new Date(ms).toISOString(),
    duration_minutes: $("duration").value ? Number($("duration").value) : null,
  };
  if (demo) return submit(entry);
  if (entry.duration_minutes && ms + entry.duration_minutes * 60000 > Date.now()) {
    message(
      t(
        "That duration ends in the future. If water is still running, leave duration blank.",
        "ఈ వ్యవధి ప్రకారం సరఫరా ఇంకా ముగియలేదు. నీరు ఇంకా వస్తుంటే వ్యవధిని ఖాళీగా ఉంచండి.",
      ),
      true,
    );
    $("duration").focus();
    return;
  }
  reviewReport({ ...entry, locality_id: Number(select.value), source: "resident" });
};
function reviewReport(entry, check = null) {
  timeMode = "manual";
  const ms = Date.parse(entry.actual_arrival);
  pending = check ? { ...entry, confirmed_period: check.period } : entry;
  set("confirm-title", check ? t("Check AM or PM", "AM లేదా PM సరిచూడండి")
    : t("Share this report?", "నివేదికను అందరికీ చూపించాలా?"));
  set("publish-label", check ? t("Yes, " + clock(ms), "అవును, " + clock(ms))
    : t("Confirm report", "నిర్ధారించండి"));
  $("period-warning").hidden = !check;
  if (check) set("period-warning", t(
    "A report for " + date(check.reference, true) + " says " + clock(check.reference) + ". Did you mean " + clock(ms) + "?",
    date(check.reference, true) + " నివేదికలో సమయం " + clock(check.reference) + ". మీరు నమోదు చేసిన " + clock(ms) + " సరైనదేనా?",
  ));
  set(
    "confirm-value",
    select.selectedOptions[0].textContent +
      "\n" +
      date(ms, true) +
      " · " +
      clock(ms) +
      ([0, 12].includes(new Date(ms + 330 * 60000).getUTCHours())
        ? new Date(ms + 330 * 60000).getUTCHours() === 0
          ? t(" (midnight hour)", " (అర్ధరాత్రి)")
          : t(" (noon hour)", " (మధ్యాహ్నం)")
        : "") +
      " IST" +
      (entry.duration_minutes ? " · " + minutes(entry.duration_minutes) : ""),
  );
  const sameTime = state.reports.some((r) => Date.parse(r.actual_arrival) === ms);
  $("same-time-note").hidden = !sameTime;
  $("notify-warning").hidden = sameTime || Boolean(entry.duration_minutes) || Date.now() - ms >= 15 * 60000;
  $("earlier-note").hidden = sameTime || !$("notify-warning").hidden || arrivalDate.value >= localDay(Date.now());
  $("confirm").showModal();
}
$("publish").onclick = () => {
  if (!pending || busy || demo) return;
  const entry = pending;
  pending = null;
  $("confirm").close();
  submit(entry);
};
$("cancel").onclick = () => $("confirm").close();
$("confirm").onclose = () => {
  if (!$("confirm").open) pending = null;
};
$("now").onclick = () => {
  const [today, now] = localInput(Date.now()).split("T");
  arrivalDate.value = today;
  selectTime(now);
  suggestTimes();
  bounds();
};
$("prev-day").onclick = () => shiftDay(-1);
$("next-day").onclick = () => shiftDay(1);
arrivalDate.onfocus = bounds;
input.onfocus = () => {
  bounds();
  if (!demo && state && !busy && !refreshing && Date.now() - lastRead >= 15000)
    void load(false);
};
arrivalDate.oninput = arrivalDate.onchange = dayChanged;
input.oninput = input.onchange = () => {
  timeMode = "manual";
  markTime();
  message();
};
$("duration").oninput = () => {
  if (input.value) timeMode = "manual";
  message();
};
select.onchange = () => load();
$("reset-demo").onclick = () => load();
document.querySelectorAll("[data-gap]").forEach((btn) => (btn.onclick = () => fill(Number(btn.dataset.gap))));
$("refresh").onclick = () => (state ? load(false) : $("retry").click());
$("retry").onclick = () => (opening() || !select.value ? init() : load(!state));
window.addEventListener("online", () => {
  if (opening() && !busy && !$("notice").hidden) init();
});
$("lang").onclick = () => {
  telugu = !telugu;
  try {
    localStorage.setItem("paani-language", t("en", "te"));
  } catch {}
  setLabels();
  if (!$("report-message").classList.contains("error")) message();
  if (state) render(state);
};
function about(privacy) {
  $("method").hidden = privacy;
  $("privacy-title").hidden = privacy;
  set(
    "about-title",
    privacy
      ? t("Reports and privacy", "నివేదికలు మరియు గోప్యత")
      : t("How PAANI works", "ఇది ఎలా పనిచేస్తుంది"),
  );
  $("about").showModal();
  $("about").scrollTop = 0;
}
$("guide").onclick = () => about(false);
$("privacy").onclick = () => about(true);
$("dismiss").onclick = () => $("about").close();
function tick() {
  if (demo || !state || busy || document.hidden || $("confirm").open || $("estimate-dialog").open) return;
  if (timeMode === "today" && !form.contains(document.activeElement) &&
      arrivalDate.value !== localDay(Date.now())) fill();
  else bounds();
  if (!$("round-actions").hidden && !comparison.concealed()) render(state);
  else drawEstimate(state.prediction);
  if (receipts.some((r) => r.until <= Date.now())) drawReceipts();
  if (Date.now() - lastRead >= 120000 && $("notice").hidden && !form.contains(document.activeElement))
    load(false);
}
document.addEventListener("visibilitychange", tick);
document.addEventListener("visibilitychange", () => {
  void recordPageView();
});
window.addEventListener("pageshow", (event) => {
  // Back/forward cache restores a previous document without re-running init().
  if (!event.persisted) return;
  viewRecorded = false;
  void recordPageView();
});
setInterval(tick, 15000);
comparison.bind();
init();

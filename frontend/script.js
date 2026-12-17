const $ = (id) => document.getElementById(id);
const rules = { median: "Median", mean: "Mean", last_interval: "Last gap", policy: "PAANI" };
const hours = (value) => (value == null ? "—" : Number(Number(value).toFixed(2)) + " h");
const fmt = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
  hour12: true,
  timeZone: "Asia/Kolkata",
});
const time = (value) =>
  value
    ? fmt
        .format(new Date(value))
        .replace(" at ", ", ")
        .replace(/(am|pm)/, (x) => x.toUpperCase())
    : "—";
const inputTime = (ms) => new Date(ms + 330 * 60000).toISOString().slice(0, 16);
const set = (id, value) => {
  $(id).textContent = value;
};
const elm = (name, value) => Object.assign(document.createElement(name), { textContent: value });
const select = $("locality-select");
let demo,
  state,
  busy = false;
const scenarios = {
  start: ["Start with 3 arrivals", [24, 24]],
  original: ["Original example · 3 arrivals", [48, 50]],
  miss: ["One long gap · 8 arrivals", [24, 24, 48, 24, 24, 24, 24]],
  mixed: ["Variable gaps · 9 arrivals", [24, 26, 20, 28, 21, 27, 22, 24]],
  trend: ["Growing gaps · 9 arrivals", [20, 22, 24, 26, 28, 30, 32, 34]],
  empty: ["Start empty", []],
};

async function api(path, body) {
  const res = await fetch(
    path,
    body
      ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
      : { cache: "no-store" },
  );
  const data = await res.json();
  if (!res.ok)
    throw Error(typeof data.detail === "string" ? data.detail : "Check the arrival time and duration.");
  return data;
}

function seed(key) {
  if (key === "empty") return [];
  let ms = Date.parse(key === "original" ? "2026-12-12T06:00:00+05:30" : "2026-12-01T06:00:00+05:30");
  return [0, ...scenarios[key][1]].map((gap, index) => ({
    actual_arrival: new Date((ms += gap * 3600000)).toISOString(),
    duration_minutes: key === "original" && index < 2 ? 60 : 90,
  }));
}

function fill(gap) {
  const latest = state.reports[0]?.actual_arrival;
  $("arrival-time").value = latest ? inputTime(Date.parse(latest) + gap * 3600000) : "2026-12-01T06:00";
  $("duration").value = 90;
}

function row(id, cells) {
  const tr = document.createElement("tr");
  for (const cell of cells) tr.append(elm("td", cell));
  $(id).append(tr);
}

function showScores(p) {
  const count = p.backtest_count;
  set("count", count + (count === 1 ? " check" : " checks"));
  $("scores").replaceChildren();
  $("trials").replaceChildren();
  $("detail").hidden = !count;
  if (!count) {
    set(
      "worst",
      "The first check needs four separate arrivals. Two gaps set the estimate and the third tests it.",
    );
    return;
  }
  const results = p.backtest_mae_hours;
  const max = Math.max(...Object.values(results), 0.001);
  for (const [key, title] of Object.entries(rules)) {
    const score = document.createElement("div");
    score.className = "score";
    const track = document.createElement("div");
    track.className = "track";
    const bar = document.createElement("div");
    bar.className = "bar";
    bar.style.width = (results[key] / max) * 100 + "%";
    track.append(bar);
    score.append(elm("span", title), track, elm("strong", hours(results[key])));
    $("scores").append(score);
  }
  const worst = p.trials.reduce((a, b) => (b.error_hours > a.error_hours ? b : a));
  set(
    "worst",
    "Largest PAANI error · " +
      hours(worst.error_hours) +
      " · Estimated " +
      hours(worst.predicted_hours) +
      ", observed " +
      hours(worst.actual_hours) +
      ".",
  );
  for (const t of p.trials)
    row("trials", [
      "#" + t.report_number,
      rules[t.method],
      hours(t.predicted_hours),
      hours(t.actual_hours),
      hours(t.error_hours),
    ]);
}

function render(data) {
  state = data;
  const { prediction: p, reports, ledger } = data;
  const past =
    !demo &&
    p.predicted_next_arrival &&
    Date.parse(p.prediction_window_end || p.predicted_next_arrival) <= Date.now();
  const collapsed = p.backtest_count >= 5 && !p.prediction_window_start;
  const dateOnly = new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    timeZone: "Asia/Kolkata",
  });
  const rangeLabel = p.prediction_window_start
    ? time(p.prediction_window_start) + " – " + time(p.prediction_window_end)
    : "";
  set(
    "prediction",
    past
      ? "Waiting for a new report"
      : collapsed
        ? "Around " + dateOnly.format(new Date(p.predicted_next_arrival))
        : p.prediction_window_start
          ? rangeLabel
          : p.predicted_next_arrival
            ? time(p.predicted_next_arrival)
            : "More reports needed",
  );
  $("prediction").classList.toggle("interval", Boolean(rangeLabel && !past));
  set("status", past ? "Expired" : p.prediction_window_start ? "Provisional range" : "No range");
  set(
    "range",
    past
      ? "The previous estimate has passed."
      : collapsed
        ? "Timing uncertain. The past errors give a zero-width range, so it is hidden."
        : p.prediction_window_start
          ? "Based on earlier errors. Future timings can fall outside this range."
          : p.window_note,
  );
  set("latest", time(p.latest_arrival));
  set("rule", rules[p.forecast_method] || "—");
  set("gap", hours(p.next_gap_hours));
  set(
    "reason",
    p.observations < 2
      ? "Each neighbourhood has its own report history."
      : p.backtest_count >= 5
        ? "Lowest average error on earlier checks. An unreported arrival can make a gap look longer."
        : "Median used until five checks. Missing reports can make gaps look longer.",
  );
  showScores(p);
  set("n", reports.length + (reports.length === 1 ? " report" : " reports"));
  set("history-note", p.observations + " separate arrivals · 15-minute groups · Raw gaps below.");
  $("reports").replaceChildren();
  reports.forEach((r, i) =>
    row("reports", [
      time(r.actual_arrival),
      r.duration_minutes + " min",
      i + 1 < reports.length
        ? hours((Date.parse(r.actual_arrival) - Date.parse(reports[i + 1].actual_arrival)) / 3600000)
        : "—",
    ]),
  );
  $("saved").hidden = demo;
  $("ledger").replaceChildren();
  for (const f of ledger)
    row("ledger", [
      time(f.issued_at),
      time(f.predicted_at),
      time(f.actual_arrival),
      f.status,
      hours(f.error_hours),
    ]);
  if (!demo && !ledger.length) row("ledger", ["No saved forecasts yet.", "", "", "", ""]);
  $("dashboard").hidden = false;
  if (demo) fill(24);
  else {
    $("report-form").reset();
    $("arrival-time").max = inputTime(Date.now());
  }
}

function controls(active) {
  busy = !active;
  select.disabled = !active;
  document.querySelectorAll("#report-form button").forEach((btn) => (btn.disabled = !active));
}
function message(text, error = false) {
  $("report-message").classList.toggle("error", error);
  set("report-message", text);
}
function warn(e) {
  $("notice").hidden = false;
  set("notice", e.message || "Could not load reports.");
}
const overview = () => api("/localities/" + select.value + "/overview");
async function load(reset = false) {
  if (busy || !select.value) return;
  controls(false);
  $("notice").hidden = true;
  $("dashboard").hidden = true;
  $("detail").open = false;
  try {
    let data;
    if (demo) {
      let reports = seed(select.value);
      if (!reset) {
        try {
          const stored = JSON.parse(sessionStorage.getItem("paani-demo-v2"));
          if (stored && scenarios[stored.key]) {
            select.value = stored.key;
            reports = stored.reports;
          }
        } catch {}
      }
      data = await replay(reports);
    } else data = await overview();
    render(data);
    message(
      demo
        ? "Test reports are never saved to the database."
        : "Enter an actual arrival in Indian Standard Time.",
    );
  } catch (e) {
    warn(e);
  } finally {
    controls(true);
  }
}
async function replay(reports) {
  const data = await api("/demo/replay", { reports });
  try {
    sessionStorage.setItem("paani-demo-v2", JSON.stringify({ key: select.value, reports }));
  } catch {}
  return data;
}

$("report-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (busy) return;
  controls(false);
  $("notice").hidden = true;
  message("Updating…");
  let saved = false;
  try {
    const entry = {
      actual_arrival: new Date($("arrival-time").value + "+05:30").toISOString(),
      duration_minutes: Number($("duration").value),
    };
    if (demo) {
      const reports = state.reports.map(({ actual_arrival, duration_minutes }) => ({
        actual_arrival,
        duration_minutes,
      }));
      render(await replay([...reports, entry]));
      message("Test arrival added · Simulation only.");
    } else {
      await api("/reports", { ...entry, locality_id: Number(select.value), source: "resident" });
      saved = true;
      render(await overview());
      message("Report saved. The history is up to date.");
    }
  } catch (e) {
    message(saved ? "Saved. Refresh the page to see the new history." : e.message, true);
  } finally {
    controls(true);
  }
});
select.onchange = () => load(true);
$("reset-demo").onclick = () => load(true);
document.querySelectorAll("[data-gap]").forEach((b) => (b.onclick = () => fill(Number(b.dataset.gap))));
$("arrival-time").onfocus = () => {
  if (!demo) $("arrival-time").max = inputTime(Date.now());
};

async function init() {
  const config = await api("/health");
  demo = !config.resident_configured || new URLSearchParams(location.search).get("demo") === "1";
  set("mode", demo ? "Simulation · Test data" : "Resident reports");
  if (config.resident_configured) {
    $("switch").hidden = false;
    $("switch").href = demo ? "./" : "?demo=1";
    set("switch", demo ? "Resident view" : "Try simulation");
  }
  if (demo) {
    $("mode").classList.add("demo");
    $("picker").firstChild.nodeValue = "Test scenario";
    $("helpers").hidden = false;
    set("form-title", "Add a test arrival");
    set("save", "Add simulated report");
    set("intro", "Replay a fictional neighbourhood · December 2026 · IST");
    for (const [key, [name]] of Object.entries(scenarios)) select.add(new Option(name, key));
  } else {
    $("admin").hidden = !config.admin_configured;
    const places = await api("/localities");
    if (!places.length)
      throw Error(config.admin_configured
        ? "No localities yet. An administrator can add one below."
        : "No localities yet. Try the simulation while resident reporting is being set up.");
    for (const p of places) {
      // The original API example stored a placeholder. Any real name takes precedence.
      const label = p.name === "string" ? "Pilot area" : p.name;
      select.add(new Option(label, p.id));
    }
  }
  await load();
}
init().catch(warn);

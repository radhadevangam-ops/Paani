"use strict";

// The receipt is scoped to a single saved forecast. Never send a persistent browser ID.
const comparison = (() => {
  const memory = new Map();
  const keyFor = (lid) => "paani-round-v1-" + lid;
  const preferenceKey = (lid) => "paani-estimate-first-" + lid;
  const preview = new URLSearchParams(location.search).get("preview") === "1";
  let editing;

  function estimateFirst(lid) {
    const key = preferenceKey(lid);
    if (!memory.has(key)) {
      try {
        memory.set(key, localStorage.getItem(key) === "1");
      } catch {}
    }
    return memory.get(key) || false;
  }

  function choice(lid, id) {
    let record;
    try {
      record = JSON.parse(localStorage.getItem(keyFor(lid)));
    } catch {}
    const fallback = memory.get(lid);
    if (fallback?.id === id && fallback.done === "saved") return fallback;
    if (record?.id === id && record.done) return record;
    if (fallback?.id === id && fallback.done) return fallback;
    if (record?.id === id) return record;
    return fallback?.id === id ? fallback : { id };
  }
  function remember(lid, record) {
    memory.set(lid, record);
    try {
      localStorage.setItem(keyFor(lid), JSON.stringify(record));
    } catch {}
  }
  function openRound() {
    if (demo || preview || !state?.comparison?.open_forecast_id) return null;
    const id = state.comparison.open_forecast_id;
    const pending = state.ledger.find((f) => f.id === id && f.status === "pending");
    if (!pending || Date.parse(pending.predicted_at) <= Date.now()) return null;
    return pending;
  }
  function concealed() {
    const pending = openRound();
    return Boolean(pending && estimateFirst(select.value) && !choice(select.value, pending.id).done);
  }

  function draw() {
    const summary = state.comparison;
    $("comparison").hidden = demo || !summary;
    if (demo || !summary) return;
    const current = openRound();
    const first = estimateFirst(select.value);
    $("estimate-first").parentElement.hidden = preview;
    $("estimate-first").checked = first;
    let done = current && choice(select.value, current.id).done;
    // Once displayed, this round cannot be entered as a blind estimate.
    if (current && !done && !first) {
      done = "seen";
      remember(select.value, { id: current.id, done });
    }
    let note;
    if (done === "saved") {
      note = t(
        "Estimate saved. We’ll compare after the next report.",
        "అంచనా భద్రపరిచాం. తదుపరి నివేదిక వచ్చిన తర్వాత పోలుస్తాం.",
      );
    } else if (current && !done) {
      note = t(
        "You can submit a time before viewing the forecast. This is optional.",
        "PAANI అంచనా చూడటానికి ముందు మీ అంచనా పంపవచ్చు. ఇది మీ ఇష్టం.",
      );
    } else if (first && !preview) {
      note = t(
        "You can estimate first when the next forecast opens.",
        "తదుపరి అంచనా సిద్ధమైనప్పుడు ముందుగా మీ అంచనా పంపవచ్చు.",
      );
    } else {
      note = t(
        "See how close both estimates were to reported arrivals.",
        "నివాసుల అంచనాలు, PAANI అంచనాలు నీరు వచ్చిన సమయానికి ఎంత దగ్గరగా ఉన్నాయో చూడండి.",
      );
    }
    const n = summary.matched_events;
    if (!n) note += t(" No matched arrivals yet.", " పోల్చడానికి ఇంకా వివరాలు లేవు.");
    set("compare-note", note);
    const stats = $("compare-stats");
    stats.replaceChildren();
    if (n) {
      for (const [label, value] of [
        [t("Matched arrivals", "పోల్చిన సరఫరాలు"), n],
        [t("Estimates", "అంచనాలు"), summary.estimates],
        [t("PAANI avg. error", "PAANI సగటు తేడా"), hours(summary.paani_mae_hours)],
        [t("Residents’ avg. error", "నివాసుల సగటు తేడా"), hours(summary.resident_mae_hours)],
      ]) {
        const cell = node("div", label);
        cell.append(node("strong", value));
        stats.append(cell);
      }
    }
  }

  function bind() {
    const dialog = $("estimate-dialog");
    const input = $("estimate-time");
    const submit = $("submit-estimate");
    const fail = (text) => set("estimate-error", text);
    $("estimate-first").onchange = (event) => {
      const key = preferenceKey(select.value);
      memory.set(key, event.target.checked);
      try {
        localStorage.setItem(key, event.target.checked ? "1" : "0");
      } catch {}
      render(state);
    };
    $("show-estimate").onclick = () => {
      const current = openRound();
      if (current && concealed()) remember(select.value, { id: current.id, done: "seen" });
      render(state);
    };
    $("enter-estimate").onclick = () => {
      const current = openRound();
      if (!current || !concealed()) return render(state);
      const lid = select.value;
      const round = choice(lid, current.id);
      if (!round.receipt) {
        const bytes = crypto.getRandomValues(new Uint8Array(16));
        round.receipt = Array.from(bytes, (v) => v.toString(16).padStart(2, "0")).join("");
        remember(lid, round);
      }
      editing = { lid, ...round };
      const now = Date.now();
      input.min = localInput(now + 60000);
      input.max = localInput(now + 30 * 86400000);
      input.value = "";
      fail("");
      set("estimate-area", select.selectedOptions[0].textContent);
      dialog.showModal();
    };

    $("estimate-form").onsubmit = async (event) => {
      event.preventDefault();
      if (busy || !editing) return;
      const { lid, id, receipt } = editing;
      if (lid !== select.value || id !== openRound()?.id || !concealed()) {
        fail(t("This forecast has closed. Refresh the page.", "ఈ అంచనా ముగిసింది. పేజీని మళ్లీ తెరవండి."));
        return;
      }
      const ms = Date.parse(input.value + "+05:30");
      if (!Number.isFinite(ms) || ms <= Date.now() || ms > Date.now() + 30 * 86400000) {
        fail(t("Choose a future time within 30 days.", "రాబోయే 30 రోజుల్లో సమయం ఎంచుకోండి."));
        return;
      }
      fail("");
      submit.disabled = true;
      lock(true);
      try {
        await api("/localities/" + lid + "/estimates", {
          forecast_id: id,
          predicted_at: new Date(ms).toISOString(),
          receipt,
        });
        remember(lid, { id, done: "saved" });
        dialog.close();
        render(state);
      } catch (error) {
        if (error.status === 409) {
          fail(
            t(
              "This forecast closed or your estimate was already saved. Close and refresh.",
              "ఈ అంచనా ముగిసింది లేదా మీ అంచనా ఇప్పటికే నమోదైంది. మూసివేసి మళ్లీ తెరవండి.",
            ),
          );
        } else {
          fail(error.message);
        }
      } finally {
        submit.disabled = false;
        lock(false);
      }
    };

    window.addEventListener("storage", (event) => {
      if (event.key === preferenceKey(select.value)) memory.delete(event.key);
      else if (event.key !== keyFor(select.value)) return;
      if (demo || !state) return;
      if (dialog.open && !concealed()) dialog.close();
      render(state);
    });
  }
  return { bind, draw, concealed, openRound };
})();

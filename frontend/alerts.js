"use strict";

(() => {
  const dialog = $("alert-dialog");
  const enable = $("enable-alerts");
  const disable = $("disable-alerts");
  const test = $("test-alerts");
  const status = (text) => set("alert-status", text);
  let manager, key, subscription, saved, working = false;

  function device() {
    const { endpoint, keys } = subscription.toJSON();
    return { endpoint, p256dh: keys.p256dh, auth: keys.auth };
  }

  async function loadPublicKey() {
    const { key: encoded } = await api("/push/key");
    const bytes = atob(encoded.replace(/-/g, "+").replace(/_/g, "/"));
    key = Uint8Array.from(bytes, (ch) => ch.charCodeAt(0));
  }

  function resetActions() {
    enable.hidden = disable.hidden = test.hidden = true;
  }

  function actions(message) {
    const active = Boolean(saved?.locality_id);
    const here = saved?.locality_id === Number(select.value);
    const current = here && saved.language === t("en", "te");
    test.hidden = !current;
    disable.hidden = !active;
    enable.hidden = current;
    if (!active) {
      status(message || t(
        "Allow notifications to get alerts even when PAANI is closed. Supply can reach each home at a different time.",
        "PAANI మూసి ఉన్నా అలర్ట్‌లు రావాలంటే నోటిఫికేషన్‌లకు అనుమతి ఇవ్వండి. ప్రతి ఇంటికీ వేర్వేరు సమయాల్లో నీరు రావచ్చు.",
      ));
      enable.textContent = t("Turn on alerts", "అలర్ట్‌లు ఆన్ చేయండి");
      return;
    }
    const place = places.find((p) => p.id === saved.locality_id);
    const name = place ? area(place) : t("another area", "మరో ప్రాంతం");
    const language = saved.language === "te" ? "తెలుగు" : "English";
    status(message || t("Alerts are on for " + name + " · " + language,
      name + " ప్రాంతానికి అలర్ట్‌లు ఆన్‌లో ఉన్నాయి · " + language));
    enable.textContent = here
      ? t("Get alerts in English", "తెలుగులో అలర్ట్‌లు పొందండి")
      : t("Switch alerts to ", "అలర్ట్‌ల ప్రాంతం మార్చండి · ") + select.selectedOptions[0].textContent;
  }

  function denied() {
    resetActions();
    status(t(
      "Notifications are blocked. Allow them for PAANI in your browser or phone settings, then reopen Water alerts.",
      "నోటిఫికేషన్‌లు బ్లాక్ అయ్యాయి. ఫోన్ లేదా బ్రౌజర్ సెట్టింగ్స్‌లో PAANIకి అనుమతి ఇచ్చి మళ్లీ ప్రయత్నించండి.",
    ));
  }

  async function perform(task) {
    if (working) return;
    working = true;
    enable.disabled = disable.disabled = test.disabled = true;
    try {
      await task();
    } catch (error) {
      if (window.Notification?.permission === "denied") return denied();
      if ((error.status === 410 || error.status === 409) && subscription) {
        resetActions();
        saved = null;
        await subscription.unsubscribe().catch(() => {});
        subscription = null;
        status(t("Reopen Water alerts to renew this subscription.", "అలర్ట్‌లు మళ్లీ ఆన్ చేయడానికి నీటి అలర్ట్‌లు తెరవండి."));
      } else if (error.status === 502) {
        status(t("Couldn’t send the test. Please try again in a minute.",
          "పరీక్ష అలర్ట్ పంపలేకపోయాం. ఒక నిమిషం తర్వాత మళ్లీ ప్రయత్నించండి."));
      } else if (error.status === 429) {
        status(t("Wait a minute and try again.", "ఒక నిమిషం ఆగి మళ్లీ ప్రయత్నించండి."));
      } else if (error.status === 422) {
        status(t("This browser’s push service is unsupported. Try Chrome or Safari.",
          "ఈ బ్రౌజర్‌లో అలర్ట్‌లు అందుబాటులో లేవు. Chrome లేదా Safari వాడండి."));
      } else {
        status(t("Couldn’t confirm the change. Check your connection and reopen Water alerts.",
          "మార్పు జరిగిందో తెలియలేదు. ఇంటర్నెట్ కనెక్షన్ చూసి మళ్లీ ప్రయత్నించండి."));
      }
    } finally {
      working = false;
      enable.disabled = disable.disabled = test.disabled = false;
    }
  }

  $("open-alerts").onclick = () => {
    if (demo || !select.value) return;
    set("alert-place", select.selectedOptions[0].textContent);
    dialog.showModal();
    if (working) return;
    resetActions();
    const ios = /iPhone|iPad|iPod/.test(navigator.userAgent) ||
      (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
    if (ios && !navigator.standalone && !matchMedia("(display-mode: standalone)").matches) {
      status(t(
        "On iPhone or iPad (16.4 or later), open PAANI in Safari. Tap Share → Add to Home Screen → Add. Open the new icon and tap Water alerts.",
        "iPhone లేదా iPad (16.4 లేదా తర్వాతి వెర్షన్) లో Safari తెరిచి Share → Add to Home Screen → Add నొక్కండి. కొత్త ఐకాన్ నుంచి PAANI తెరిచి నీటి అలర్ట్‌లు నొక్కండి.",
      ));
      return;
    }
    if (!workerRegistration || !("PushManager" in window) || !("Notification" in window)) {
      status(t("Open PAANI in Chrome on Android or from your iPhone or iPad Home Screen.",
        "Androidలో Chrome లేదా iPhone, iPadలో హోమ్ స్క్రీన్ నుంచి PAANI తెరవండి."));
      return;
    }
    if (Notification.permission === "denied") return denied();
    status(t("Checking this device…", "ఈ పరికరాన్ని తనిఖీ చేస్తున్నాం…"));
    perform(async () => {
      if (!(await workerRegistration)) throw Error("Worker unavailable");
      const ready = await Promise.race([
        navigator.serviceWorker.ready,
        new Promise((_, reject) => setTimeout(() => reject(Error("Worker timeout")), 10000)),
      ]);
      manager = ready.pushManager;
      subscription = await manager.getSubscription();
      saved = subscription ? await api("/push/status", device()) : null;
      if (!subscription) await loadPublicKey();
      actions();
    });
  };

  enable.onclick = () => perform(async () => {
    const preferences = { locality_id: Number(select.value), language: t("en", "te") };
    // Ask only on a deliberate tap. Fetch the public key before this user gesture.
    if (Notification.permission !== "granted") {
      const permission = await Notification.requestPermission();
      if (permission === "denied") return denied();
      if (permission !== "granted") {
        actions(t("Alerts are still off.", "అలర్ట్‌లు ఇంకా ఆఫ్‌లో ఉన్నాయి."));
        return;
      }
    }
    status(t("Turning on alerts…", "అలర్ట్‌లు ఆన్ చేస్తున్నాం…"));
    if (!subscription) {
      subscription = await manager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
    }
    saved = await api("/push/subscribe", { ...device(), ...preferences });
    actions();
  });
  disable.onclick = () => perform(async () => {
    saved = await api("/push/unsubscribe", device());
    // The server has already removed this subscription even if the browser is offline.
    await subscription.unsubscribe().catch(() => {});
    subscription = null;
    resetActions();
    status(t("Alerts are off on this device.", "ఈ పరికరంలో అలర్ట్‌లు ఆపేశాం."));
  });
  test.onclick = () => perform(async () => {
    status(t("Sending a test…", "పరీక్ష అలర్ట్ పంపుతున్నాం…"));
    await api("/push/test", device());
    status(t(
      "Test sent to this device. If it doesn’t appear, check notification and Focus settings. No report was added.",
      "ఈ పరికరానికి పరీక్ష అలర్ట్ పంపాం. కనిపించకపోతే నోటిఫికేషన్, Focus సెట్టింగ్స్ చూడండి. నివేదిక నమోదు కాలేదు.",
    ));
  });
})();

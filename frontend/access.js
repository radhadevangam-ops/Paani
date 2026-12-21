"use strict";

let workerRegistration;

// Separate from the report form. None of these controls submit reports or count views.
(() => {
  const share = $("share-dialog");
  const install = $("install-dialog");
  const link = $("resident-link");
  const status = (message) => set("share-status", message);
  const display = window.matchMedia("(display-mode: standalone)");
  let prompt;
  let qr;

  function syncInstall() {
    $("install").hidden = display.matches || navigator.standalone === true;
    $("install-now").hidden = !prompt;
  }
  syncInstall();
  display.addEventListener?.("change", syncInstall);
  window.addEventListener("beforeinstallprompt", (event) => {
    if (demo) return;
    event.preventDefault();
    prompt = event;
    syncInstall();
  });
  window.addEventListener("appinstalled", () => {
    prompt = null;
    $("install").hidden = true;
    install.close();
  });

  async function addToHome() {
    if (prompt) {
      const current = prompt;
      prompt = null;
      $("install-now").hidden = true;
      try {
        await current.prompt();
        const choice = await current.userChoice;
        if (choice.outcome === "accepted") install.close();
        return;
      } catch {
        // Some embedded browsers only support the manual menu steps.
      }
    }
    if (!install.open) install.showModal();
  }

  $("install").onclick = addToHome;
  $("install-now").onclick = addToHome;
  document.querySelectorAll("[data-dismiss]").forEach((button) => {
    button.onclick = () => button.closest("dialog").close();
  });

  $("send-qr").hidden = !navigator.share;
  $("show-qr").onclick = async () => {
    status("");
    share.showModal();
    // Prepare the image ahead of the next tap. Sharing requires a fresh user gesture.
    if (!qr && navigator.share && navigator.canShare) {
      try {
        const response = await fetch($("qr-image").src);
        if (!response.ok) return;
        const file = new File([await response.blob()], "PAANI-QR.png", { type: "image/png" });
        if (navigator.canShare({ files: [file] })) qr = file;
      } catch {
        // The same resident link remains available when sharing files isn't supported.
      }
    }
  };
  $("send-qr").onclick = async () => {
    status("");
    try {
      await navigator.share(qr ? { title: "PAANI", files: [qr] } : { title: "PAANI", url: link.href });
    } catch (error) {
      if (error.name !== "AbortError")
        status(t("Save the QR code or copy the link instead.", "QR కోడ్ సేవ్ చేయండి లేదా లింక్ కాపీ చేయండి."));
    }
  };
  $("copy-link").onclick = async () => {
    try {
      await navigator.clipboard.writeText(link.href);
      status(t("Link copied.", "లింక్ కాపీ అయింది."));
    } catch {
      link.focus();
      status(t("Press and hold the link to copy it.", "కాపీ చేయడానికి లింక్‌ను నొక్కి పట్టుకోండి."));
    }
  };

  // Share the existing worker with the opt-in alert control.
  if (!requestedDemo && "serviceWorker" in navigator && window.isSecureContext) {
    workerRegistration = navigator.serviceWorker.register("./sw.js").catch(() => {
      // Online reporting remains available in browsers without service worker access.
    });
  }
})();

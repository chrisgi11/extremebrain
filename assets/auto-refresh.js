/* Check a tiny, same-origin publication marker every 15 minutes.
 * Never interrupt the reader when the edition is unchanged or the check fails. */
(() => {
  "use strict";
  const INTERVAL_MS = 15 * 60 * 1000;
  const TIMEOUT_MS = 10 * 1000;
  const edition = document.querySelector(".edition time");
  const current = Date.parse(edition?.getAttribute("datetime") || "");
  if (!Number.isFinite(current)) return;

  let lastCheck = Date.now();
  let checking = false;
  let reloading = false;

  async function checkForEdition() {
    if (checking || reloading) return;
    checking = true;
    lastCheck = Date.now();
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), TIMEOUT_MS);
    try {
      const url = new URL("edition.json", window.location.href);
      // Bypass stale browser/CDN responses without changing the page URL.
      url.searchParams.set("_check", String(lastCheck));
      const response = await fetch(url, {
        cache: "no-store",
        credentials: "same-origin",
        signal: controller.signal
      });
      if (!response.ok) return;
      const marker = await response.json();
      const latest = typeof marker.edition === "string" ? Date.parse(marker.edition) : NaN;
      if (Number.isFinite(latest) && latest > current) {
        reloading = true;
        window.location.reload();
      }
    } catch {
      // A connection, timeout, invalid JSON or missing marker is not a reason to reload.
    } finally {
      clearTimeout(timeout);
      checking = false;
    }
  }

  setInterval(checkForEdition, INTERVAL_MS);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && Date.now() - lastCheck >= INTERVAL_MS) {
      return checkForEdition();
    }
  });
})();

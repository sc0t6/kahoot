/* Isolated-world bridge: page (inject.js) <-> background fetch worker. */
(() => {
  const SRC = "kahoot-auto";
  const DEFAULTS = { enabled: true, mode: "correct", delayMs: 250, quizId: "" };
  let cfg = { ...DEFAULTS };

  const push = () => window.postMessage({ source: SRC, type: "config", config: cfg }, "*");

  chrome.storage.local.get(DEFAULTS, (got) => { cfg = { ...DEFAULTS, ...got }; push(); });
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== "local") return;
    for (const k of Object.keys(DEFAULTS)) {
      if (changes[k]) cfg[k] = changes[k].newValue;
    }
    push();
  });

  window.addEventListener("message", (ev) => {
    if (ev.source !== window || !ev.data || ev.data.source !== SRC) return;
    if (ev.data.type === "configRequest") return push();
    if (ev.data.type !== "getQuiz") return;
    const { reqId, uuid, title, counts } = ev.data;
    chrome.runtime.sendMessage({ type: "getQuiz", uuid, title, counts }, (res) => {
      window.postMessage({
        source: SRC, type: "quizKey", reqId,
        key: res && res.key, error: res && res.error,
      }, "*");
    });
  });
})();

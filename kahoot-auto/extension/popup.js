const DEFAULTS = { enabled: true, mode: "correct", delayMs: 250, quizId: "" };
const $ = (id) => document.getElementById(id);

function save() {
  chrome.storage.local.set({
    enabled: $("enabled").checked,
    mode: $("mode").value,
    delayMs: Number($("delayMs").value),
    quizId: $("quizId").value.trim(),
  });
  $("delayVal").textContent = $("delayMs").value + "ms";
}

chrome.storage.local.get(DEFAULTS, (cfg) => {
  $("enabled").checked = cfg.enabled;
  $("mode").value = cfg.mode;
  $("delayMs").value = cfg.delayMs;
  $("quizId").value = cfg.quizId || "";
  $("delayVal").textContent = cfg.delayMs + "ms";
});

for (const id of ["enabled", "mode", "delayMs", "quizId"]) {
  $(id).addEventListener("input", save);
  $(id).addEventListener("change", save);
}

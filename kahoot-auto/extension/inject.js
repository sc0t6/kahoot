/* Kahoot Auto Answerer - page-world hook.
   Wraps WebSocket before Kahoot loads, watches CometD frames:
   id 9 START_QUIZ -> resolve answer key (via content.js/background fetch)
   id 2 START_QUESTION -> answer id 45 after config.delayMs (0-1500) */
(() => {
  if (window.__kahootAutoInstalled) return;
  window.__kahootAutoInstalled = true;

  const SRC = "kahoot-auto";
  const cfg = { enabled: true, mode: "correct", delayMs: 250, quizId: "" };
  const states = new Map(); // ws -> state
  let reqSeq = 0;
  const pending = new Map(); // reqId -> state

  function toast(text) {
    let el = document.getElementById("ka-auto-toast");
    if (!el) {
      el = document.createElement("div");
      el.id = "ka-auto-toast";
      el.style.cssText = "position:fixed;right:12px;bottom:12px;z-index:2147483647;" +
        "background:#111;color:#7CFC9A;font:12px monospace;padding:8px 12px;" +
        "border:1px solid #2a2;border-radius:6px;opacity:.92;pointer-events:none";
      (document.documentElement || document.body).appendChild(el);
    }
    el.textContent = "[kahoot-auto] " + text;
    el.style.display = "block";
    clearTimeout(el._t);
    el._t = setTimeout(() => (el.style.display = "none"), 4000);
  }
  const log = (...a) => console.info("[kahoot-auto]", ...a);

  window.addEventListener("message", (ev) => {
    if (ev.source !== window || !ev.data || ev.data.source !== SRC) return;
    if (ev.data.type === "config") Object.assign(cfg, ev.data.config || {});
    else if (ev.data.type === "configRequest") {
      window.postMessage({ source: SRC, type: "configRequest" }, "*");
    } else if (ev.data.type === "quizKey") {
      const st = pending.get(ev.data.reqId);
      pending.delete(ev.data.reqId);
      if (!st) return;
      if (ev.data.key) {
        st.key = ev.data.key;
        log("answer key loaded,", st.key.length, "blocks");
        toast("answer key loaded (" + st.key.length + " questions), mode=" + cfg.mode);
      } else {
        log("answer key unavailable:", ev.data.error || "unknown");
        toast("no answer key (" + (ev.data.error || "private quiz?") + ") - random fallback");
      }
    }
  });
  window.postMessage({ source: SRC, type: "configRequest" }, "*");

  function requestKey(st, req) {
    const reqId = ++reqSeq;
    pending.set(reqId, st);
    window.postMessage({ source: SRC, type: "getQuiz", reqId, ...req }, "*");
  }

  function resolveKey(st, content) {
    if (cfg.quizId) return requestKey(st, { uuid: cfg.quizId });
    const uuid = content && (content.quizId || content.quizID || content.uuid);
    if (uuid) return requestKey(st, { uuid });
    const title = content && (content.quizName || content.quizTitle);
    if (title) return requestKey(st, { title, counts: content.quizQuestionAnswers || [] });
    log("START_QUIZ without quiz id/title; set quizId in extension popup");
  }

  const TEXT_TYPES = ["open_ended", "brainstorming", "word_cloud", "feedback"];

  function pick(st, content) {
    const idx = content.gameBlockIndex || 0;
    const entry = st.key && st.key[idx];
    const qtype = (entry && entry.type) || content.type || "quiz";
    if (qtype === "slider") {
      const lo = entry?.min ?? content.minRange ?? 0;
      const hi = entry?.max ?? content.maxRange ?? 100;
      return { qtype, choice: Math.round((lo + hi) / 2) };
    }
    if (TEXT_TYPES.includes(qtype)) return { qtype, text: "idk" };
    if (cfg.mode === "correct" && entry && entry.choice != null) {
      return { qtype, choice: entry.choice };
    }
    const n = content.numberOfChoices || 4;
    return { qtype, choice: Math.floor(Math.random() * n) };
  }

  function answer(st, ws, content) {
    const idx = content.gameBlockIndex || 0;
    if (st.answered.has(idx)) return;
    st.answered.add(idx);
    st.qStart = Date.now();
    const { qtype, choice, text } = pick(st, content);
    const lag = () => Date.now() - st.qStart;
    setTimeout(() => {
      if (!cfg.enabled || !st.clientId) return;
      const body = { type: qtype, questionIndex: idx, meta: { lag: lag() } };
      if (text != null) body.text = text; else body.choice = choice;
      const packet = [{
        id: ++st.maxId,
        channel: "/service/controller",
        data: {
          id: 45, type: "message", gameid: st.pin, host: "kahoot.it",
          content: JSON.stringify(body),
        },
        clientId: String(st.clientId),
        ext: {},
      }];
      try {
        st.rawSend.call(ws, JSON.stringify(packet));
        const label = Array.isArray(choice) ? choice.join(",") : (text ?? choice);
        log(`Q${idx + 1} -> ${label} (${qtype})`);
        toast(`Q${idx + 1} -> ${label}`);
      } catch (e) { log("answer send failed:", e); }
    }, cfg.delayMs);
  }

  function hookSocket(ws, url) {
    const m = /cometd\/(\d+)\//.exec(url || "");
    const st = {
      pin: m ? m[1] : "", clientId: null, maxId: 0,
      key: null, answered: new Set(), qStart: 0,
      rawSend: ws.send.bind(ws),
    };
    states.set(ws, st);

    ws.send = function (data) {  // sniff client's own ids/clientId for packet shape
      try {
        const pkt = JSON.parse(data)[0];
        if (pkt.clientId) st.clientId = pkt.clientId;
        if (typeof pkt.id === "number") st.maxId = Math.max(st.maxId, pkt.id);
      } catch (_) {}
      return st.rawSend.call(ws, data);
    };

    ws.addEventListener("message", (ev) => {
      if (typeof ev.data !== "string") return;
      let frames;
      try { frames = JSON.parse(ev.data); } catch (_) { return; }
      if (!Array.isArray(frames)) frames = [frames];
      for (const msg of frames) {
        if (msg.ext && msg.ext.ack === true && msg.clientId) st.clientId = msg.clientId;
        const data = msg.data;
        if (!data || data.id == null) continue;
        let content = {};
        if (typeof data.content === "string") {
          try { content = JSON.parse(data.content); } catch (_) {}
        }
        if (data.id === 9) resolveKey(st, content);          // START_QUIZ
        else if (data.id === 2) answer(st, ws, content);     // START_QUESTION
        else if (data.id === 53) toast("host 2FA on - bot cannot pass sequence");
      }
    });

    if (cfg.quizId) requestKey(st, { uuid: cfg.quizId });     // prefetch before start
    log("hooked cometd socket pin=" + st.pin);
  }

  const OrigWS = window.WebSocket;
  function WrappedWS(url, protocols) {
    const ws = protocols ? new OrigWS(url, protocols) : new OrigWS(url);
    try { hookSocket(ws, url); } catch (e) { log("hook failed:", e); }
    return ws;
  }
  WrappedWS.prototype = OrigWS.prototype;
  for (const k of ["CONNECTING", "OPEN", "CLOSING", "CLOSED"]) WrappedWS[k] = OrigWS[k];
  window.WebSocket = WrappedWS;
  log("installed, delay=" + cfg.delayMs + "ms mode=" + cfg.mode);
})();

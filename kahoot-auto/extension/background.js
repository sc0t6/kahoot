/* Resolves answer keys. Runs as service worker: host_permissions skip CORS.
  play.kahoot.it/rest/kahoots/{uuid} is public (verified live). */
const QUIZ_API = "https://play.kahoot.it/rest/kahoots/";
const SEARCH_API = "https://create.kahoot.it/rest/kahoots/";

function buildKey(quiz) {
  return (quiz.questions || []).map((q) => {
    const correct = [];
    (q.choices || []).forEach((c, j) => { if (c.correct) correct.push(j); });
    return {
      type: q.type || "quiz",
      choice: correct.length === 1 ? correct[0] : correct.length > 1 ? correct : null,
      min: q.minRange, max: q.maxRange,
    };
  });
}

async function fetchQuiz(uuid) {
  const r = await fetch(QUIZ_API + encodeURIComponent(uuid));
  if (!r.ok) throw new Error("quiz fetch HTTP " + r.status);
  return r.json();
}

function fingerprintOk(quiz, counts) {
  const qs = quiz.questions || [];
  if (!counts || !counts.length || qs.length !== counts.length) return false;
  return qs.every((q, i) => !q.choices || !q.choices.length || q.choices.length === counts[i]);
}

async function searchByTitle(title, counts) {
  const url = SEARCH_API + "?query=" + encodeURIComponent(title) + "&limit=20";
  const r = await fetch(url);
  if (!r.ok) throw new Error("search HTTP " + r.status);
  const entities = (await r.json()).entities || [];
  const cards = entities.map((e) => e.card).filter((c) => c && c.uuid);
  const exact = cards.filter((c) => c.title === title);
  const pool = (exact.length ? exact : cards).slice(0, 5);
  for (const card of pool) {
    try {
      const quiz = await fetchQuiz(card.uuid);
      if (fingerprintOk(quiz, counts) || !exact.length) return quiz;
    } catch (_) { /* try next candidate */ }
  }
  throw new Error("no public quiz matched (private?) - set quizId in popup");
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (!msg || msg.type !== "getQuiz") return false;
  (async () => {
    try {
      const quiz = msg.uuid ? await fetchQuiz(msg.uuid)
                            : await searchByTitle(msg.title || "", msg.counts);
      sendResponse({ key: buildKey(quiz) });
    } catch (e) {
      sendResponse({ error: String(e.message || e) });
    }
  })();
  return true; // async response
});

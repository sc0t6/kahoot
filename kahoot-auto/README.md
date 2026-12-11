# kahoot-auto

Auto Kahoot responder. Joins by PIN, pulls the public answer key, answers every question.

## Three ways to run it

1. **Browser extension (recommended)** — `extension/` folder. Chrome: `chrome://extensions` → Developer mode → Load unpacked → pick `extension/`.
   Then just play on kahoot.it; answers fire 0-1500ms after each question (popup sets delay/mode).
2. **Bat fallback** — double-click `kahoot-auto.bat`, type PIN. Same bot, no browser.
3. **Website** — open `website/index.html`: real kahoot.it embedded fullscreen; extension injects into the frame too (`all_frames`).

## Run (standalone bot)

```
pip install -r requirements.txt
python kahoot_auto.py <PIN> [name]
```

Options:

- `--quiz-id <uuid|host-url>` — answer key by explicit quiz id (host URL from `play.kahoot.it/v2/lobby?quizId=...`). Fastest, works even for unlisted quizzes the API exposes.
- `--mode random` — ignore the key, answer randomly.
- `--delay 0.25` — seconds to wait before each answer (default 0.25).

Without `--quiz-id` it resolves the key itself: quiz id from the game packets, else public title search verified by the per-question choice-count fingerprint. Private/unpublished quizzes have no public key — those fall back to random with a warning.

## Check an answer key without joining

```
python kahoot_auto.py --dry-run <quiz-uuid-or-url>
```

## How it works

1. `GET kahoot.it/reserve/session/{pin}` — solve the arithmetic challenge, XOR with `x-kahoot-session-token` → session token.
2. `wss://kahoot.it/cometd/{pin}/{token}/` — CometD handshake/connect, login on `/service/controller`, namerator packet (id 16).
3. On START_QUESTION (id 2) send the correct choice (id 45) with measured lag.
4. Answer key from `play.kahoot.it/rest/kahoots/{uuid}` (public JSON, `choices[].correct`).

## Limits

- Normal games only. Team/collaboration joins and host 2FA sequence games are not handled (bot sits in lobby / prints a note).
- Jumble blocks: sends correct set; order may be wrong.
- No reconnect: Kahoot session tokens are single-use.
- Tests: `python test_selfcheck.py` (offline checks for solver, token merge, answer key).

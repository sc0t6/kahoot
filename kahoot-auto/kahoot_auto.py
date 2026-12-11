#!/usr/bin/env python3
"""Auto Kahoot responder.

Joins a game by PIN, resolves the public answer key for the quiz
(by --quiz-id, by an id in the game packets, or by public title search),
and answers every quiz block correctly (or randomly with --mode random).

Protocol: Kahoot CometD over websocket (same flow as Pyhoot / kbot):
  GET  kahoot.it/reserve/session/{pin} -> challenge + x-kahoot-session-token
  wss  kahoot.it/cometd/{pin}/{token}/ -> /meta/handshake, /meta/connect,
       /service/controller login, id16 namerator, id45 answers.
Answer key: GET play.kahoot.it/rest/kahoots/{uuid} (public, no login).
"""
import argparse
import base64
import json
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
HOST = "kahoot.it"
QUIZ_API = "https://play.kahoot.it/rest/kahoots/"
SEARCH_API = "https://create.kahoot.it/rest/kahoots/"
COLORS = ["RED", "BLUE", "YELLOW", "GREEN"]


class KahootError(Exception):
    pass


def http_get(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    return urllib.request.urlopen(req, timeout=timeout)


def solve_challenge(text):
    """Decode the anti-bot arithmetic blob from reserve/session."""
    m = re.search(r"'(.*)'.*offset\s=(.*?);.*%\s(\d+)\)\s\+\s(\d+)\)",
                  text, re.S)
    if not m:
        raise KahootError(f"unrecognized challenge format: {text[:120]!r}")
    s, offset_expr, mod, add = m.groups()
    expr = offset_expr.replace("\t", "").replace("\u2003", "").strip()
    if not re.fullmatch(r"[0-9+\-*/().\s]+", expr):
        raise KahootError(f"unsafe challenge offset expr: {expr!r}")
    offset = eval(expr, {"__builtins__": {}}, {})  # sanitized above: digits/ops only
    return "".join(chr((ord(c) * i + offset) % int(mod) + int(add))
                   for i, c in enumerate(s))


def merge_token(header_token, challenge_token):
    pad = "=" * ((4 - len(header_token) % 4) % 4)
    decoded = base64.b64decode(header_token + pad).decode("utf-8")
    return "".join(chr(ord(c) ^ ord(challenge_token[i % len(challenge_token)]))
                   for i, c in enumerate(decoded))


def get_session(pin):
    """Return (websocket token, session info dict without challenge)."""
    url = f"https://{HOST}/reserve/session/{pin}/?{int(time.time())}"
    try:
        resp = http_get(url)
    except urllib.error.HTTPError as e:
        raise KahootError(f"reserve/session HTTP {e.code} for pin {pin}")
    body = resp.read().decode("utf-8", "replace")
    if body.strip() == "Not found":
        raise KahootError(f"pin {pin} not found (no live game?)")
    info = json.loads(body)
    challenge = info.pop("challenge", None)
    header_token = resp.headers.get("x-kahoot-session-token")
    if not challenge or not header_token:
        raise KahootError("reserve/session missing challenge or session token")
    return merge_token(header_token, solve_challenge(challenge)), info


def fetch_quiz(uuid):
    try:
        with http_get(QUIZ_API + uuid) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise KahootError(f"quiz fetch HTTP {e.code} for uuid {uuid} (private quiz?)")


def build_answer_key(quiz):
    """question index -> {'type': ..., 'choice': int|list} from public quiz JSON."""
    key = {}
    for i, q in enumerate(quiz.get("questions", [])):
        correct = [j for j, c in enumerate(q.get("choices", [])) if c.get("correct")]
        if len(correct) == 1:
            choice = correct[0]
        elif correct:
            choice = correct
        else:
            choice = None
        key[i] = {"type": q.get("type", "quiz"), "choice": choice, "raw": q}
    return key


def fingerprint_ok(quiz, expected_counts):
    if not expected_counts or len(quiz.get("questions", [])) != len(expected_counts):
        return False
    return all(len(q.get("choices", [])) == n
               for q, n in zip(quiz["questions"], expected_counts) if q.get("choices"))


def search_quiz_by_title(title, expected_counts):
    """Public title search; verify candidates by choice-count fingerprint."""
    url = SEARCH_API + "?" + urllib.parse.urlencode(
        {"query": title, "limit": 20})
    try:
        with http_get(url) as r:
            entities = json.loads(r.read().decode("utf-8")).get("entities", [])
    except Exception as e:
        raise KahootError(f"quiz title search failed: {e}")
    exact = [e["card"]["uuid"] for e in entities
             if e.get("card", {}).get("title") == title]
    pool = exact or [e["card"]["uuid"] for e in entities if e.get("card", {}).get("uuid")]
    last_err = None
    for uuid in pool[:5]:
        try:
            quiz = fetch_quiz(uuid)
        except KahootError as e:
            last_err = e
            continue
        if fingerprint_ok(quiz, expected_counts) or not exact:
            return uuid, quiz
    raise KahootError(f"no public quiz matched title {title!r} "
                      f"({last_err or 'fingerprint mismatch'}); "
                      "pass --quiz-id from the host URL")


class Bot:
    def __init__(self, pin, name, quiz_id=None, mode="correct",
                 delay=0.25, auto_name=False):
        self.pin, self.name = str(pin), name
        self.quiz_id, self.mode, self.delay = quiz_id, mode, delay
        self.auto_name = auto_name
        self.ws = None
        self.client_id = None
        self.msgid = 0
        self.info = {}
        self.key = None          # answer key dict
        self.answered = set()
        self.q_start = 0.0
        self.done = threading.Event()
        self.joined = threading.Event()

    # -- cometd plumbing -------------------------------------------------
    def send(self, packet):
        packet[0]["id"] = self.msgid
        self.msgid += 1
        self.ws.send(json.dumps(packet))

    def _meta(self, channel, extra=None):
        pkt = {"channel": channel, "ext": {"timesync": {
            "tc": str(round(time.time() * 1000)), "l": 0, "o": 0}}}
        pkt.update(extra or {})
        return [pkt]

    def on_open(self, ws):
        self.ws = ws
        self.send(self._meta("/meta/handshake", {
            "version": "1.0", "minimumVersion": "1.0",
            "supportedConnectionTypes": ["websocket", "long-polling", "callback-polling"],
            "advice": {"timeout": 60000, "interval": 0},
            "ext": {"ack": True, "timesync": {"tc": str(round(time.time() * 1000)), "l": 0, "o": 0}}}))

    def on_message(self, ws, raw):
        try:
            self._handle(json.loads(raw)[0])
        except KahootError as e:
            print(f"[!] {e}", flush=True)
            self.done.set()
        except Exception as e:  # keep heartbeats/answers flowing on odd packets
            print(f"[?] handler error: {type(e).__name__}: {e}", flush=True)

    def _handle(self, msg):
        ack = msg.get("ext", {}).get("ack")
        if ack is True:  # handshake 1 done -> meta/connect
            self.client_id = msg["clientId"]
            self.send(self._meta("/meta/connect", {
                "connectionType": "websocket", "advice": {"timeout": 0},
                "clientId": self.client_id,
                "ext": {"ack": 0, "timesync": {"tc": str(round(time.time() * 1000)), "l": 0, "o": 0}}}))
            threading.Timer(1.0, self._login).start()
            return
        if ack is not None:  # heartbeat -> pong
            self.send([{"channel": "/meta/connect", "clientId": self.client_id,
                        "connectionType": "websocket",
                        "ext": {"ack": ack, "timesync": {
                            "tc": str(round(time.time() * 1000)), "l": 0, "o": 0}}}])
        data = msg.get("data") or {}
        if data.get("error"):
            raise KahootError(f"{data.get('error')}: {data.get('description')}")
        if data.get("type") == "loginResponse":
            if data.get("description") == "Duplicate name":
                if not self.auto_name:
                    raise KahootError(f"name {self.name!r} taken; pick another")
                self.name += str(random.randint(10, 99))
                print(f"[i] name taken, retrying as {self.name}", flush=True)
                self._login()
                return
            self._send_controller(16, {"usingNamerator": self.info.get("namerator", False)})
            self.joined.set()
            print(f"[+] joined as {self.name}", flush=True)
            return
        mid = data.get("id")
        content = {}
        if isinstance(data.get("content"), str):
            try:
                content = json.loads(data["content"])
            except json.JSONDecodeError:
                pass
        if mid == 9:      # START_QUIZ
            self._resolve_key(content)
        elif mid == 2:    # START_QUESTION
            self._on_question(content)
        elif mid == 8:    # question ended
            print(f"    -> correct={content.get('isCorrect')} "
                  f"score={content.get('totalScore')} rank={content.get('rank')}", flush=True)
        elif mid == 3:    # GAME_OVER
            print(f"[+] game over. correct={content.get('correctCount')} "
                  f"score={content.get('totalScore')}", flush=True)
            self.done.set()
        elif mid == 10 and content.get("kickCode") == 1:
            print("[!] kicked by host", flush=True)
            self.done.set()
        elif mid == 53:   # 2FA auth reset: sequence only host screen shows
            print("[!] host enabled 2FA sequence; bot cannot pass, staying in lobby", flush=True)

    def _login(self):
        dev = {"device": {"userAgent": UA, "screen": {"width": 1920, "height": 1080}}}
        self.send([{"channel": "/service/controller",
                    "data": {"type": "login", "gameid": self.pin, "host": HOST,
                             "name": self.name, "content": json.dumps(dev)},
                    "clientId": self.client_id, "ext": {}}])

    def _send_controller(self, mid, content):
        self.send([{"channel": "/service/controller",
                    "data": {"id": mid, "type": "message", "gameid": self.pin,
                             "host": HOST, "content": json.dumps(content)},
                    "clientId": str(self.client_id), "ext": {}}])

    # -- game logic --------------------------------------------------------
    def _resolve_key(self, start_quiz):
        if self.key is not None:
            return
        uuid = (self.quiz_id or start_quiz.get("quizId") or start_quiz.get("quizID")
                or start_quiz.get("uuid") or self.info.get("quizId")
                or self.info.get("quizID") or self.info.get("uuid"))
        try:
            if uuid:
                quiz = fetch_quiz(uuid)
            else:
                title = start_quiz.get("quizName") or start_quiz.get("quizTitle") or ""
                uuid, quiz = search_quiz_by_title(
                    title, start_quiz.get("quizQuestionAnswers"))
        except KahootError as e:
            print(f"[!] answer key unavailable: {e}", flush=True)
            print("[!] falling back to random answers", flush=True)
            self.mode = "random"
            return
        self.key = build_answer_key(quiz)
        print(f"[+] answer key loaded: {quiz.get('title')!r} "
              f"({len(self.key)} blocks, uuid {uuid})", flush=True)

    def _pick(self, content):
        idx = content.get("gameBlockIndex", 0)
        n = content.get("numberOfChoices") or 4
        entry = self.key.get(idx) if self.key else None
        qtype = (entry or {}).get("type") or content.get("type") or "quiz"
        if entry and self.mode == "correct" and entry["choice"] is not None:
            return qtype, entry["choice"]
        if qtype == "slider":
            raw = entry["raw"] if entry else {}
            lo, hi = raw.get("minRange", content.get("minRange", 0)), \
                     raw.get("maxRange", content.get("maxRange", 100))
            return qtype, int((lo + hi) / 2)
        if qtype in ("open_ended", "brainstorming", "word_cloud", "feedback"):
            return qtype, "idk"
        return qtype, random.randrange(n)

    def _on_question(self, content):
        idx = content.get("gameBlockIndex", 0)
        if idx in self.answered:
            return
        self.answered.add(idx)
        self.q_start = time.time()
        qtype, choice = self._pick(content)

        def fire():
            lag = int((time.time() - self.q_start) * 1000)
            payload = {"type": qtype, "questionIndex": idx, "meta": {"lag": lag}}
            if isinstance(choice, str) and qtype in ("open_ended", "brainstorming", "word_cloud", "feedback"):
                payload["text"] = choice
            else:
                payload["choice"] = choice
            label = COLORS[choice] if isinstance(choice, int) and choice < 4 else choice
            print(f"[Q{idx + 1}] {content.get('type')} -> {label}", flush=True)
            self._send_controller(45, payload)

        threading.Timer(self.delay, fire).start()

    def run(self):
        try:
            import websocket
        except ImportError:
            sys.exit("missing dep: pip install websocket-client")
        token, self.info = get_session(self.pin)
        if self.quiz_id:
            self.key = build_answer_key(fetch_quiz(self.quiz_id))
            print(f"[+] answer key loaded from --quiz-id ({len(self.key)} blocks)", flush=True)
        url = f"wss://{HOST}/cometd/{self.pin}/{urllib.parse.quote(token, safe='')}/"
        ws = websocket.WebSocketApp(url, on_open=self.on_open, on_message=self.on_message,
                                    on_error=lambda w, e: print(f"[!] ws error: {e}", flush=True),
                                    on_close=lambda w, c, m: (print(f"[!] ws closed {c} {m}", flush=True), self.done.set()))
        t = threading.Thread(target=ws.run_forever, daemon=True)
        t.start()
        self.done.wait()
        try:
            ws.close()
        except Exception:
            pass


def parse_quiz_id(value):
    if not value:
        return None
    m = re.search(r"quizId=([0-9a-f-]{36})", value) or re.search(r"([0-9a-f]{8}-[0-9a-f-]{27,})", value)
    return m.group(1) if m else value


def main():
    ap = argparse.ArgumentParser(description="Auto Kahoot responder")
    ap.add_argument("pin", nargs="?", help="game PIN (omit with --quiz-id/--dry-run)")
    ap.add_argument("name", nargs="?", help="player name (default auto-####)")
    ap.add_argument("--quiz-id", help="quiz UUID or host lobby URL")
    ap.add_argument("--mode", choices=["correct", "random"], default="correct")
    ap.add_argument("--delay", type=float, default=0.25, help="seconds before answering")
    ap.add_argument("--dry-run", metavar="UUID_OR_URL",
                    help="print answer key for a quiz and exit (no join)")
    a = ap.parse_args()

    if a.dry_run:
        quiz = fetch_quiz(parse_quiz_id(a.dry_run))
        for i, (idx, e) in enumerate(sorted(build_answer_key(quiz).items())):
            raw = e["raw"]
            got = e["choice"]
            label = COLORS[got] if isinstance(got, int) and got < 4 else got
            print(f"Q{idx + 1} [{e['type']}] {label}  {raw.get('question', '')}")
        return

    if not a.pin:
        ap.error("pin required (or use --dry-run)")
    quiz_id = parse_quiz_id(a.quiz_id)
    name = a.name or f"auto-{random.randint(1000, 9999)}"
    try:
        Bot(a.pin, name, quiz_id=quiz_id, mode=a.mode, delay=a.delay,
            auto_name=a.name is None).run()
    except KahootError as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()

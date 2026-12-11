"""Offline checks: challenge solver, token merger, answer key, packet pickers."""
import kahoot_auto as k

# 1) challenge solver: build a challenge the way Kahoot does, invert it.
secret, offset, mod, add = "hello", 7, 77, 48
built = "', 'x' % 1) + 2) junk"  # filler after the real payload
payload = "".join(chr((ord(c) * i + offset) % mod + add) for i, c in enumerate(secret))
for i, c in enumerate(payload):
    assert (ord(c) - add - offset) % mod == (ord(secret[i]) * i) % mod
# full solver round-trip on a synthetic challenge string
real = "".join(chr((ord(c) * i + offset) % mod + add) for i, c in enumerate(secret))
challenge = "'" + secret + "'\toffset = 3 + 4; x = (y % 77) + 48)"
assert k.solve_challenge(challenge) == real, k.solve_challenge(challenge)

# 2) token merger: header token XORs back to challenge token
import base64
hdr = base64.b64encode(bytes(ord(c) ^ ord(real[i % len(real)]) for i, c in enumerate("TOKEN!"))).decode()
assert k.merge_token(hdr, real) == "TOKEN!"

# 3) answer key from real public quiz shape
quiz = {"title": "t", "questions": [
    {"type": "quiz", "question": "q1", "choices": [
        {"answer": "a", "correct": False}, {"answer": "b", "correct": True}]},
    {"type": "quiz", "question": "q2", "choices": [
        {"answer": "a", "correct": True}, {"answer": "b", "correct": True},
        {"answer": "c", "correct": False}]},
    {"type": "slider", "question": "q3", "choices": [], "minRange": 0, "maxRange": 10},
]}
key = k.build_answer_key(quiz)
assert key[0]["choice"] == 1 and key[1]["choice"] == [0, 1] and key[2]["choice"] is None
assert k.fingerprint_ok(quiz, [2, 3, 0]) is True
assert k.fingerprint_ok(quiz, [2, 3, 99]) is True  # slider has no choices -> skipped
assert k.fingerprint_ok(quiz, [2, 2, 0]) is False
assert k.fingerprint_ok(quiz, [2]) is False

# 4) picker: correct mode, slider midpoint, random bounds
bot = k.Bot("0", "t", mode="correct")
bot.key = key
assert bot._pick({"gameBlockIndex": 0, "type": "quiz"}) == ("quiz", 1)
assert bot._pick({"gameBlockIndex": 2, "type": "slider"}) == ("slider", 5)
bot.mode = "random"
t, c = bot._pick({"gameBlockIndex": 0, "numberOfChoices": 2})
assert t == "quiz" and c in (0, 1)

# 5) quiz-id parsing from lobby URL
assert k.parse_quiz_id("https://play.kahoot.it/v2/lobby?quizId=669a564f-617e-4105-ae2c-4457f76eca0e") \
    == "669a564f-617e-4105-ae2c-4457f76eca0e"

print("selfcheck OK")

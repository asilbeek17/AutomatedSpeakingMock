"""Practice between tests: one question at a time, and the student's own mistakes said again correctly.

Recordings made here are measured and thrown away. Only the day, the kind of practice and the corrected phrases are kept."""

import difflib
import random
import re
import time
from datetime import datetime, timedelta, timezone

from . import clips, exam, listening, questions, speech, storage

DAY = 86400
# Days until a phrase comes back after it was said correctly once, twice and so on. After the last one it is learned.
INTERVALS = [1, 3, 7, 21]
LEARNED = len(INTERVALS)
SKIPPED = LEARNED + 1
ENOUGH = 0.8  # the share of the phrase that must be heard, because speech recognition misses a word now and then
SECONDS = {"part1": exam.PART1_ANSWER_SECONDS, "part2": 120, "part3": exam.PART3_ANSWER_SECONDS}
CONTRACTIONS = {"can't": "can not", "cannot": "can not", "won't": "will not", "i'm": "i am", "let's": "let us"}
ENDINGS = {"n't": " not", "'re": " are", "'ve": " have", "'ll": " will"}


# Sentences to repeat after the examiner. Each holds a phrase that is useful in any answer.
ECHOES = {clips.key(text): text for text in (
    "To be honest, I have never really thought about it before.",
    "It depends on the weather, but I usually go for a walk.",
    "What I like most about it is the quiet.",
    "I used to live in a village, but now I live in the city.",
    "If I had more time, I would learn to play the guitar.",
    "There are two main reasons why I chose this subject.",
    "As far as I remember, it was my grandfather who taught me.",
    "I have been learning English for about five years.",
    "It's not only cheaper, but also much better for your health.",
    "Some people might disagree, but I think it's worth the money.",
    "Looking back, I wish I had started a little earlier.",
    "The more I practise, the more confident I feel.",
    "I can't say for sure, but it will probably become more popular.",
    "On the one hand it saves time, on the other hand it costs more.",
)}
GAMES = {"rapid": 6 * 60, "talk": 180}  # the highest score that is possible in each
RAPID_QUESTIONS = 6


def _questions() -> dict[str, dict]:
    """Every practice question by its id. `line` is how the examiner's recording says it."""
    found = {}
    for topic in questions.PART1_OPENERS + questions.PART1_TOPICS:
        for j in range(1, len(topic["questions"])):  # the first is recorded with an introduction to the topic
            last = j == len(topic["questions"]) - 1
            text = topic["questions"][j]
            found[clips.key(text)] = {"kind": "part1", "topic": topic["topic"], "text": text,
                                      "line": text if last else (exam.ACKNOWLEDGE[j] if j < len(exam.ACKNOWLEDGE) else "") + text}
    for card in questions.PART2_CARDS:
        found[clips.key(card["topic"])] = {"kind": "part2", "topic": card["theme"], "text": card["topic"], "line": card["topic"],
                                           "card": {k: card[k] for k in ("topic", "points", "final")}}
        for text in card["part3"][1:]:
            found[clips.key(text)] = {"kind": "part3", "topic": card["theme"], "text": text, "line": text}
    return found


QUESTIONS = _questions()


def _recording(question: dict) -> dict:
    """The question alone if it has been cut out, or else the line from the test, which may begin with "I see."."""
    return {"clip": clips.url(question["text"]) or clips.url(question["line"]), "starts": clips.word_starts(question["text"])}


def pick(kind: str, previous: str = "") -> dict:
    """A random question of this kind, but not the one just asked."""
    qid = random.choice([i for i, q in QUESTIONS.items() if q["kind"] == kind and i != previous])
    question = {k: v for k, v in QUESTIONS[qid].items() if k != "line"}
    return {"id": qid, **question, **_recording(QUESTIONS[qid]), "max_seconds": SECONDS[kind],
            "prep_seconds": 60 if kind == "part2" else 0}


def sample(count: int) -> list[dict]:
    """Different easy questions, with their recordings."""
    chosen = random.sample([i for i, q in QUESTIONS.items() if q["kind"] == "part1"], count)
    return [{"id": i, "text": QUESTIONS[i]["text"], **_recording(QUESTIONS[i])} for i in chosen]


def echo(previous: str = "") -> dict:
    eid = random.choice([i for i in ECHOES if i != previous])
    return {"id": eid, "text": ECHOES[eid]}


def heard(samples, transcript: str) -> str:
    """The words of a recording, from this computer if it can, or else what the browser understood."""
    return listening.transcribe(samples) if listening.available() else transcript.strip()


def measure(samples, text: str) -> dict:
    return speech.fluency_summary([{"text": text, "metrics": speech.pause_metrics(samples)}])


# Phrases

def _words(text: str) -> list[str]:
    words = []
    for word in re.findall(r"[\w']+", text.lower().replace("’", "'")):
        word = CONTRACTIONS.get(word, word)
        for short, full in ENDINGS.items():
            word = word.replace(short, full)
        words += word.strip("'").split()
    return words


def compare(quote: str, better: str, said: str) -> dict:
    """Which words of the correction were said. The corrected words themselves must be among them."""
    wrong, target, spoken = _words(quote), _words(better), _words(said)

    def matched(a: list[str], b: list[str]) -> set[int]:
        blocks = difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
        return {i for block in blocks for i in range(block.a, block.a + block.size)}

    found = matched(target, spoken)
    corrected = set(range(len(target))) - matched(target, wrong)
    ok = bool(target) and len(found) / len(target) >= ENOUGH and corrected <= found
    # A correction that only takes words away has no new word to listen for, so the old version must not be heard.
    if ok and not corrected and len(wrong) > len(target):
        ok = difflib.SequenceMatcher(None, target, spoken, autojunk=False).ratio() \
            > difflib.SequenceMatcher(None, wrong, spoken, autojunk=False).ratio()
    shown, at = [], 0
    for word in better.split():  # as it is written, with its capital letters and punctuation
        size = len(_words(word))
        shown.append({"word": word, "heard": all(i in found for i in range(at, at + size))})
        at += size
    return {"ok": ok, "words": shown}


def similar(text: str, said: str) -> float:
    """How well two texts agree, from 0 to 1."""
    return difflib.SequenceMatcher(None, _words(text), _words(said), autojunk=False).ratio()


def review(phrase: dict, ok: bool, now: float) -> dict:
    """When the phrase comes back, and how well it is known."""
    level = phrase["level"] + 1 if ok else 0
    due = now if not ok else now + INTERVALS[min(level, LEARNED) - 1] * DAY
    storage.review_phrase(phrase["id"], level, due)
    return {"level": level, "learned": level >= LEARNED, "days": 0 if not ok or level >= LEARNED else INTERVALS[level - 1]}


def phrases(user_id: int, now: float) -> dict:
    storage.collect_phrases(user_id, now)
    everything = storage.list_phrases(user_id)
    open_ = [p for p in everything if p["level"] < LEARNED]
    return {"due": [{k: p[k] for k in ("id", "quote", "better", "why", "level")} for p in open_ if p["due"] <= now],
            "later": sum(p["due"] > now for p in open_), "learned": sum(p["level"] == LEARNED for p in everything)}


# Streak

def activity(times: list[float], now: float, offset_minutes: int) -> dict:
    """Practice days in a row, and the last seven days, in the student's own time zone. A streak is not lost until the
    day is over, so today may still be empty."""
    zone = timezone(timedelta(minutes=offset_minutes))
    days = {datetime.fromtimestamp(t, zone).date() for t in times}
    today = datetime.fromtimestamp(now, zone).date()
    day = today if today in days else today - timedelta(days=1)
    streak = 0
    while day in days:
        streak += 1
        day -= timedelta(days=1)
    week = [today - timedelta(days=n) for n in range(6, -1, -1)]
    return {"streak": streak, "today": today in days, "week": [{"date": d.isoformat(), "done": d in days} for d in week]}


def log(user_id: int, kind: str, score: int | None = None) -> None:
    storage.add_practice(user_id, kind, time.time(), score)

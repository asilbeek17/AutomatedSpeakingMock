"""The examiner's own voice, copied from a recording, for phrases that students practise. It is optional and runs on this
computer: see "Natural voice" in README.md. It sounds much better than app/voice.py, but needs a lot of memory, so it takes
turns with the local language model: it stops when a test or grading needs that model."""

import array
import io
import json
import logging
import queue
import re
import subprocess
import tempfile
import threading
import wave
from collections import OrderedDict
from pathlib import Path

from . import config, intonation, listening, llm, practice

log = logging.getLogger(__name__)

IDLE_SECONDS = 180  # then the memory is given back
ANSWER_SECONDS = 60
PART_LENGTH = 180  # characters. Longer texts are spoken in parts, so that the first can play while the next is made.
KEEP = 200
TRIES = 4  # takes of a phrase, until one begins and ends naturally
LONG = 120  # characters. Longer texts take too long to make many times.
ABRUPT_FAULT = 10  # worse than any ending
ABRUPT = 0.08  # of the loudest moment
CLEAR = 0.9  # the share of the words that speech recognition must hear, because students repeat what they hear

_lock = threading.Lock()  # one phrase at a time
_made: OrderedDict[str, bytes] = OrderedDict()  # only in memory, because phrases are students' own words
_process: subprocess.Popen | None = None
_answers: queue.Queue = queue.Queue()
_timer: threading.Timer | None = None


def available() -> bool:
    return all(path.exists() for path in (config.NATURAL_DIR / "venv/bin/python", config.NATURAL_DIR / "model/model.safetensors",
                                          config.NATURAL_SAMPLE, config.NATURAL_SAMPLE_TEXT))


def parts(text: str) -> list[str]:
    found: list[str] = []
    for sentence in re.split(r"(?<=[.?!])\s+", text.strip()):
        if found and len(found[-1]) + len(sentence) < PART_LENGTH:
            found[-1] += " " + sentence
        elif sentence:
            found.append(sentence)
    return found


def feedback_parts(report: dict) -> dict[str, list[str]]:
    """What the examiner says about a test, in parts. Empty in other languages, which this voice was not checked in."""
    return {key: parts(text) for key, text in report["spoken_feedback"].items()} if report["language"] == "en" else {}


def rest() -> None:
    """Stop the voice and free its memory. A phrase that is being made fails, and is then spoken by the other voice."""
    global _process
    process, _process = _process, None
    if process:
        process.kill()
        process.wait()


def _start() -> subprocess.Popen:
    global _process, _answers
    if _process and _process.poll() is None:
        return _process
    process = subprocess.Popen(
        [config.NATURAL_DIR / "venv/bin/python", Path(__file__).with_name("natural_worker.py"), config.NATURAL_DIR / "model",
         config.NATURAL_SAMPLE, config.NATURAL_SAMPLE_TEXT.read_text(encoding="utf-8").strip()],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    answers: queue.Queue = queue.Queue()

    def read() -> None:
        for line in process.stdout:
            answers.put(json.loads(line))
        answers.put({"error": "the voice stopped"})

    threading.Thread(target=read, daemon=True).start()
    _process, _answers = process, answers
    _answer(answers)
    return process


def _answer(answers: queue.Queue) -> None:
    try:
        reply = answers.get(timeout=ANSWER_SECONDS)
    except queue.Empty:
        rest()
        raise RuntimeError("the voice took too long") from None
    if "error" in reply:
        raise RuntimeError(reply["error"])


def _make(text: str) -> bytes:
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "phrase.wav"
        process = _start()
        answers = _answers
        process.stdin.write(json.dumps({"text": text, "out": str(out)}) + "\n")
        process.stdin.flush()
        _answer(answers)
        return out.read_bytes()


def _slower(sound: bytes) -> array.array:
    """The sound at the rate that speech recognition and the tone check need."""
    import numpy as np
    with wave.open(io.BytesIO(sound)) as w:
        samples = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(float)
        step = w.getframerate() / listening.RATE
    return array.array("h", np.interp(np.arange(0, len(samples), step), np.arange(len(samples)), samples).astype("int16").tobytes())


def _said(text: str, sound: bytes) -> bool:
    """Whether the words are right. The model now and then leaves one out or adds one."""
    if not listening.available():
        return True
    heard = listening.transcribe(_slower(sound))
    return practice.similar(text, heard) >= CLEAR


def _begins_whole(sound: bytes) -> bool:
    """Whether it begins with a moment of quiet. Otherwise the model started in the middle of the first word."""
    with wave.open(io.BytesIO(sound)) as w:
        samples = array.array("h", w.readframes(w.getnframes()))
        start = samples[:w.getframerate() // 50]
    return bool(start) and max(map(abs, start)) < ABRUPT * max(map(abs, samples))


def speak(text: str) -> bytes | None:
    """The text as a WAV file, or None if the voice cannot do it now."""
    global _timer
    if text in _made:
        return _made[text]
    if not available():
        return None
    with _lock:
        if text in _made:  # made while this request was waiting
            return _made[text]
        if not llm.make_room():
            return None
        if _timer:
            _timer.cancel()
        try:
            best, fault = None, float("inf")
            for _ in range(TRIES if len(text) < LONG else 2):
                sound = _make(text)
                found = intonation.judge(text, _slower(sound)) + (0 if _begins_whole(sound) else ABRUPT_FAULT)
                if found < fault and _said(text, sound):
                    best, fault = sound, found
                    if fault <= intonation.GOOD:
                        break
            if best:
                _made[text] = best
                while len(_made) > KEEP:
                    _made.popitem(last=False)
                return best
            log.warning("The natural voice did not say a phrase correctly")
        except (RuntimeError, OSError, ValueError) as e:
            log.warning("The natural voice failed: %s", e)
        finally:
            _timer = threading.Timer(IDLE_SECONDS, rest)
            _timer.daemon = True
            _timer.start()
    return None


def prepare(texts: list[str]) -> None:
    """Make these in advance, so that they play at once."""
    for text in texts:
        if speak(text) is None:
            return

"""Free speech analysis on this computer: Whisper writes down the words, and a sound recogniser scores how clearly each
expected sound was said. It is optional: see "Free speech analysis" in README.md.

The scores were compared with the public speechocean762 recordings, which experts have scored. The average for a speaker
agrees well with the experts (correlation about 0.87 from age 14), but a low score for one word is wrong more often than
right. So only sounds that are weak many times are reported, never single words.
"""

import array
import importlib.util
import json
import threading
from functools import lru_cache

from . import config

RATE = 16000
FLOOR = -8.0  # the lowest score of one sound, in log probability
WEAK_SOUND = 1.5  # this far below the usual score of clear speakers
CHUNK_SECONDS = 15
MAX_DROPOUTS = 0.16  # the worst of 125 speakers in speechocean762 had 0.15, and the school's mocks 0.03 to 0.08
SCALE = (93.8, 9.2)  # turns a speaker's average into the experts' scale, as 0-100
FILLERS = {"um", "uh", "er", "erm", "hmm", "mm", "mhm"}
# Usual average of clear speakers, for the sounds that are common enough to judge.
USUAL = {"t": -0.7, "n": -0.3, "ɪ": -0.6, "s": -0.3, "d": -0.5, "ð": -0.7, "w": -0.3, "z": -0.5, "l": -0.9, "k": -0.2,
         "m": -0.2, "iː": -1.1, "æ": -0.4, "ɛ": -1.2, "aɪ": -0.5, "b": -0.2, "h": -0.3, "ɹ": -0.2, "p": -0.3, "v": -0.7,
         "f": -0.3, "oʊ": -1.0, "ŋ": -0.6, "ɚ": -0.7, "ɡ": -0.4, "ɑː": -1.0, "j": -0.6, "ɜː": -1.2, "aʊ": -0.6, "θ": -1.3,
         "ʃ": -0.2, "tʃ": -0.5, "dʒ": -0.1}
# How little words sound inside a sentence.
REDUCED = {"a": ["ɐ"], "to": ["t", "ə"], "the": ["ð", "ə"], "and": ["ə", "n"], "of": ["ə", "v"], "for": ["f", "ɚ"],
           "at": ["ɐ", "t"], "can": ["k", "ə", "n"], "you": ["j", "ə"], "was": ["w", "ə", "z"]}
SPELLING = {"θ": "th (as in think)", "ð": "th (as in this)", "ŋ": "ng (as in sing)", "ɹ": "r", "ʃ": "sh", "tʃ": "ch",
            "dʒ": "j (as in job)", "j": "y (as in yes)", "ɡ": "g", "ɪ": "i (as in sit)", "iː": "ee (as in see)",
            "æ": "a (as in cat)", "ɛ": "e (as in bed)", "aɪ": "i (as in time)", "oʊ": "o (as in go)", "ɚ": "er (as in teacher)",
            "ɑː": "o (as in hot)", "ɜː": "ir (as in bird)", "aʊ": "ow (as in now)"}
# Lowest accuracy for each band. This is our estimate, not an official conversion: four of the school's mocks, with bands
# from 6 to 8, scored 80 to 85, and a clear synthetic British voice scored 90. Correct it when examiners' pronunciation
# bands are available.
BANDS = [(90, 8), (84, 7), (76, 6), (66, 5), (55, 4), (40, 3), (0, 2)]
_lock = threading.Lock()  # both models use several processor cores


def available() -> bool:
    return (all(importlib.util.find_spec(m) for m in ("faster_whisper", "phonemizer", "espeakng_loader", "onnxruntime"))
            and (config.SPEECH_DIR / "whisper" / "model.bin").is_file()
            and (config.SPEECH_DIR / "phonemes" / "model_int8.onnx").is_file())


@lru_cache
def _whisper():
    from faster_whisper import WhisperModel
    return WhisperModel(str(config.SPEECH_DIR / "whisper"), device="cpu", compute_type="int8", cpu_threads=4)


@lru_cache
def _recogniser():
    import onnxruntime
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 4
    return onnxruntime.InferenceSession(str(config.SPEECH_DIR / "phonemes" / "model_int8.onnx"), options)


@lru_cache
def _vocabulary() -> dict[str, int]:
    return json.loads((config.SPEECH_DIR / "phonemes" / "vocab.json").read_text(encoding="utf-8"))


@lru_cache
def _dictionaries() -> list:
    import espeakng_loader
    from phonemizer.backend import EspeakBackend
    from phonemizer.backend.espeak.wrapper import EspeakWrapper
    EspeakWrapper.set_library(espeakng_loader.get_library_path())
    EspeakWrapper.set_data_path(espeakng_loader.get_data_path())
    return [EspeakBackend(accent, with_stress=False, language_switch="remove-flags") for accent in ("en-us", "en-gb")]


def expected_sounds(words: list[str]) -> list[list[list[str]]]:
    """For each way of speaking (American, British, reduced), the sounds of every word."""
    from phonemizer.separator import Separator
    separator = Separator(phone=" ", word="|", syllable="")
    known = _vocabulary()
    ways = [[[s for s in word.replace("|", " ").split() if s in known] for word in d.phonemize(words, separator=separator, strip=True)]
            for d in _dictionaries()]
    return [*ways, [REDUCED.get(word, sounds) for word, sounds in zip(words, ways[0])]]


def _log_probabilities(audio):
    import numpy as np
    audio = (audio - audio.mean()) / np.sqrt(audio.var() + 1e-7)
    session = _recogniser()
    x = session.run(None, {session.get_inputs()[0].name: audio[None].astype(np.float32)})[0][0]
    x = x - x.max(axis=1, keepdims=True)
    return x - np.log(np.exp(x).sum(axis=1, keepdims=True))


def align(log_probabilities, ids: list[int]) -> list[float] | None:
    """The average log probability of each sound over the frames where it best fits. None if the audio is too short."""
    import numpy as np
    path = _best_path(log_probabilities, ids)
    if path is None:
        return None
    return [float(np.clip(log_probabilities[path == 2 * i + 1, sound].mean(), FLOOR, 0)) for i, sound in enumerate(ids)]


def _best_path(log_probabilities, ids: list[int]):
    """Which sound each frame belongs to when all of them are said in order (CTC forced alignment): 1 for the first sound,
    3 for the second and so on, and even numbers in between. None if the audio is too short for the sounds."""
    import numpy as np
    frames = len(log_probabilities)
    if not ids or 2 * len(ids) + 1 > frames:
        return None
    states = np.zeros(2 * len(ids) + 1, dtype=int)  # a blank (0) before, between and after the sounds
    states[1::2] = ids
    emit = log_probabilities[:, states]
    count = len(states)
    may_skip = np.zeros(count, dtype=bool)  # the blank between two different sounds is optional
    may_skip[3::2] = states[3::2] != states[1:-2:2]
    score = np.full(count, -1e9)
    score[:2] = emit[0, :2]
    came_from = np.zeros((frames, count), dtype=int)
    for t in range(1, frames):
        options = np.stack([score, np.r_[-1e9, score[:-1]], np.where(may_skip, np.r_[-1e9, -1e9, score[:-2]], -1e9)])
        came_from[t] = options.argmax(axis=0)
        score = options.max(axis=0) + emit[t]
    state = count - 1 if score[-1] > score[-2] else count - 2
    path = [state]
    for t in range(frames - 1, 0, -1):
        state -= came_from[t, state]
        path.append(state)
    return np.array(path[::-1])


def word_times(audio, text: str) -> list[tuple[float, float]]:
    """When each word of a known text starts and ends, in seconds, in a recording of it (floats at 16 kHz)."""
    import numpy as np
    known, words = _vocabulary(), [_clean(w) for w in text.split()]
    with _lock:
        heard = _log_probabilities(audio)
        best, fit = None, -np.inf
        for way in expected_sounds(words):
            ids = [known[s] for sounds in way for s in sounds]
            path, scores = _best_path(heard, ids), align(heard, ids)
            if path is not None and sum(scores) / len(scores) > fit:
                best, fit = (way, path), sum(scores) / len(scores)
    if best is None:
        raise ValueError(f"The recording is too short for: {text}")
    (way, path), frame, times, at = best, len(audio) / RATE / len(heard), [], 0
    for sounds in way:
        where = np.flatnonzero((path >= 2 * at + 1) & (path <= 2 * (at + len(sounds)) - 1)) if sounds else []
        times.append((float(where[0] * frame), float((where[-1] + 1) * frame)) if len(where) else (times[-1] if times else (0.0, 0.0)))
        at += len(sounds)
    return times


def score_words(audio, words: list[str]) -> list[dict]:
    """Score words that are known to be in this piece of audio (floats at 16 kHz)."""
    known = _vocabulary()
    heard = _log_probabilities(audio)
    best: list[dict | None] = [None] * len(words)
    for way in expected_sounds(words):
        scores = align(heard, [known[s] for sounds in way for s in sounds])
        if scores is None:
            continue
        at = 0
        for i, sounds in enumerate(way):
            mine = scores[at:at + len(sounds)]
            at += len(sounds)
            if mine and (best[i] is None or sum(mine) / len(mine) > best[i]["score"]):
                best[i] = {"word": words[i], "score": sum(mine) / len(mine), "sounds": list(zip(sounds, mine))}
    return [b for b in best if b]


def dropouts(recordings: list[array.array]) -> float:
    """The share of the speech that is lost in gaps too short to be pauses, as when a microphone or its noise filter cuts
    in and out. Single sounds cannot be judged then, although Whisper still understands the words."""
    import numpy as np
    x = np.concatenate([np.asarray(r, dtype=np.float32) for r in recordings])
    frames = x[:len(x) // 480 * 480].reshape(-1, 480)  # 30 ms
    level = 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1)
    loud = np.percentile(level, 95)
    lost = run = 0
    for quiet in [*(level < loud - 25), False]:
        if quiet:
            run += 1
        else:
            lost += run if run < 10 else 0
            run = 0
    return lost / len(level)


def _clean(word: str) -> str:
    return "".join(c for c in word.lower().replace("’", "'") if c.isalnum() or c == "'").strip("'")


def analyse(samples: array.array) -> dict:
    """The words of one answer, and a pronunciation score for each."""
    import numpy as np
    audio = np.asarray(samples, dtype=np.float32) / 32768
    with _lock:
        # The prompt asks Whisper to keep hesitations, which it normally leaves out. Do not add its silence filter
        # (vad_filter): it threw away most of a real answer that was spoken quietly.
        segments, _ = _whisper().transcribe(audio, language="en", beam_size=5, word_timestamps=True,
                                            condition_on_previous_text=False, initial_prompt="Um, uh, well, I, I think, er...")
        words = [w for segment in segments for w in segment.words]
        text = "".join(w.word for w in words).strip()
        chunks: list[list] = []
        for w in words:
            if not chunks or w.end - chunks[-1][0].start > CHUNK_SECONDS or w.start - chunks[-1][-1].end > 1:
                chunks.append([])
            chunks[-1].append(w)
        scored = []
        for chunk in chunks:
            piece = audio[max(0, int((chunk[0].start - 0.15) * RATE)):int((chunk[-1].end + 0.15) * RATE)]
            sure = {i for i, w in enumerate(chunk) if w.probability >= 0.4}  # a misheard word is not a mispronounced one
            names = [_clean(w.word) or "um" for w in chunk]
            if len(piece) < RATE // 2:
                continue
            for i, result in zip(range(len(chunk)), _by_position(piece, names)):
                if result and i in sure and names[i] not in FILLERS:
                    scored.append(result)
    return {"text": text, "words": scored}


def transcribe(samples: array.array) -> str:
    """Only the words of a short recording, which is quicker than analyse()."""
    import numpy as np
    with _lock:
        segments, _ = _whisper().transcribe(np.asarray(samples, dtype=np.float32) / 32768, language="en", beam_size=5,
                                            condition_on_previous_text=False, initial_prompt="Um, uh, well, I, I think, er...")
        return "".join(s.text for s in segments).strip()


def _by_position(piece, names: list[str]) -> list[dict | None]:
    results = iter(score_words(piece, names))
    current = next(results, None)
    out = []
    for name in names:  # words without any known sound are missing from the results
        if current and current["word"] == name:
            out.append(current)
            current = next(results, None)
        else:
            out.append(None)
    return out


def summary(analyses: list[dict]) -> dict | None:
    words = [w for a in analyses for w in a["words"]]
    if len(words) < 30:
        return None
    average = sum(w["score"] for w in words) / len(words)
    by_sound: dict[str, list[tuple[float, str]]] = {}
    for w in words:
        for sound, score in w["sounds"]:
            by_sound.setdefault(sound, []).append((score, w["word"]))
    weak_sounds = []
    for sound, found in by_sound.items():
        below = USUAL.get(sound, -99) - sum(s for s, _ in found) / len(found)
        if len(found) >= 6 and below >= WEAK_SOUND:
            examples = list(dict.fromkeys(word for _, word in sorted(found)))[:4]
            weak_sounds.append({"sound": SPELLING.get(sound, sound), "below_usual": round(below, 1), "times": len(found), "words": examples})
    accuracy = round(min(100, max(0, SCALE[0] + SCALE[1] * average)))
    return {
        "source": "local",
        "accuracy": accuracy,
        "band": next(band for lowest, band in BANDS if accuracy >= lowest),
        "words_assessed": len(words),
        "weak_sounds": sorted(weak_sounds, key=lambda s: -s["below_usual"])[:5],
    }

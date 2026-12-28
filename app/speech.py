"""Evidence taken from the recordings: pauses (computed here) and pronunciation (Azure Speech)."""

import array
import io
import json
import math
import re
import sys
import threading
import wave
from pathlib import Path

from . import config

SAMPLE_RATE = 16000
FRAME_SECONDS = 0.03
LONG_PAUSE_SECONDS = 1.0
FILLERS = re.compile(r"\b(?:um+|uh+|er+m?|hmm+|mm+)\b", re.IGNORECASE)


def read_wav(data: bytes) -> array.array:
    """Return the samples, or raise ValueError if this is not 16 kHz 16-bit mono PCM."""
    try:
        with wave.open(io.BytesIO(data)) as w:
            if (w.getframerate(), w.getsampwidth(), w.getnchannels()) != (SAMPLE_RATE, 2, 1):
                raise ValueError("Audio must be 16 kHz 16-bit mono WAV")
            raw = w.readframes(w.getnframes())
    except (wave.Error, EOFError) as e:
        raise ValueError("Audio is not a valid WAV file") from e
    samples = array.array("h", raw[: len(raw) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    return samples


def pause_metrics(samples: array.array) -> dict:
    """Find silences inside the answer. Silence before the first and after the last sound is ignored."""
    size = int(SAMPLE_RATE * FRAME_SECONDS)
    levels = []
    for i in range(0, len(samples) - size + 1, size):
        frame = samples[i: i + size]
        levels.append(math.sqrt(sum(s * s for s in frame) / size))
    empty = {"speaking_span": 0.0, "pauses": []}
    if not levels:
        return empty
    ordered = sorted(levels)
    loud = ordered[int(len(ordered) * 0.95)]
    if loud < 150:  # nothing louder than background noise
        return empty
    noise = ordered[int(len(ordered) * 0.1)]
    threshold = min(max(noise * 2.5, loud * 0.08), loud * 0.5)
    voiced = [i for i, level in enumerate(levels) if level > threshold]
    pauses = []
    for a, b in zip(voiced, voiced[1:]):
        gap = (b - a - 1) * FRAME_SECONDS
        if gap >= 0.3:
            pauses.append(round(gap, 2))
    return {"speaking_span": round((voiced[-1] - voiced[0] + 1) * FRAME_SECONDS, 2), "pauses": pauses}


def fluency_summary(answers: list[dict]) -> dict:
    """Combine per-answer metrics. Each answer needs `text` and `metrics`."""
    span = sum(a["metrics"]["speaking_span"] for a in answers)
    pauses = [p for a in answers for p in a["metrics"]["pauses"]]
    words = sum(len(a["text"].split()) for a in answers)
    minutes = span / 60
    return {
        "words": words,
        "speaking_minutes": round(minutes, 1),
        "words_per_minute": round(words / minutes) if minutes else 0,
        "long_pauses": sum(p >= LONG_PAUSE_SECONDS for p in pauses),
        "longest_pause_seconds": max(pauses, default=0),
        "silence_percent": round(100 * sum(pauses) / span) if span else 0,
        "fillers_transcribed": sum(len(FILLERS.findall(a["text"])) for a in answers),
    }


def _recognize(path: Path, assess: bool) -> list[dict]:
    """Run continuous recognition over a whole file and return the detailed JSON of each phrase."""
    import azure.cognitiveservices.speech as sdk

    speech_config = sdk.SpeechConfig(subscription=config.AZURE_KEY, region=config.AZURE_REGION)
    speech_config.speech_recognition_language = config.AZURE_LOCALE
    speech_config.output_format = sdk.OutputFormat.Detailed
    recognizer = sdk.SpeechRecognizer(
        speech_config=speech_config, audio_config=sdk.audio.AudioConfig(filename=str(path)))
    if assess:
        # No reference text: this is spontaneous speech, not reading aloud.
        assessment = sdk.PronunciationAssessmentConfig(
            grading_system=sdk.PronunciationAssessmentGradingSystem.HundredMark,
            granularity=sdk.PronunciationAssessmentGranularity.Phoneme)
        if config.AZURE_LOCALE == "en-US":
            assessment.enable_prosody_assessment()
        assessment.apply_to(recognizer)

    phrases, errors, done = [], [], threading.Event()

    def on_recognized(evt):
        if evt.result.reason == sdk.ResultReason.RecognizedSpeech:
            phrases.append(json.loads(evt.result.properties[sdk.PropertyId.SpeechServiceResponse_JsonResult]))

    def on_canceled(evt):
        details = evt.cancellation_details
        if details.reason == sdk.CancellationReason.Error:
            errors.append(details.error_details)
        done.set()

    recognizer.recognized.connect(on_recognized)
    recognizer.canceled.connect(on_canceled)
    recognizer.session_stopped.connect(lambda evt: done.set())
    recognizer.start_continuous_recognition()
    finished = done.wait(timeout=300)
    recognizer.stop_continuous_recognition()
    if errors:
        raise RuntimeError(f"Azure Speech: {errors[0]}")
    if not finished:
        raise RuntimeError("Azure Speech timed out")
    return phrases


def transcribe(path: Path) -> str:
    return " ".join(p["DisplayText"] for p in _recognize(path, assess=False) if p.get("DisplayText"))


def assess_pronunciation(path: Path) -> list[dict]:
    return _recognize(path, assess=True)


def pronunciation_summary(phrases: list[dict]) -> dict | None:
    """Average Azure's phrase scores, weighted by word count, and list the weakest words."""
    totals: dict[str, float] = {}
    weights: dict[str, int] = {}
    weak: dict[str, dict] = {}
    word_count = 0
    for phrase in phrases:
        best = (phrase.get("NBest") or [{}])[0]
        words = best.get("Words") or []
        scores = best.get("PronunciationAssessment")
        if not words or not scores:
            continue
        word_count += len(words)
        for name in ("AccuracyScore", "FluencyScore", "ProsodyScore"):
            if scores.get(name) is not None:
                totals[name] = totals.get(name, 0) + scores[name] * len(words)
                weights[name] = weights.get(name, 0) + len(words)
        for word in words:
            accuracy = word.get("PronunciationAssessment", {}).get("AccuracyScore")
            if accuracy is None or accuracy >= 60:
                continue
            text = word["Word"].lower()
            sounds = [p["Phoneme"] for p in word.get("Phonemes") or []
                      if p.get("Phoneme") and p.get("PronunciationAssessment", {}).get("AccuracyScore", 100) < 60]
            entry = weak.setdefault(text, {"word": text, "accuracy": accuracy, "times": 0, "weak_sounds": sounds})
            entry["times"] += 1
            if accuracy < entry["accuracy"]:
                entry.update(accuracy=accuracy, weak_sounds=sounds)
    if not word_count:
        return None

    def average(name: str) -> int | None:
        return round(totals[name] / weights[name]) if weights.get(name) else None

    return {
        "accuracy": average("AccuracyScore"),
        "fluency": average("FluencyScore"),
        "prosody": average("ProsodyScore"),
        "words_assessed": word_count,
        "weak_word_percent": round(100 * sum(w["times"] for w in weak.values()) / word_count),
        "weak_words": sorted(weak.values(), key=lambda w: (-w["times"], w["accuracy"]))[:25],
    }

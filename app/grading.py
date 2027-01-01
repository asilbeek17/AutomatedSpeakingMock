"""Turns a finished exam into a report."""

import asyncio
import logging
import math
import re

from . import config, listening, llm, natural, speech, storage

log = logging.getLogger(__name__)

MIN_WORDS = 60
CRITERIA = {
    "fluency_coherence": "Fluency and Coherence",
    "lexical_resource": "Lexical Resource",
    "grammatical_range_accuracy": "Grammatical Range and Accuracy",
    "pronunciation": "Pronunciation",
}
_azure_slots = asyncio.Semaphore(config.AZURE_PARALLEL)
_running: set[asyncio.Task] = set()
progress: dict[str, dict] = {}  # what is happening to each test that is being graded now, for the waiting page


def overall_band(bands: list[int]) -> float:
    """Equal-weight average, rounded down to a half band.

    IELTS publishes the equal weighting but not how the Speaking average is rounded. Rounding down is
    the cautious choice; revisit it when calibrating against real examiners.
    """
    return math.floor(sum(bands) / len(bands) * 2) / 2


def _normalise(text: str) -> str:
    return " ".join(re.findall(r"[\w']+", text.lower().replace("’", "'")))


def quoted(quote: str, text: str) -> bool:
    return bool(_normalise(quote)) and f" {_normalise(quote)} " in f" {_normalise(text)} "


def verified_mistakes(mistakes: list[llm.Mistake], answers: list[dict]) -> list[dict]:
    """Keep only mistakes whose quote really appears in an answer."""
    kept = []
    for mistake in mistakes:
        if any(quoted(mistake.quote, a["text"]) for a in answers):
            kept.append(mistake.model_dump())
        else:
            log.warning("Dropped a mistake whose quote is not in the transcript")
    return kept


async def _azure(func, path):
    async with _azure_slots:
        return await asyncio.to_thread(func, path)


async def _listen(sid: str, answers: list[dict]) -> tuple[dict | None, str | None]:
    """Use the free speech analysis on this computer."""
    analyses, recordings = [], []
    try:
        for i, a in enumerate(answers):
            progress[sid] = {"stage": "listening", "done": i, "of": len(answers)}
            if a["metrics"]["speaking_span"] > 0:
                samples = speech.read_wav(storage.audio_path(sid, a["seq"]).read_bytes())
                recordings.append(samples)
                analyses.append(await asyncio.to_thread(listening.analyse, samples))
                a["text"] = analyses[-1]["text"] or a["transcript"]
        broken_up = bool(recordings) and await asyncio.to_thread(listening.dropouts, recordings) > listening.MAX_DROPOUTS
    except Exception:
        log.exception("Local speech analysis failed for session %s", sid)
        return None, "Pronunciation was not graded because speech analysis failed."
    if broken_up:
        return None, ("Pronunciation was not graded because the recording cuts in and out. Next time, use a headset or sit "
                      "closer to the microphone, and turn off noise removal such as Voice Isolation.")
    summary = listening.summary(analyses)
    if not summary:
        return None, "Pronunciation was not graded because there was not enough clear speech."
    return summary, ("The pronunciation band is an estimate made by software. It listens to single sounds, but not to stress "
                     "or intonation.")


async def _add_speech_evidence(sid: str, answers: list[dict]) -> tuple[dict | None, str | None]:
    """Set `text` and `metrics` on each answer. Returns the pronunciation summary and a note if it is missing."""
    for a in answers:
        samples = speech.read_wav(storage.audio_path(sid, a["seq"]).read_bytes())
        a["metrics"] = await asyncio.to_thread(speech.pause_metrics, samples)
        a["text"] = a["transcript"]
    if not config.azure_configured() and listening.available():
        return await _listen(sid, answers)
    if not config.azure_configured():
        return None, "Pronunciation was not graded because speech analysis is not set up on this server."
    voiced = [a for a in answers if a["metrics"]["speaking_span"] > 0]
    paths = [storage.audio_path(sid, a["seq"]) for a in voiced]
    try:
        texts, phrases = await asyncio.gather(
            asyncio.gather(*(_azure(speech.transcribe, p) for p in paths)),
            asyncio.gather(*(_azure(speech.assess_pronunciation, p) for p in paths)),
        )
    except Exception:
        log.exception("Azure Speech failed for session %s", sid)
        return None, "Pronunciation was not graded because speech analysis failed."
    for a, text in zip(voiced, texts):
        a["text"] = text or a["transcript"]
    summary = speech.pronunciation_summary([p for group in phrases for p in group])
    return summary, None if summary else "Pronunciation was not graded because no clear speech was found."


async def build_report(sid: str, mode: str, language: str) -> dict:
    # The name and "are you ready?" are not graded.
    answers = [a for a in storage.get_answers(sid) if a["part"] > 0]
    pronunciation, note = await _add_speech_evidence(sid, answers)
    fluency = speech.fluency_summary(answers)
    if fluency["words"] < MIN_WORDS:
        raise llm.GradingError(
            f"There was not enough speech to grade: {fluency['words']} words were recognised, and at least "
            f"{MIN_WORDS} are needed. Please check your microphone and take the test again.")
    progress[sid] = {"stage": "grading"}
    result = await llm.grade(answers, fluency, pronunciation, mode, language)
    if pronunciation and pronunciation.get("source") == "local":
        result.pronunciation.band = pronunciation["band"]  # measured, so the language model does not decide it
    criteria = []
    for key, name in CRITERIA.items():
        item = getattr(result, key, None)
        criteria.append({"key": key, "name": name, **(item.model_dump() if item else {"band": None})})
    bands = [c["band"] for c in criteria if c["band"] is not None]
    return {
        "mode": mode,
        "language": language,
        "overall": overall_band(bands) if len(bands) == len(CRITERIA) else None,
        "note": note,
        "criteria": criteria,
        "spoken_feedback": result.spoken_feedback.model_dump(),
        "strengths": result.strengths,
        "mistakes": verified_mistakes(result.mistakes, answers),
        "study_plan": result.study_plan,
        "fluency": fluency,
        "pronunciation": pronunciation,
        "transcript": [{"seq": a["seq"], "part": a["part"], "question": a["question"], "answer": a["text"]}
                       for a in answers],
    }


async def _run(sid: str, mode: str, language: str) -> None:
    try:
        report = await build_report(sid, mode, language)
    except llm.GradingError as e:
        storage.finish_scoring(sid, None, str(e))
    except Exception:
        log.exception("Grading failed for session %s", sid)
        storage.finish_scoring(sid, None, "Something went wrong while grading. Your recording is saved, so you can "
                                          "try again.")
    else:
        storage.finish_scoring(sid, report)
        if natural.available():
            # The student hears this next, so have it ready.
            spoken = [part for pieces in natural.feedback_parts(report).values() for part in pieces]
            task = asyncio.create_task(asyncio.to_thread(natural.prepare, spoken))
            _running.add(task)
            task.add_done_callback(_running.discard)
    finally:
        progress.pop(sid, None)


def start(sid: str, state: dict) -> str:
    """Begin grading in the background. Returns "ok", "busy" or "no_tests"."""
    outcome = storage.begin_scoring(sid)
    if outcome != "ok":
        return outcome
    progress[sid] = {"stage": "listening"}
    task = asyncio.create_task(_run(sid, state["mode"], state["language"]))
    _running.add(task)  # asyncio only keeps weak references to tasks
    task.add_done_callback(_running.discard)
    return "ok"

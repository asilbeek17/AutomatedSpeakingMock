"""The exam as a state machine. State is a plain dict so it can be stored as JSON."""

import random

from . import questions

# Official timings: Part 1 is 4-5 min, Part 2 is 3-4 min with 1 min preparation, Part 3 is 4-5 min.
MODES = {
    "full": {"p1_topics": 3, "p1_per_topic": 4, "p1_limit": 285, "p3_questions": 7, "p3_limit": 285,
             "prep": 60, "talk": 120},
    "short": {"p1_topics": 1, "p1_per_topic": 2, "p1_limit": 90, "p3_questions": 2, "p3_limit": 120,
              "prep": 60, "talk": 120},
}
INTRO = ("Hello, and welcome to your speaking mock test. I'm your AI examiner, and this test is being recorded. "
         "Could you tell me your full name, please?")
PART1_LEAD = "Thank you. In this first part, I'd like to ask you some questions about yourself. "
CARD_INTRO = ("Thank you. Now I'm going to give you a topic, and I'd like you to talk about it for one to two minutes. "
              "Before you talk, you have one minute to think about what you're going to say. You can make notes if you "
              "wish. Here is your topic.")
CARD_START = ("All right. Remember, you have one to two minutes for this, so don't worry if I stop you. "
              "Please start speaking now.")
END = "Thank you. That is the end of the speaking test. I'll now review your answers and prepare your feedback."

PART1_ANSWER_SECONDS = 40
PART3_ANSWER_SECONDS = 75


def new_exam(mode: str, now: float, rng: random.Random | None = None) -> dict:
    rng = rng or random.Random()
    cfg = MODES[mode]
    topics = [rng.choice(questions.PART1_OPENERS)]
    topics += rng.sample(questions.PART1_TOPICS, cfg["p1_topics"] - 1)
    part1 = []
    for i, topic in enumerate(topics):
        for j, question in enumerate(topic["questions"][: cfg["p1_per_topic"]]):
            part1.append(_topic_opening(topic, i == 0) if j == 0 else question)
    state = {
        "mode": mode,
        "part1": part1,
        "card": rng.choice(questions.PART2_CARDS),
        "p1_index": 0,
        "p3_index": 0,
        "part_started": now,
        "seq": 0,
    }
    state["step"] = _step(
        state, "intro", 0, INTRO, max_seconds=20,
    )
    return state


def _step(state: dict, kind: str, part: int, text: str, max_seconds: int = 0, **extra) -> dict:
    return {"kind": kind, "part": part, "seq": state["seq"], "text": text, "max_seconds": max_seconds, **extra}


def _topic_opening(topic: dict, first: bool) -> str:
    return f"{'Let' if first else 'Now let'}'s talk about {topic['topic']}. {topic['questions'][0]}"


def _rounding(card: dict) -> str:
    return f"Thank you. {card['rounding']}"


def _part3_opening(card: dict, question: str) -> str:
    return (f"We've been talking about a topic from your own experience, and I'd like to discuss some more general "
            f"questions related to it. Let's consider {card['theme']}. {question}")


def all_lines() -> list[str]:
    """Every scripted line the examiner can say, exactly as spoken, in exam order."""
    lines = [INTRO]
    for topic in questions.PART1_OPENERS:
        lines += [PART1_LEAD + _topic_opening(topic, True), *topic["questions"][1:]]
    for topic in questions.PART1_TOPICS:
        lines += [_topic_opening(topic, False), *topic["questions"][1:]]
    lines += [CARD_INTRO, CARD_START]
    for card in questions.PART2_CARDS:
        lines += [_rounding(card), _part3_opening(card, card["part3"][0]), *card["part3"][1:]]
    return [*lines, END]


def needs_generated_question(state: dict, now: float) -> bool:
    """True when the next step is a Part 3 follow-up that should react to the last answer."""
    return state["step"]["kind"] == "part3" and not _part3_over(state, now)


def _part3_over(state: dict, now: float) -> bool:
    cfg = MODES[state["mode"]]
    return state["p3_index"] >= cfg["p3_questions"] or now - state["part_started"] >= cfg["p3_limit"]


def advance(state: dict, now: float, generated: str | None = None) -> dict:
    """Move to the next step after an answer. `generated` replaces the scripted Part 3 question."""
    cfg = MODES[state["mode"]]
    kind = state["step"]["kind"]
    card = state["card"]
    state["seq"] += 1

    if kind in ("intro", "part1"):
        if kind == "intro":
            state["part_started"] = now
            lead = PART1_LEAD
        else:
            lead = ""
        timed_out = now - state["part_started"] >= cfg["p1_limit"]
        if state["p1_index"] < len(state["part1"]) and not timed_out:
            text = lead + state["part1"][state["p1_index"]]
            state["p1_index"] += 1
            state["step"] = _step(state, "part1", 1, text, PART1_ANSWER_SECONDS)
        else:
            state["part_started"] = now
            state["step"] = _step(
                state, "long_turn", 2,
                CARD_INTRO,
                cfg["talk"],
                prep_seconds=cfg["prep"],
                start_text=CARD_START,
                card={k: card[k] for k in ("topic", "points", "final")},
            )
    elif kind == "long_turn":
        state["step"] = _step(state, "rounding", 2, _rounding(card), 30)
    elif kind in ("rounding", "part3"):
        if kind == "rounding":
            state["part_started"] = now
        if _part3_over(state, now):
            state["step"] = _step(state, "end", 0, END)
        else:
            text = generated or card["part3"][state["p3_index"]]
            if kind == "rounding":
                text = _part3_opening(card, text)
            state["p3_index"] += 1
            state["step"] = _step(state, "part3", 3, text, PART3_ANSWER_SECONDS)
    else:
        raise ValueError("The exam has already ended")
    return state["step"]

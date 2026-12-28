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
# The routine and tone follow the school's own examiner: a short welcome, "are you ready?", questions that react to the
# answers, and spoken feedback at the end.
INTRO = "Okay, let's get started. Hello, I'm your AI examiner. Can I ask your full name, please?"
READY = ("Thank you. This is a speaking mock exam, and it is being recorded. It consists of three parts. In part one, I will "
         "be asking you some warm-up questions about yourself and your interests. Are you ready?")
CARD_INTRO = ("Thank you. This is the end of part one, and it gives us a chance to move to part two. In part two, I will give "
              "you a topic card, and you will have to talk about it for one to two minutes. You have one minute to prepare, "
              "and you can take notes if you wish. Here is your topic card. Please take your time.")
CARD_START = "Okay, your preparation time has finished. You can start talking now."
END = ("Okay, thank you. This is the end of our speaking exam. It was very nice to talk to you. Now give me some time to go "
       "through my notes, and then I will give you some feedback and tips.")
ACKNOWLEDGE = ["", "Okay. ", "I see. "]  # said before the second and third question of a topic

# Short reactions that can be recorded once and said before a recorded question. The first suits any answer.
REACTIONS = {
    "I see what you mean.": "any ordinary answer",
    "Oh, that sounds nice.": "something pleasant, such as a place, a meal or a present",
    "That sounds like fun.": "an activity they enjoy",
    "That's interesting.": "an unusual fact or detail",
    "Oh, really? I didn't expect that.": "something surprising",
    "That makes sense.": "a clear reason or explanation",
    "I can understand that.": "a feeling, a worry or a dislike",
    "That must be difficult sometimes.": "a problem, hard work or stress",
    "Oh, I'm sorry to hear that.": "something sad, such as an illness or a loss",
    "That's one way to look at it.": "a strong or one-sided opinion",
    "All right, thank you.": "a very short, empty or confused answer",
}

PART1_ANSWER_SECONDS = 40
PART3_ANSWER_SECONDS = 75


def new_exam(mode: str, now: float, rng: random.Random | None = None, language: str = "en") -> dict:
    rng = rng or random.Random()
    cfg = MODES[mode]
    topics = [rng.choice(questions.PART1_OPENERS)]
    topics += rng.sample(questions.PART1_TOPICS, cfg["p1_topics"] - 1)
    part1 = []
    for i, topic in enumerate(topics):
        for j in range(cfg["p1_per_topic"]):
            # The last question of a topic reacts to the answers, so it can be replaced by one Claude writes.
            part1.append({"text": _topic_line(topic, i == 0, j), "topic": topic["topic"], "position": j,
                          "follow_up": j == cfg["p1_per_topic"] - 1})
    state = {
        "mode": mode,
        "language": language,  # of the feedback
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


def _topic_line(topic: dict, first: bool, position: int) -> str:
    question = topic["questions"][position]
    if position == 0:
        lead = f"Let me start by asking {topic['lead']}." if first else f"Okay, let's change the topic. Let's talk about {topic['topic']}."
        return f"{lead} {question}"
    return (ACKNOWLEDGE[position] if position < len(ACKNOWLEDGE) else "") + question


def _rounding(card: dict) -> str:
    return f"Thank you. {card['rounding']}"


def _part3_opening(card: dict, question: str) -> str:
    return (f"Thank you. This is the end of part two. Now, in part three, I will be asking you some questions about "
            f"{card['theme']}. {question}")


def react(reaction: str, scripted: str) -> str:
    """A scripted question with a reaction in place of its usual "Okay." or "I see."."""
    return f"{reaction} {_without_acknowledgement(scripted)}"


def _without_acknowledgement(line: str) -> str:
    return next((line.removeprefix(a) for a in ACKNOWLEDGE if a and line.startswith(a)), line)


def split_reaction(text: str) -> tuple[str, str] | None:
    return next(((r, text.removeprefix(r).strip()) for r in REACTIONS if text.startswith(r + " ")), None)


def all_lines() -> list[str]:
    """Every scripted line the examiner can say, exactly as spoken, in exam order."""
    lines = [INTRO, READY]
    for topic in questions.PART1_OPENERS:
        lines += [_topic_line(topic, True, j) for j in range(len(topic["questions"]))]
    for topic in questions.PART1_TOPICS:
        lines += [_topic_line(topic, False, j) for j in range(len(topic["questions"]))]
    lines += [CARD_INTRO, CARD_START]
    for card in questions.PART2_CARDS:
        lines += [_rounding(card), _part3_opening(card, card["part3"][0]), *card["part3"][1:]]
    # The last question of a topic can follow a reaction, so it is also needed without "Okay." or "I see.".
    last = {cfg["p1_per_topic"] - 1 for cfg in MODES.values()}
    for i, topic in enumerate(questions.PART1_OPENERS + questions.PART1_TOPICS):
        lines += [_without_acknowledgement(_topic_line(topic, i < len(questions.PART1_OPENERS), j)) for j in sorted(last)]
    return list(dict.fromkeys([*lines, END, *REACTIONS]))


def follow_up(state: dict, now: float) -> dict | None:
    """If the next question should react to the last answers: the part, theme, scripted question to fall back on, and how
    many earlier answers belong to the same discussion."""
    if state["step"]["kind"] == "part1" and state["p1_index"] < len(state["part1"]) and not _part1_timed_out(state, now):
        item = state["part1"][state["p1_index"]]
        if item["follow_up"]:
            return {"part": 1, "theme": item["topic"], "scripted": item["text"], "answers": item["position"]}
    if state["step"]["kind"] == "part3" and not _part3_over(state, now):
        return {"part": 3, "theme": state["card"]["theme"], "scripted": state["card"]["part3"][state["p3_index"]],
                "answers": state["p3_index"]}
    return None


def _part1_timed_out(state: dict, now: float) -> bool:
    return now - state["part_started"] >= MODES[state["mode"]]["p1_limit"]


def _part3_over(state: dict, now: float) -> bool:
    cfg = MODES[state["mode"]]
    return state["p3_index"] >= cfg["p3_questions"] or now - state["part_started"] >= cfg["p3_limit"]


def advance(state: dict, now: float, generated: str | None = None) -> dict:
    """Move to the next step after an answer. `generated` replaces the scripted question described by follow_up()."""
    cfg = MODES[state["mode"]]
    kind = state["step"]["kind"]
    card = state["card"]
    state["seq"] += 1

    if kind == "intro":
        state["step"] = _step(state, "ready", 0, READY, 10)
    elif kind in ("ready", "part1"):
        if kind == "ready":
            state["part_started"] = now
        if state["p1_index"] < len(state["part1"]) and not _part1_timed_out(state, now):
            text = generated or state["part1"][state["p1_index"]]["text"]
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

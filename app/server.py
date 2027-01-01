import asyncio
import logging
import secrets
import time
from contextlib import asynccontextmanager
from datetime import date
from typing import Annotated, Literal

from fastapi import Cookie, Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import accounts, clips, config, exam, grading, listening, llm, natural, practice, speech, storage, voice

log = logging.getLogger(__name__)
_background: set[asyncio.Task] = set()


def _in_background(work) -> None:
    task = asyncio.create_task(work)
    _background.add(task)  # asyncio only keeps a weak reference
    task.add_done_callback(_background.discard)


async def _load_voice() -> None:
    try:
        await asyncio.to_thread(voice.warm_up)
    except Exception:  # the exam works without it
        log.exception("The examiner's voice could not be loaded")


@asynccontextmanager
async def lifespan(_: FastAPI):
    storage.init()
    if voice.available():
        _in_background(_load_voice())
    yield
    natural.rest()


app = FastAPI(title="SpeakingMock", lifespan=lifespan)


class SignUp(BaseModel):
    email: str = Field(max_length=200)
    name: str = Field(max_length=100)
    birth_date: date
    password: str = Field(max_length=200)


class LogIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


class JoinSchool(BaseModel):
    code: str = Field(max_length=20)


class ParentLink(BaseModel):
    token: str = Field(max_length=100)


class ParentPermission(ParentLink):
    name: str = Field(max_length=100)
    relationship: Literal["mother", "father", "guardian"]
    language: Literal["uz", "ru", "en"]
    agree: Literal[True]


class Goal(BaseModel):
    goal: float | None = Field(ge=4, le=9, multiple_of=0.5)


class PracticeTips(BaseModel):
    question: str = Field(max_length=20)
    answer: str = Field(max_length=6000)
    language: Literal["en", "uz", "ru"] = "en"


class Score(BaseModel):
    game: Literal["rapid", "talk"]
    score: int = Field(ge=0)


class NewSession(BaseModel):
    mode: Literal["full", "short"] = "full"
    language: Literal["en", "uz", "ru"] = "en"
    consent: bool


COOKIE = "speakingmock_login"
WINDOW_SECONDS = 15 * 60
_attempts: dict[str, list[float]] = {}


def _limit(key: str, allowed: int) -> None:
    """Allow a number of attempts per window. Kept in memory, so it applies to one server process."""
    now = time.time()
    if len(_attempts) > 10_000:
        for old in [k for k, times in _attempts.items() if times[-1] < now - WINDOW_SECONDS]:
            del _attempts[old]
    recent = [t for t in _attempts.get(key, []) if t > now - WINDOW_SECONDS]
    if len(recent) >= allowed:
        raise HTTPException(429, "Too many attempts. Please wait 15 minutes and try again.")
    _attempts[key] = [*recent, now]


def current_user(token: Annotated[str | None, Cookie(alias=COOKIE)] = None) -> dict:
    user = accounts.user_for_login(token) if token else None
    if user is None:
        raise HTTPException(401, "Please log in")
    return user


User = Annotated[dict, Depends(current_user)]


def permitted_user(user: User) -> dict:
    """For everything that records or grades a voice."""
    if accounts.needs_permission(user):
        raise HTTPException(403, "You are under 18, so a parent or your school must give permission first.")
    return user


PermittedUser = Annotated[dict, Depends(permitted_user)]


def teacher(user: User) -> dict:
    if user["role"] != "teacher" or user["school_id"] is None:
        raise HTTPException(403, "Only teachers can do this")
    return user


Teacher = Annotated[dict, Depends(teacher)]


def _own(sid: str, user: dict) -> dict:
    session = storage.get_session(sid)
    if session is None or session["user_id"] != user["id"]:
        raise HTTPException(404, "Test not found")
    return session


def _readable(sid: str, user: dict) -> dict:
    """Students can read their own tests. Teachers can also read those of students in their school."""
    session = storage.get_session(sid)
    if session and session["user_id"] == user["id"]:
        return session
    if session and user["role"] == "teacher" and session["status"] == "done" \
            and user["school_id"] is not None and storage.school_of_owner(sid) == user["school_id"]:
        return session
    raise HTTPException(404, "Test not found")


def _log_in(response: Response, user_id: int) -> None:
    response.set_cookie(COOKIE, accounts.create_login(user_id), max_age=accounts.LOGIN_DAYS * 86400, httponly=True,
                        samesite="lax", secure=config.COOKIE_SECURE)


@app.exception_handler(accounts.AccountError)
async def account_error(_: Request, error: accounts.AccountError):
    return JSONResponse({"detail": str(error)}, status_code=400)


@app.post("/api/signup", status_code=201)
def sign_up(body: SignUp, request: Request, response: Response):
    _limit(f"signup:{request.client.host}", 20)
    _log_in(response, accounts.sign_up(body.email, body.name, body.birth_date, body.password))


@app.post("/api/login", status_code=204)
def log_in(body: LogIn, response: Response):
    _limit(f"login:{body.email.strip().lower()}", 10)
    _log_in(response, accounts.check_password(body.email, body.password))


@app.post("/api/logout", status_code=204)
def log_out(response: Response, token: Annotated[str | None, Cookie(alias=COOKIE)] = None):
    if token:
        accounts.end_login(token)
    response.delete_cookie(COOKIE)


@app.get("/api/me")
def me(user: User):
    is_teacher = user["role"] == "teacher"
    return {"name": user["name"], "email": user["email"], "role": user["role"], "school": user["school"],
            "tests_available": accounts.tests_available(user), "needs_permission": accounts.needs_permission(user), "goal": user["goal"],
            "school_tests_left": user["school_tests_left"] if is_teacher else None,
            "join_code": user["join_code"] if is_teacher else None}


@app.delete("/api/me", status_code=204)
def delete_me(user: User, response: Response):
    if any(t["status"] == "scoring" for t in storage.list_tests(user["id"])):
        raise HTTPException(409, "Please wait until grading has finished")
    storage.delete_user(user["id"])
    response.delete_cookie(COOKIE)


@app.put("/api/me/goal", status_code=204)
def set_goal(body: Goal, user: User):
    storage.set_goal(user["id"], body.goal)


@app.put("/api/school", status_code=204)
def join_school(body: JoinSchool, user: User):
    _limit(f"join:{user['id']}", 10)
    accounts.join_school(user["id"], body.code)


@app.delete("/api/school", status_code=204)
def leave_school(user: User):
    accounts.leave_school(user["id"])


@app.get("/api/school/students")
def students(user: Teacher):
    listed = storage.list_students(user["school_id"])
    for student in listed:
        student["under_18"] = not accounts.is_adult(student.pop("birth_date"))
    return listed


@app.put("/api/school/students/{student_id}/permission", status_code=204)
def confirm_permission(student_id: int, user: Teacher):
    accounts.confirm_school_permission(user, student_id, True)


@app.delete("/api/school/students/{student_id}/permission", status_code=204)
def remove_permission(student_id: int, user: Teacher):
    accounts.confirm_school_permission(user, student_id, False)


# The parent has no account: the private link the student sends them is their access.

@app.post("/api/parent-link")
def parent_link(user: User):
    if not accounts.needs_permission(user):
        raise HTTPException(409, "You do not need a parent's permission")
    return {"token": accounts.parent_link(user["id"])}


def _student_for_link(token: str, request: Request) -> dict:
    _limit(f"parent:{request.client.host}", 60)
    student = accounts.student_for_link(token)
    if student is None:
        raise HTTPException(404, "This link is not valid")
    return student


@app.post("/api/parent/view")
def parent_view(body: ParentLink, request: Request):
    student = _student_for_link(body.token, request)
    return {"student": student["name"], "approved": bool(student["approved"])}


@app.post("/api/parent/approve", status_code=204)
def parent_approve(body: ParentPermission, request: Request):
    student = _student_for_link(body.token, request)
    accounts.give_parent_permission(student["id"], body.name, body.relationship, body.language)


@app.post("/api/parent/withdraw", status_code=204)
def parent_withdraw(body: ParentLink, request: Request):
    """Stop new tests and delete every recording and report."""
    student = _student_for_link(body.token, request)
    accounts.withdraw_permission(student["id"])  # first, so no new test can start while the old ones are deleted
    if not storage.delete_tests(student["id"]):
        raise HTTPException(409, "A test is being graded")


@app.get("/api/config")
def get_config():
    return {"pronunciation": config.azure_configured() or listening.available(), "idle_clip": clips.idle_url(), "cutout": clips.cutout_url(),
            "listens": listening.available()}  # then practice does not need the browser's speech recognition


@app.get("/api/welcome")
def welcome():
    """A few questions that visitors can hear and answer on the front page. Their answers are not sent here."""
    return practice.sample(4)


@app.get("/api/home")
def home(user: User, offset: Annotated[int, Query(ge=-840, le=840)] = 0):
    """`offset` is how many minutes the student's clock is ahead of UTC."""
    now = time.time()
    found = practice.phrases(user["id"], now)
    return {"tests": [t for t in storage.list_tests(user["id"]) if t["status"] == "done"],
            "question": None if accounts.needs_permission(user) else practice.pick("part1"),
            "activity": practice.activity(storage.active_times(user["id"]), now, offset),
            "best": storage.best_scores(user["id"]),
            "phrases": {"due": len(found["due"]), "later": found["later"], "learned": found["learned"]}}


# Practice. Nothing recorded here is stored.

def _recording(audio: UploadFile):
    data = audio.file.read(config.MAX_AUDIO_BYTES + 1)
    if len(data) > config.MAX_AUDIO_BYTES:
        raise HTTPException(413, "Recording is too long")
    try:
        return speech.read_wav(data)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


def _question(qid: str) -> dict:
    if qid not in practice.QUESTIONS:
        raise HTTPException(404, "Question not found")
    return practice.QUESTIONS[qid]


def _phrase(phrase_id: int, user: dict) -> dict:
    phrase = storage.get_phrase(phrase_id, user["id"])
    if phrase is None:
        raise HTTPException(404, "Phrase not found")
    return phrase


@app.get("/api/practice/question")
def practice_question(kind: Literal["part1", "part2", "part3"], _: PermittedUser, previous: str = ""):
    return practice.pick(kind, previous)


@app.post("/api/practice/answers")
def practice_answer(user: PermittedUser, question: Annotated[str, Form()], audio: Annotated[UploadFile, File()],
                    transcript: Annotated[str, Form(max_length=10_000)] = ""):
    _limit(f"practice:{user['id']}", 60)
    kind = _question(question)["kind"]
    samples = _recording(audio)
    text = practice.heard(samples, transcript)
    measured = practice.measure(samples, text)
    if measured["words"] < 5:
        raise HTTPException(422, "We could not hear an answer. Please check your microphone and try again.")
    practice.log(user["id"], kind)
    return {"text": text, **measured}


@app.post("/api/practice/tips")
async def practice_tips(body: PracticeTips, user: PermittedUser):
    _limit(f"tips:{user['id']}", 20)
    question = _question(body.question)
    try:
        result = await llm.coach(question["kind"], question["text"], body.answer, body.language)
    except llm.GradingError as e:
        raise HTTPException(503, str(e)) from e
    mistakes = grading.verified_mistakes(result.mistakes, [{"text": body.answer}])
    storage.add_phrases(user["id"], mistakes, time.time())
    pieces = natural.parts(result.stronger_answer)
    version = secrets.token_urlsafe(8)
    _versions[version] = (user["id"], pieces)
    while len(_versions) > 500:
        del _versions[next(iter(_versions))]
    _in_background(asyncio.to_thread(natural.prepare, [*pieces, *(m["correction"] for m in mistakes)]))
    return {"good": result.good, "mistakes": mistakes, "stronger_answer": result.stronger_answer,
            "voice": [f"/api/practice/versions/{version}/{i}" for i in range(len(pieces))] if _has_voice() else []}


# Stronger answers that can be heard. Only text written here is spoken, so nobody can make the examiner say something else.
_versions: dict[str, tuple[int, list[str]]] = {}


def _has_voice() -> bool:
    return natural.available() or voice.available()


def _spoken(text: str) -> Response:
    sound, keep = natural.speak(text), True
    if sound is None:
        keep = False  # the natural voice may be free next time
        if not voice.available():
            raise HTTPException(404, "No voice on this server")
        sound = voice.speak(text)
    return Response(sound, media_type="audio/wav", headers={"Cache-Control": "private, max-age=600" if keep else "no-store"})


@app.get("/api/practice/versions/{version}/{part}")
def version_voice(version: str, part: int, user: PermittedUser):
    owner, pieces = _versions.get(version, (None, []))
    if owner != user["id"] or not 0 <= part < len(pieces):
        raise HTTPException(404, "Not found")
    return _spoken(pieces[part])


@app.get("/api/practice/rapid")
def rapid_questions(_: PermittedUser):
    return practice.sample(practice.RAPID_QUESTIONS)


@app.get("/api/practice/scores")
def best_scores(user: User):
    return storage.best_scores(user["id"])


@app.post("/api/practice/scores")
def save_score(body: Score, user: PermittedUser):
    """The browser times these games, so a score is only ever shown to the student who made it."""
    before = storage.best_scores(user["id"]).get(body.game)
    score = min(body.score, practice.GAMES[body.game])
    practice.log(user["id"], body.game, score)
    return {"score": score, "before": before, "record": score > (before or 0)}


@app.get("/api/practice/echo")
async def echo_sentence(_: PermittedUser, previous: str = ""):
    sentence = practice.echo(previous)
    _in_background(asyncio.to_thread(natural.prepare, [sentence["text"]]))
    return {**sentence, "clip": clips.url(sentence["text"]) or (f"/api/practice/echo/{sentence['id']}/voice" if _has_voice() else None)}


def _echo(eid: str) -> str:
    if eid not in practice.ECHOES:
        raise HTTPException(404, "Sentence not found")
    return practice.ECHOES[eid]


@app.get("/api/practice/echo/{eid}/voice")
def echo_voice(eid: str, _: PermittedUser):
    return _spoken(_echo(eid))


@app.post("/api/practice/echo/{eid}")
def repeat_sentence(eid: str, user: PermittedUser, audio: Annotated[UploadFile, File()],
                    transcript: Annotated[str, Form(max_length=1000)] = ""):
    _limit(f"phrases:{user['id']}", 200)
    sentence = _echo(eid)
    samples = _recording(audio)
    said = practice.heard(samples, transcript)
    practice.log(user["id"], "echo")
    return {"said": said, "words": practice.compare("", sentence, said)["words"]}


@app.get("/api/practice/phrases")
async def practice_phrases(user: PermittedUser):
    found = await asyncio.to_thread(practice.phrases, user["id"], time.time())
    _in_background(asyncio.to_thread(natural.prepare, [p["better"] for p in found["due"][:10]]))
    return found


@app.post("/api/practice/phrases/{phrase_id}")
def say_phrase(phrase_id: int, user: PermittedUser, audio: Annotated[UploadFile, File()],
               transcript: Annotated[str, Form(max_length=1000)] = ""):
    _limit(f"phrases:{user['id']}", 200)
    phrase = _phrase(phrase_id, user)
    said = practice.heard(_recording(audio), transcript)
    result = practice.compare(phrase["quote"], phrase["better"], said)
    practice.log(user["id"], "phrase")
    return {**result, "said": said, **practice.review(phrase, result["ok"], time.time())}


@app.post("/api/practice/phrases/{phrase_id}/skip", status_code=204)
def skip_phrase(phrase_id: int, user: PermittedUser):
    """For a correction that is wrong or not useful. It is kept, so that the test does not add it again."""
    storage.review_phrase(_phrase(phrase_id, user)["id"], practice.SKIPPED, time.time())


@app.get("/api/practice/phrases/{phrase_id}/voice")
def phrase_voice(phrase_id: int, user: PermittedUser):
    return _spoken(_phrase(phrase_id, user)["better"])


@app.get("/api/sessions")
def my_tests(user: User):
    return storage.list_tests(user["id"])


@app.post("/api/sessions", status_code=201)
async def create_session(body: NewSession, user: PermittedUser):
    if not body.consent:
        raise HTTPException(400, "Consent to recording is required")
    if accounts.tests_available(user) < 1:
        raise HTTPException(402, "You have no tests left.")
    sid = secrets.token_urlsafe(24)
    now = time.time()
    state = exam.new_exam(body.mode, now, language=body.language)
    storage.create_session(sid, user["id"], now, state)
    _in_background(llm.warm_up())
    return {"id": sid, "step": clips.for_browser(state["step"], sid)}


@app.post("/api/sessions/{sid}/answers")
async def submit_answer(
    sid: str,
    user: PermittedUser,
    seq: Annotated[int, Form()],
    audio: Annotated[UploadFile, File()],
    transcript: Annotated[str, Form(max_length=10_000)] = "",
):
    session = _own(sid, user)
    state = session["state"]
    step = state["step"]
    if seq == step["seq"] - 1:
        return {"step": clips.for_browser(step, sid)}  # a retry of an answer we already have
    if session["status"] != "active" or step["kind"] == "end":
        raise HTTPException(409, "This test has finished")
    if seq != step["seq"]:
        raise HTTPException(409, "This answer is out of order")
    data = await audio.read(config.MAX_AUDIO_BYTES + 1)
    if len(data) > config.MAX_AUDIO_BYTES:
        raise HTTPException(413, "Recording is too long")
    try:
        speech.read_wav(data)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    storage.add_answer(sid, step, transcript.strip(), data)

    now = time.time()
    question = None
    follow_up = exam.follow_up(state, now)
    # Without the free voice, ask a question that has a recording as written: a new one would be in the computer voice.
    # When the examiner's reactions are recorded, a reaction and a recorded question keep the whole test in one voice.
    recorded = not config.LIVE_QUESTIONS and clips.reactions_recorded()
    if follow_up and (recorded or voice.available() or not clips.url(follow_up["scripted"])):
        history = [a for a in storage.get_answers(sid) if a["kind"] == step["kind"]][-follow_up["answers"]:]
        if recorded:
            question = exam.react(await llm.choose_reaction(storage.get_answers(sid)), follow_up["scripted"])
        else:
            question = await llm.next_question(follow_up["part"], follow_up["theme"], history, follow_up["scripted"])
        latest = _own(sid, user)["state"]
        if latest["seq"] != seq:
            return {"step": clips.for_browser(latest["step"], sid)}  # a retry overtook this request while Claude was writing
    step = exam.advance(state, now, question)
    storage.save_state(sid, state)
    upcoming = exam.follow_up(state, now)
    if upcoming and recorded:
        # The model reads its instructions while the student is still answering, so the real choice is quick.
        _in_background(llm.choose_reaction([{"question": step["text"], "transcript": ""}]))
    elif upcoming:
        so_far = [a for a in storage.get_answers(sid) if a["kind"] == step["kind"]]
        so_far = so_far[-(upcoming["answers"] - 1):] if upcoming["answers"] > 1 else []
        _in_background(llm.prepare_question(upcoming["part"], upcoming["theme"], so_far))
    if step["kind"] == "end":
        llm.test_over()
    if step["kind"] == "end" and grading.start(sid, state) == "no_tests":
        storage.finish_scoring(sid, None, "You have no tests left. Your recording is saved and can be graded later.")
    return {"step": clips.for_browser(step, sid)}


@app.get("/api/sessions/{sid}/voice/{seq}/{part}")
def get_voice(sid: str, seq: int, part: int, user: PermittedUser):
    """One sentence of the current question, spoken, so that the first can play while the next is being made. It is made on request and not stored, because it can repeat what a student said."""
    step = _own(sid, user)["state"]["step"]
    parts = voice.sentences(step["text"])
    if seq != step["seq"] or not 0 <= part < len(parts) or not voice.available():
        raise HTTPException(404, "No voice for this question")
    return Response(voice.speak(parts[part]), media_type="audio/wav", headers={"Cache-Control": "private, max-age=600"})


@app.get("/api/sessions/{sid}/report")
def get_report(sid: str, user: User):
    session = _readable(sid, user)
    return {"mine": session["user_id"] == user["id"], "status": session["status"], "report": session["report"], "error": session["error"],
            "progress": grading.progress.get(sid),
            "voice": {key: [f"/api/sessions/{sid}/feedback/{key}/{i}" for i in range(len(pieces))]
                      for key, pieces in natural.feedback_parts(session["report"]).items()}
            if session["status"] == "done" and natural.available() else {}}


@app.get("/api/sessions/{sid}/feedback/{key}/{part}")
def feedback_voice(sid: str, key: str, part: int, user: User):
    session = _readable(sid, user)
    pieces = natural.feedback_parts(session["report"]).get(key, []) if session["status"] == "done" else []
    if not 0 <= part < len(pieces):
        raise HTTPException(404, "Not found")
    return _spoken(pieces[part])


@app.post("/api/sessions/{sid}/regrade", status_code=202)
async def regrade(sid: str, user: PermittedUser):
    session = _own(sid, user)
    outcome = grading.start(sid, session["state"]) if session["status"] == "failed" else "busy"
    if outcome == "no_tests":
        raise HTTPException(402, "You have no tests left.")
    if outcome != "ok":
        raise HTTPException(409, "This test cannot be graded again")
    return {"status": "scoring"}


@app.get("/api/sessions/{sid}/audio/{seq}")
def get_audio(sid: str, seq: int, user: User):
    _readable(sid, user)
    path = storage.audio_path(sid, seq)
    if not path.is_file():
        raise HTTPException(404, "Recording not found")
    return FileResponse(path, media_type="audio/wav")


@app.delete("/api/sessions/{sid}", status_code=204)
def delete_session(sid: str, user: User):
    if _own(sid, user)["status"] == "scoring":
        raise HTTPException(409, "Please wait until grading has finished")
    storage.delete_session(sid)


app.mount("/examiner", StaticFiles(directory=config.MEDIA_DIR, check_dir=False), name="examiner")
app.mount("/", StaticFiles(directory=config.STATIC_DIR, html=True), name="static")

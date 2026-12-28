import asyncio
import logging
import secrets
import time
from contextlib import asynccontextmanager
from datetime import date
from typing import Annotated, Literal

from fastapi import Cookie, Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import accounts, clips, config, exam, grading, listening, llm, speech, storage, voice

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
            "tests_available": accounts.tests_available(user), "needs_permission": accounts.needs_permission(user),
            "school_tests_left": user["school_tests_left"] if is_teacher else None,
            "join_code": user["join_code"] if is_teacher else None}


@app.delete("/api/me", status_code=204)
def delete_me(user: User, response: Response):
    if any(t["status"] == "scoring" for t in storage.list_tests(user["id"])):
        raise HTTPException(409, "Please wait until grading has finished")
    storage.delete_user(user["id"])
    response.delete_cookie(COOKIE)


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
    return {"pronunciation": config.azure_configured() or listening.available(), "idle_clip": clips.idle_url()}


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
    return {"mine": session["user_id"] == user["id"], "status": session["status"], "report": session["report"], "error": session["error"]}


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

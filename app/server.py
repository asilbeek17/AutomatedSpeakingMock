import secrets
import time
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import Cookie, Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import accounts, clips, config, exam, grading, llm, speech, storage


@asynccontextmanager
async def lifespan(_: FastAPI):
    storage.init()
    yield


app = FastAPI(title="SpeakingMock", lifespan=lifespan)


class SignUp(BaseModel):
    email: str = Field(max_length=200)
    name: str = Field(max_length=100)
    password: str = Field(max_length=200)


class LogIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


class JoinSchool(BaseModel):
    code: str = Field(max_length=20)


class NewSession(BaseModel):
    mode: Literal["full", "short"] = "full"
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
    _log_in(response, accounts.sign_up(body.email, body.name, body.password))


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
    teacher = user["role"] == "teacher"
    return {"name": user["name"], "email": user["email"], "role": user["role"], "school": user["school"],
            "tests_available": accounts.tests_available(user),
            "school_tests_left": user["school_tests_left"] if teacher else None,
            "join_code": user["join_code"] if teacher else None}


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
def students(user: User):
    if user["role"] != "teacher" or user["school_id"] is None:
        raise HTTPException(403, "Only teachers can see this page")
    return storage.list_students(user["school_id"])


@app.get("/api/config")
def get_config():
    return {"pronunciation": config.azure_configured(), "idle_clip": clips.idle_url()}


@app.get("/api/sessions")
def my_tests(user: User):
    return storage.list_tests(user["id"])


@app.post("/api/sessions", status_code=201)
def create_session(body: NewSession, user: User):
    if not body.consent:
        raise HTTPException(400, "Consent to recording is required")
    if accounts.tests_available(user) < 1:
        raise HTTPException(402, "You have no tests left.")
    sid = secrets.token_urlsafe(24)
    now = time.time()
    state = exam.new_exam(body.mode, now)
    storage.create_session(sid, user["id"], now, state)
    return {"id": sid, "step": clips.for_browser(state["step"])}


@app.post("/api/sessions/{sid}/answers")
async def submit_answer(
    sid: str,
    user: User,
    seq: Annotated[int, Form()],
    audio: Annotated[UploadFile, File()],
    transcript: Annotated[str, Form(max_length=10_000)] = "",
):
    session = _own(sid, user)
    state = session["state"]
    step = state["step"]
    if seq == step["seq"] - 1:
        return {"step": clips.for_browser(step)}  # a retry of an answer we already have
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
    scripted = state["card"]["part3"][min(state["p3_index"], len(state["card"]["part3"]) - 1)]
    # With a recorded clip, ask the scripted question: a new one would switch to the computer voice.
    if exam.needs_generated_question(state, now) and not clips.url(scripted):
        history = [a for a in storage.get_answers(sid) if a["kind"] == "part3"]
        question = await llm.next_question(state["card"]["theme"], history, scripted)
        latest = _own(sid, user)["state"]
        if latest["seq"] != seq:
            return {"step": clips.for_browser(latest["step"])}  # a retry overtook this request while Claude was writing
    step = exam.advance(state, now, question)
    storage.save_state(sid, state)
    if step["kind"] == "end" and grading.start(sid, state["mode"]) == "no_tests":
        storage.finish_scoring(sid, None, "You have no tests left. Your recording is saved and can be graded later.")
    return {"step": clips.for_browser(step)}


@app.get("/api/sessions/{sid}/report")
def get_report(sid: str, user: User):
    session = _readable(sid, user)
    return {"mine": session["user_id"] == user["id"], "status": session["status"], "report": session["report"], "error": session["error"]}


@app.post("/api/sessions/{sid}/regrade", status_code=202)
async def regrade(sid: str, user: User):
    session = _own(sid, user)
    outcome = grading.start(sid, session["state"]["mode"]) if session["status"] == "failed" else "busy"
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

import asyncio
import io
import json
import math
import random
import struct
import time
import wave
from collections import OrderedDict
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from app import accounts, clips, config, exam, grading, intonation, listening, llm, natural, practice, server, speech, storage, voice


def make_wav(*segments, rate=16000):
    """Each segment is (seconds, amplitude)."""
    samples = [int(amp * math.sin(i * 0.2)) for seconds, amp in segments for i in range(int(seconds * rate))]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()


def criterion(band):
    return {"evidence": "e", "band": band, "next_band_advice": "a"}


ASSESSMENT = {
    "fluency_coherence": criterion(6), "lexical_resource": criterion(6), "grammatical_range_accuracy": criterion(5),
    "mistakes": [
        {"criterion": "grammar", "quote": "She go to school", "correction": "She goes to school", "explanation": "x"},
        {"criterion": "grammar", "quote": "never said this", "correction": "y", "explanation": "x"},
    ],
    "strengths": ["s"], "study_plan": ["p"], "spoken_feedback": {"part1": "one", "part2": "two", "part3": "three", "closing": "bye"},
}
SPEECH = "She go to school every day because it is near and I like it very much."


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "AZURE_KEY", "")
    monkeypatch.setattr(config, "LOCAL_MODEL", "")
    monkeypatch.setattr(config, "MEDIA_DIR", tmp_path / "media")
    monkeypatch.setattr(voice, "available", lambda: False)
    monkeypatch.setattr(natural, "available", lambda: False)
    monkeypatch.setattr(natural, "_made", OrderedDict())
    monkeypatch.setattr(listening, "available", lambda: False)
    monkeypatch.setattr(server, "_attempts", {})

    async def question(part, theme, history, scripted):
        return f"Part {part}, generated after {len(history)} answers?"

    async def grade(answers, fluency, pronunciation, mode, language):
        if pronunciation:
            return llm.FullAssessment(**ASSESSMENT, pronunciation=criterion(6))
        return llm.LanguageAssessment(**ASSESSMENT)

    monkeypatch.setattr(llm, "next_question", question)
    monkeypatch.setattr(llm, "grade", grade)
    with TestClient(server.app) as c:
        sign_up(c, "ana@example.com")
        yield c


def sign_up(c, email, birth_date="1990-01-01"):
    c.cookies.clear()
    response = c.post("/api/signup", json={"email": email, "name": email.split("@")[0], "birth_date": birth_date,
                                             "password": "correct horse"})
    assert response.status_code == 201, response.text


def log_in(c, email):
    c.cookies.clear()
    assert c.post("/api/login", json={"email": email, "password": "correct horse"}).status_code == 204


def remaining(c):
    return c.get("/api/me").json()["tests_available"]


def submit(client, sid, seq, text=SPEECH, audio=None):
    return client.post(f"/api/sessions/{sid}/answers", data={"seq": seq, "transcript": text},
                       files={"audio": ("a.wav", audio or make_wav((1, 8000)), "audio/wav")})


def take_exam(client, text=SPEECH, mode="short", language="en"):
    session = client.post("/api/sessions", json={"mode": mode, "language": language, "consent": True}).json()
    step, steps = session["step"], [session["step"]]
    while step["kind"] != "end":
        response = submit(client, session["id"], step["seq"], text)
        assert response.status_code == 200, response.text
        step = response.json()["step"]
        steps.append(step)
    for _ in range(100):
        report = client.get(f"/api/sessions/{session['id']}/report").json()
        if report["status"] != "scoring":
            return session["id"], steps, report
        time.sleep(0.05)
    raise AssertionError("grading never finished")


def test_full_exam_order_and_report(client):
    sid, steps, result = take_exam(client, mode="full")
    kinds = [s["kind"] for s in steps]
    assert kinds == ["intro", "ready"] + ["part1"] * 12 + ["long_turn", "rounding"] + ["part3"] * 7 + ["end"]
    assert steps[14]["prep_seconds"] == 60 and steps[14]["max_seconds"] == 120
    generated = [i for i, s in enumerate(steps) if "generated" in s["text"]]
    assert generated == [5, 9, 13, *range(17, 23)]  # the last question of each Part 1 topic, and Part 3 after the first
    assert steps[9]["text"] == "Part 1, generated after 3 answers?" and steps[17]["text"] == "Part 3, generated after 1 answers?"
    report = result["report"]
    assert report["transcript"][12]["question"].startswith("Describe ")
    assert report["overall"] is None and report["criteria"][3]["band"] is None and report["note"]
    assert [m["quote"] for m in report["mistakes"]] == ["She go to school"]
    assert client.get(f"/api/sessions/{sid}/audio/1").status_code == 200


def test_overall_band_given_with_pronunciation(client, monkeypatch):
    monkeypatch.setattr(config, "AZURE_KEY", "k")
    monkeypatch.setattr(config, "AZURE_REGION", "r")
    monkeypatch.setattr(speech, "transcribe", lambda path: SPEECH)
    monkeypatch.setattr(speech, "assess_pronunciation", lambda path: [PHRASE])
    report = take_exam(client)[2]["report"]
    assert report["overall"] == 5.5  # mean of 6, 6, 5, 6 is 5.75
    assert report["note"] is None


def test_azure_failure_still_gives_language_bands(client, monkeypatch):
    monkeypatch.setattr(config, "AZURE_KEY", "k")
    monkeypatch.setattr(config, "AZURE_REGION", "r")

    def fail(path):
        raise RuntimeError("down")

    monkeypatch.setattr(speech, "transcribe", fail)
    monkeypatch.setattr(speech, "assess_pronunciation", lambda path: [])
    report = take_exam(client)[2]["report"]
    assert report["overall"] is None and report["criteria"][0]["band"] == 6 and "failed" in report["note"]


def test_feedback_uses_the_chosen_language(client, monkeypatch):
    asked = []

    async def grade(answers, fluency, pronunciation, mode, language):
        asked.append(language)
        return llm.LanguageAssessment(**ASSESSMENT)

    monkeypatch.setattr(llm, "grade", grade)
    report = take_exam(client, language="uz")[2]["report"]
    assert asked == ["uz"] and report["language"] == "uz" and report["spoken_feedback"]["closing"] == "bye"
    assert all(a["part"] > 0 for a in report["transcript"])
    assert client.post("/api/sessions", json={"consent": True, "language": "xx"}).status_code == 422


def test_silence_is_not_graded_and_can_be_retried(client):
    sid, _, result = take_exam(client, text="")
    assert result["status"] == "failed" and "not enough speech" in result["error"]
    assert client.post(f"/api/sessions/{sid}/regrade").status_code == 202


def test_answers_are_validated_and_retries_are_safe(client):
    assert client.post("/api/sessions", json={"consent": False}).status_code == 400
    sid = client.post("/api/sessions", json={"consent": True}).json()["id"]
    assert submit(client, sid, 0, audio=b"not audio").status_code == 400
    assert submit(client, sid, 0, audio=make_wav((1, 8000), rate=8000)).status_code == 400
    assert submit(client, sid, 5).status_code == 409
    first = submit(client, sid, 0).json()
    assert submit(client, sid, 0).json() == first
    assert client.get("/api/sessions/nope/report").status_code == 404


def test_delete_removes_recordings(client):
    sid = take_exam(client)[0]
    folder = config.DATA_DIR / "recordings" / sid
    assert folder.is_dir()
    assert client.delete(f"/api/sessions/{sid}").status_code == 204
    assert not folder.exists() and storage.get_answers(sid) == []
    assert client.get(f"/api/sessions/{sid}/report").status_code == 404


def test_parts_end_on_time():
    state = exam.new_exam("full", 0, random.Random(1))
    exam.advance(state, 5)
    exam.advance(state, 10)
    assert exam.advance(state, 10 + 285)["kind"] == "long_turn"
    exam.advance(state, 500)
    assert exam.advance(state, 520)["kind"] == "part3"
    assert exam.advance(state, 520 + 285)["kind"] == "end"


def test_pauses_are_found_and_edges_ignored():
    samples = speech.read_wav(make_wav((2, 0), (1, 8000), (1.5, 0), (1, 8000), (2, 0)))
    metrics = speech.pause_metrics(samples)
    assert len(metrics["pauses"]) == 1
    assert metrics["pauses"][0] == pytest.approx(1.5, abs=0.1)
    assert metrics["speaking_span"] == pytest.approx(3.5, abs=0.1)
    assert speech.pause_metrics(speech.read_wav(make_wav((2, 0))))["speaking_span"] == 0


PHRASE = {"NBest": [{
    "PronunciationAssessment": {"AccuracyScore": 80, "FluencyScore": 70, "ProsodyScore": 60},
    "Words": [
        {"Word": "I", "PronunciationAssessment": {"AccuracyScore": 95}},
        {"Word": "think", "PronunciationAssessment": {"AccuracyScore": 40}, "Phonemes": [
            {"Phoneme": "th", "PronunciationAssessment": {"AccuracyScore": 10}},
            {"Phoneme": "ih", "PronunciationAssessment": {"AccuracyScore": 90}}]},
    ],
}]}


def test_pronunciation_summary():
    summary = speech.pronunciation_summary([PHRASE, PHRASE, {"NBest": []}])
    assert (summary["accuracy"], summary["prosody"], summary["words_assessed"]) == (80, 60, 4)
    assert summary["weak_words"] == [{"word": "think", "accuracy": 40, "times": 2, "weak_sounds": ["th"]}]
    assert speech.pronunciation_summary([]) is None


@pytest.mark.parametrize("bands,expected", [([6, 6, 6, 6], 6), ([6, 6, 6, 7], 6), ([6, 6, 7, 7], 6.5), ([6, 7, 7, 7], 6.5)])
def test_overall_band(bands, expected):
    assert grading.overall_band(bands) == expected


def test_grading_without_claude_credentials_explains_itself(monkeypatch):
    monkeypatch.setattr(config, "LOCAL_MODEL", "")
    class NoCredentials:
        def __getattr__(self, name):
            raise TypeError("Could not resolve authentication method.")

    monkeypatch.setattr(llm, "_client", NoCredentials)
    with pytest.raises(llm.GradingError, match="not signed in"):
        asyncio.run(llm.grade([], {}, None, "full"))


def test_everything_private_needs_a_login(client):
    sid = take_exam(client)[0]
    client.cookies.clear()
    for method, path in [("GET", "/api/me"), ("GET", "/api/sessions"), ("POST", "/api/sessions"),
                         ("GET", f"/api/sessions/{sid}/report"), ("GET", f"/api/sessions/{sid}/audio/1"),
                         ("DELETE", f"/api/sessions/{sid}"), ("GET", "/api/school/students")]:
        assert client.request(method, path, json={"consent": True} if method == "POST" else None).status_code == 401, path


def test_other_students_cannot_touch_a_test(client):
    sid = take_exam(client)[0]
    sign_up(client, "ben@example.com")
    assert client.get(f"/api/sessions/{sid}/report").status_code == 404
    assert client.get(f"/api/sessions/{sid}/audio/1").status_code == 404
    assert client.delete(f"/api/sessions/{sid}").status_code == 404
    assert submit(client, sid, 0).status_code == 404


def test_three_free_tests_then_stop(client):
    for left in (2, 1, 0):
        sid = take_exam(client)[0]
        assert remaining(client) == left
    client.delete(f"/api/sessions/{sid}")
    assert remaining(client) == 0  # deleting a report does not give the test back
    assert client.post("/api/sessions", json={"consent": True}).status_code == 402


def test_ungraded_test_is_given_back(client):
    take_exam(client, text="")
    assert remaining(client) == 3


def test_running_out_during_a_test_keeps_the_recording(client):
    session = client.post("/api/sessions", json={"mode": "short", "consent": True}).json()
    accounts.grant_user("ana@example.com", -3)
    step = session["step"]
    while step["kind"] != "end":
        step = submit(client, session["id"], step["seq"]).json()["step"]
    report = client.get(f"/api/sessions/{session['id']}/report").json()
    assert report["status"] == "failed" and "no tests left" in report["error"]
    assert client.post(f"/api/sessions/{session['id']}/regrade").status_code == 402
    accounts.grant_user("ana@example.com", 1)
    assert client.post(f"/api/sessions/{session['id']}/regrade").status_code == 202


def test_only_one_test_open_at_a_time(client):
    first = client.post("/api/sessions", json={"consent": True}).json()["id"]
    submit(client, first, 0)
    client.post("/api/sessions", json={"consent": True})
    assert submit(client, first, 1).status_code == 404
    assert not (config.DATA_DIR / "recordings" / first).exists()


def test_school_shares_tests_and_teacher_sees_only_own_students(client):
    code, other = accounts.create_school("North School", 1), accounts.create_school("South School", 0)
    accounts.grant_user("ana@example.com", -3)
    assert client.put("/api/school", json={"code": "WRONG"}).status_code == 400
    assert client.put("/api/school", json={"code": code.lower()}).status_code == 204
    assert remaining(client) == 1
    sid = take_exam(client)[0]
    assert remaining(client) == 0
    assert client.get("/api/school/students").status_code == 403

    sign_up(client, "teacher@example.com")
    accounts.make_teacher("teacher@example.com", code)
    listed = client.get("/api/school/students").json()
    assert [s["email"] for s in listed] == ["ana@example.com"] and listed[0]["tests"][0]["id"] == sid
    assert client.get(f"/api/sessions/{sid}/report").json()["mine"] is False
    assert client.get(f"/api/sessions/{sid}/audio/1").status_code == 200
    assert client.delete(f"/api/sessions/{sid}").status_code == 404

    accounts.make_teacher("teacher@example.com", other)
    assert client.get("/api/school/students").json() == []
    assert client.get(f"/api/sessions/{sid}/report").status_code == 404


def test_login_logout_and_account_deletion(client):
    sid = take_exam(client)[0]
    assert client.post("/api/signup", json={"email": "ANA@example.com", "name": "x", "birth_date": "1990-01-01", "password": "12345678"}).status_code == 400
    assert client.post("/api/login", json={"email": "ana@example.com", "password": "wrong"}).status_code == 400
    old = dict(client.cookies)
    client.post("/api/logout")
    client.cookies.update(old)
    assert client.get("/api/me").status_code == 401  # the old cookie no longer works
    log_in(client, "ana@example.com")
    assert client.delete("/api/me").status_code == 204
    assert client.get("/api/me").status_code == 401
    assert not (config.DATA_DIR / "recordings" / sid).exists()


def test_password_guessing_is_limited(client):
    guess = {"email": "ana@example.com", "password": "wrong"}
    assert [client.post("/api/login", json=guess).status_code for _ in range(11)] == [400] * 10 + [429]


def test_recorded_clips_are_used(client):
    config.MEDIA_DIR.mkdir()
    (config.MEDIA_DIR / f"{clips.key(exam.INTRO)}.mp4").write_bytes(b"x")
    session = client.post("/api/sessions", json={"mode": "short", "consent": True}).json()
    assert session["step"]["clip"] == f"/examiner/{clips.key(exam.INTRO)}.mp4"
    assert submit(client, session["id"], 0).json()["step"]["clip"] is None


def test_script_lists_every_line_the_examiner_says():
    lines = set(exam.all_lines())
    for seed in range(200):
        state = exam.new_exam("full", 0, random.Random(seed))
        assert state["step"]["text"] in lines
        while state["step"]["kind"] != "end":
            step = exam.advance(state, 0)
            assert step["text"] in lines and step.get("start_text", exam.INTRO) in lines


CHILD = f"{date.today().year - 14}-01-01"
START = {"mode": "short", "consent": True}


def test_age_is_counted_to_the_day():
    assert not accounts.is_adult("2008-06-15", date(2026, 6, 14))
    assert accounts.is_adult("2008-06-15", date(2026, 6, 15))
    assert not accounts.is_adult("2008-02-29", date(2026, 2, 28)) and accounts.is_adult("2008-02-29", date(2026, 3, 1))
    assert not accounts.is_adult(None)


def test_sign_up_needs_a_sensible_birth_date(client):
    body = {"email": "new@example.com", "name": "x", "password": "12345678"}
    assert client.post("/api/signup", json=body).status_code == 422
    assert client.post("/api/signup", json={**body, "birth_date": date.today().isoformat()}).status_code == 400


def test_parent_can_give_and_withdraw_permission(client):
    sign_up(client, "kid@example.com", CHILD)
    assert client.get("/api/me").json()["needs_permission"] is True
    assert client.post("/api/sessions", json=START).status_code == 403
    link = client.post("/api/parent-link").json()
    assert client.post("/api/parent-link").json() == link  # a link that was already sent keeps working
    child_cookies = dict(client.cookies)

    client.cookies.clear()  # the parent has no account
    assert client.post("/api/parent/view", json={"token": "wrong"}).status_code == 404
    assert client.post("/api/parent/view", json=link).json() == {"student": "kid", "approved": False}
    form = {**link, "name": "Parent Name", "relationship": "mother", "language": "uz"}
    assert client.post("/api/parent/approve", json={**form, "agree": False}).status_code == 422
    assert client.post("/api/parent/approve", json={**form, "agree": True}).status_code == 204

    client.cookies.update(child_cookies)
    sid = take_exam(client)[0]
    unfinished = client.post("/api/sessions", json=START).json()["id"]
    assert client.post("/api/parent/withdraw", json=link).status_code == 204
    assert client.get(f"/api/sessions/{sid}/report").status_code == 404
    assert not (config.DATA_DIR / "recordings" / sid).exists()
    assert submit(client, unfinished, 0).status_code == 403
    assert client.post("/api/sessions", json=START).status_code == 403


def test_withdrawing_during_grading_blocks_new_tests_and_can_be_repeated(client):
    sign_up(client, "kid@example.com", CHILD)
    link = client.post("/api/parent-link").json()
    client.post("/api/parent/approve", json={**link, "name": "Parent Name", "relationship": "father", "language": "ru", "agree": True})
    sid = client.post("/api/sessions", json=START).json()["id"]
    assert storage.begin_scoring(sid) == "ok"
    assert client.post("/api/parent/withdraw", json=link).status_code == 409
    assert client.post("/api/sessions", json=START).status_code == 403
    storage.finish_scoring(sid, None, "x")
    assert client.post(f"/api/sessions/{sid}/regrade").status_code == 403
    assert client.post("/api/parent/withdraw", json=link).status_code == 204
    assert storage.get_session(sid) is None


def test_school_permission_counts_only_in_that_school(client):
    code, other = accounts.create_school("North School", 5), accounts.create_school("South School", 5)
    sign_up(client, "other@example.com")
    accounts.make_teacher("other@example.com", other)
    sign_up(client, "teacher@example.com")
    accounts.make_teacher("teacher@example.com", code)
    sign_up(client, "kid@example.com", CHILD)
    client.put("/api/school", json={"code": code})
    assert client.post("/api/sessions", json=START).status_code == 403

    log_in(client, "teacher@example.com")
    student = client.get("/api/school/students").json()[0]
    assert student["under_18"] is True and student["permission"] is None and "birth_date" not in student
    path = f"/api/school/students/{student['id']}/permission"
    log_in(client, "kid@example.com")
    assert client.put(path).status_code == 403
    log_in(client, "other@example.com")
    assert client.put(path).status_code == 400
    log_in(client, "teacher@example.com")
    assert client.put(path).status_code == 204
    assert client.get("/api/school/students").json()[0]["permission"] == "school"

    log_in(client, "kid@example.com")
    assert client.post("/api/sessions", json=START).status_code == 201
    client.put("/api/school", json={"code": other})
    assert client.post("/api/sessions", json=START).status_code == 403


def test_older_database_gets_the_birth_date_column(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    with storage.connect() as con:
        con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL, password TEXT NOT NULL, "
                    "role TEXT NOT NULL DEFAULT 'student', school_id INTEGER, tests_left INTEGER NOT NULL, created REAL NOT NULL)")
    storage.init_schema()
    storage.init_schema()
    assert accounts.sign_up("a@example.com", "A", date(1990, 1, 1), "12345678")


def local_model(monkeypatch, *replies):
    """Stand in for Ollama. Each reply is an answer text, or an exception to raise."""
    sent, replies = [], list(replies)

    def handle(request):
        sent.append(json.loads(request.content))
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        text, reason = reply if isinstance(reply, tuple) else (reply, "stop")
        return httpx.Response(200, json={"message": {"content": text}, "done_reason": reason})

    real = httpx.AsyncClient
    monkeypatch.setattr(config, "LOCAL_MODEL", "some-model")
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handle)))
    monkeypatch.setattr(llm, "_client", lambda: pytest.fail("Claude must not be called"))
    return sent


def test_local_model_grades_and_retries_bad_output(monkeypatch):
    sent = local_model(monkeypatch, ("{", "length"), "not json", json.dumps(ASSESSMENT))
    with pytest.raises(llm.GradingError, match="usable"):
        asyncio.run(llm.grade([], {}, None, "full"))
    assert asyncio.run(llm.grade([], {}, None, "full")).lexical_resource.band == 6
    assert len(sent) == 3 and "format" in sent[0]
    assert sent[0]["format"]["properties"]["mistakes"]["maxItems"] == 10


def test_local_model_switched_off(monkeypatch):
    local_model(monkeypatch, httpx.ConnectError("x"), httpx.ConnectError("x"))
    with pytest.raises(llm.GradingError, match="not running"):
        asyncio.run(llm.grade([], {}, None, "full"))
    assert asyncio.run(llm.next_question(3, "t", [], "Scripted?")) == "Scripted?"


def test_local_model_writes_follow_ups(monkeypatch):
    local_model(monkeypatch, "Okay. Why is that?", "x" * 400)
    assert asyncio.run(llm.next_question(1, "t", [], "Scripted?")) == "Okay. Why is that?"
    assert asyncio.run(llm.next_question(1, "t", [], "Scripted?")) == "Scripted?"


def test_a_long_take_is_cut_into_one_clip_per_line(tmp_path):
    lines = [line for _, line in clips.script()[2:5]]
    rate, characters, samples = 8000, [], []
    for line in ["\n", *lines]:
        for c in line + "\n\n":
            start = len(samples) / rate
            samples += [0 if c == "\n" else 5000] * (4000 if c == "\n" else 400)
            characters.append({"text": c, "start_time": start, "end_time": len(samples) / rate})
        characters[-3]["end_time"] -= 0.2  # real timings can end before the sound does
    with wave.open(str(tmp_path / "take.wav"), "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", ""))
        w.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    assert clips.cut_take(tmp_path / "take.wav", characters, tmp_path / "out") == lines
    for line in lines:
        with wave.open(str(tmp_path / "out" / f"{clips.key(line)}.wav")) as w:
            assert w.getnframes() / rate == pytest.approx(len(line) * 0.05 + 0.24, abs=0.01)


def test_recorded_reactions_keep_the_test_in_one_voice(client, monkeypatch):
    config.MEDIA_DIR.mkdir()
    for name, _ in clips.script():
        (config.MEDIA_DIR / f"{name}.wav").write_bytes(b"x")
    monkeypatch.setattr(voice, "available", lambda: True)

    async def reaction(history):
        return "That sounds like fun."

    monkeypatch.setattr(llm, "choose_reaction", reaction)
    for mode in exam.MODES:
        session = client.post("/api/sessions", json={"mode": mode, "consent": True}).json()
        step, reactions = session["step"], 0
        while step["kind"] != "end":
            step = submit(client, session["id"], step["seq"]).json()["step"]
            assert step["clip"].startswith("/examiner/")
            if "clip_parts" in step:
                reactions += 1
                said, question = exam.split_reaction(step["text"])
                assert step["clip_parts"] == [clips.url(said), clips.url(question)]
                assert not question.startswith(("Okay", "I see"))
        assert reactions >= 2


def test_reaction_falls_back_to_the_neutral_one(monkeypatch):
    history = [{"question": "Do you walk?", "transcript": "Yes, every day."}]
    monkeypatch.setattr(config, "LOCAL_MODEL", "test")

    async def answer(*args, **kwargs):
        return replies.pop()

    monkeypatch.setattr(llm, "_ask_local", answer)
    replies = ["99", "not a number", "3"]
    chosen = [asyncio.run(llm.choose_reaction(history)) for _ in range(3)]
    neutral = list(exam.REACTIONS)[0]
    assert chosen == ["That sounds like fun.", neutral, neutral]
    replies = ["3"]  # the last two reactions are not repeated
    history = [{"question": f"{r} And you?", "transcript": "I play."} for r in (neutral, "That sounds like fun.")]
    assert asyncio.run(llm.choose_reaction(history)) not in (neutral, "That sounds like fun.")


def test_the_examiner_reacts_in_the_same_voice(client, monkeypatch):
    monkeypatch.setattr(config, "LIVE_QUESTIONS", True)
    config.MEDIA_DIR.mkdir()
    for name, _ in clips.script():
        (config.MEDIA_DIR / f"{name}.wav").write_bytes(b"x")

    async def question(part, theme, history, scripted):
        return "Really? Why is that?"

    monkeypatch.setattr(llm, "next_question", question)
    monkeypatch.setattr(voice, "speak", lambda text: text.encode())

    def last_part1_question():
        sid = client.post("/api/sessions", json={"mode": "short", "consent": True}).json()["id"]
        return sid, [submit(client, sid, seq).json()["step"] for seq in range(3)][-1]

    _, step = last_part1_question()
    assert step["clip"].startswith("/examiner/")  # without the free voice, the recorded question is asked
    monkeypatch.setattr(voice, "available", lambda: True)
    sid, step = last_part1_question()
    assert step["text"] == "Really? Why is that?" and step["clip"] == f"/api/sessions/{sid}/voice/3"
    assert step["clip_parts"] == 2
    assert [client.get(f"{step['clip']}/{i}").content for i in range(2)] == [b"Really?", b"Why is that?"]
    assert client.get(f"{step['clip']}/2").status_code == client.get(f"/api/sessions/{sid}/voice/2/0").status_code == 404
    client.cookies.clear()
    assert client.get(step["clip"] + "/0").status_code == 401


def test_voice_sentences():
    assert voice.sentences("I see. Why? ") == ["I see.", "Why?"]
    assert voice.sentences("Okay. Who taught you?") == ["Okay, Who taught you?"]


def spoken(word, sounds, score=-0.5):
    return {"word": word, "score": score, "sounds": [(s, score) for s in sounds]}


def test_local_pronunciation_summary():
    clear = [spoken("sit", ["s", "ɪ", "t"])] * 40
    assert listening.summary([{"text": "", "words": clear[:29]}]) is None  # too little speech
    good = listening.summary([{"text": "", "words": clear}])
    assert good["weak_sounds"] == []
    poor = listening.summary([{"text": "", "words": clear + [spoken("think", ["θ"], -6.0)] * 6}])
    assert [(s["sound"], s["times"], s["words"]) for s in poor["weak_sounds"]] == [("th (as in think)", 6, ["think"])]
    assert poor["accuracy"] < good["accuracy"]
    once = listening.summary([{"text": "", "words": clear + [spoken("think", ["θ"], -6.0)]}])
    assert once["weak_sounds"] == []  # one unclear word proves nothing


def test_sounds_are_aligned_in_order():
    np = pytest.importorskip("numpy")
    probabilities = np.full((9, 3), 0.01)
    for frame, sound in enumerate([0, 1, 1, 0, 2, 0, 1, 1, 0]):
        probabilities[frame, sound] = 0.98
    probabilities[4] = [0.5, 0.45, 0.05]  # the second sound is unclear
    first, second, third = listening.align(np.log(probabilities), [1, 2, 1])
    assert first == pytest.approx(math.log(0.98)) and third == pytest.approx(math.log(0.98))
    assert second == pytest.approx(math.log(0.05))
    assert listening.align(np.log(probabilities), [1, 2] * 5) is None


def test_free_speech_analysis_sets_the_band(client, monkeypatch):
    words = [spoken("sit", ["s", "ɪ", "t"])] * 30
    monkeypatch.setattr(listening, "available", lambda: True)
    monkeypatch.setattr(listening, "analyse", lambda samples: {"text": SPEECH + " " + SPEECH, "words": words})
    report = take_exam(client)[2]["report"]
    band = {c["key"]: c["band"] for c in report["criteria"]}["pronunciation"]
    assert band == report["pronunciation"]["band"] == 7  # the language model's 6 is replaced
    assert report["overall"] is not None and "estimate" in report["note"]
    assert report["transcript"][0]["answer"].startswith(SPEECH)


def test_a_broken_up_recording_gets_no_pronunciation_band(client, monkeypatch):
    pytest.importorskip("numpy")
    steady = speech.read_wav(make_wav((3, 5000)))
    broken = speech.read_wav(make_wav(*[(0.2, 5000), (0.1, 0)] * 10))
    assert listening.dropouts([steady]) < 0.01 < listening.MAX_DROPOUTS < listening.dropouts([broken])
    monkeypatch.setattr(listening, "available", lambda: True)
    monkeypatch.setattr(listening, "analyse", lambda samples: {"text": SPEECH + " " + SPEECH, "words": []})
    monkeypatch.setattr(listening, "dropouts", lambda recordings: 0.3)
    report = take_exam(client)[2]["report"]
    assert report["overall"] is None and "cuts in and out" in report["note"]


def test_examiner_photo_is_used_until_there_is_a_video(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MEDIA_DIR", tmp_path)
    assert clips.idle_url() is None
    (tmp_path / "idle.jpg").write_bytes(b"photo")
    assert clips.idle_url() == "/examiner/idle.jpg"
    (tmp_path / "idle.mp4").write_bytes(b"video")
    assert clips.idle_url() == "/examiner/idle.mp4"


# Practice

def practise(client, kind="part1", text=SPEECH):
    question = client.get(f"/api/practice/question?kind={kind}").json()
    return question, client.post("/api/practice/answers", data={"question": question["id"], "transcript": text},
                                 files={"audio": ("a.wav", make_wav((2, 8000)), "audio/wav")})


def say(client, phrase, text):
    return client.post(f"/api/practice/phrases/{phrase['id']}", data={"transcript": text},
                       files={"audio": ("a.wav", make_wav((1, 8000)), "audio/wav")}).json()


def test_practice_is_free_and_keeps_no_recording(client, tmp_path):
    for kind in ("part1", "part2", "part3"):
        question, response = practise(client, kind)
        assert response.status_code == 200 and response.json()["words"] == 16
        assert ("card" in question) == (kind == "part2")
    assert remaining(client) == 3 and not list(tmp_path.rglob("*.wav"))
    home = client.get("/api/home").json()
    assert home["activity"]["streak"] == 1 and home["activity"]["week"][-1]["done"] and home["tests"] == []
    assert practise(client, text="")[1].status_code == 422


def test_a_new_question_is_not_the_last_one():
    first = practice.pick("part2")
    assert all(practice.pick("part2", first["id"])["id"] != first["id"] for _ in range(50))


def test_every_practice_question_that_is_in_the_script_uses_its_exact_line():
    script = set(exam.all_lines())
    assert all(q["line"] in script for q in practice.QUESTIONS.values() if q["kind"] != "part2")


def test_practice_plays_only_the_question_and_knows_when_each_word_is_said(client, monkeypatch):
    qid, question = next((i, q) for i, q in practice.QUESTIONS.items() if q["line"].startswith("I see. "))
    monkeypatch.setattr(practice, "QUESTIONS", {qid: question})
    config.MEDIA_DIR.mkdir()
    whole = config.MEDIA_DIR / f"{clips.key(question['line'])}.wav"
    whole.write_bytes(make_wav((0.5, 8000), (0.5, 0), (2, 8000), rate=24000))
    before = practice.pick("part1")
    assert before["clip"] == f"/examiner/{whole.name}" and before["starts"] is None

    def word_times(audio, text):
        count = len(text.split())
        question_only = [(0.12 + i * 0.1, 0.2 + i * 0.1) for i in range(count)]
        return question_only if text == question["text"] else [(0, 0.2), (0.2, 0.5)] + [(1 + i * 0.1, 1.1 + i * 0.1) for i in range(count - 2)]
    monkeypatch.setattr(listening, "word_times", word_times)
    other = exam.INTRO
    (config.MEDIA_DIR / f"{clips.key(other)}.wav").write_bytes(make_wav((0.1, 0), (9, 8000)))
    lines = {question["text"]: question["line"], other: other}
    for _ in range(2):  # measured again, the question is cut again
        assert clips.time_words(lines) == (1, 2)
    picked = practice.pick("part1")
    assert picked["clip"] == f"/examiner/{qid}.wav" and len(picked["starts"]) == len(question["text"].split())
    with wave.open(str(config.MEDIA_DIR / f"{qid}.wav")) as w:
        assert w.getnframes() / w.getframerate() == pytest.approx(2.12, abs=0.03)  # the reaction is gone, the question is whole
    (config.MEDIA_DIR / f"{qid}.wav").write_bytes(make_wav((1, 8000)))  # a new recording has not been measured yet
    assert practice.pick("part1")["starts"] is None
    assert clips.time_words(lines) == (0, 2)  # a recording of the question itself is kept
    with wave.open(str(config.MEDIA_DIR / f"{qid}.wav")) as w:
        assert w.getnframes() == 16000


def test_tips_become_phrases(client, monkeypatch):
    async def coach(kind, question, answer, language):
        return llm.Coaching(good="g", mistakes=ASSESSMENT["mistakes"], stronger_answer="s")

    monkeypatch.setattr(llm, "coach", coach)
    question, _ = practise(client)
    tips = client.post("/api/practice/tips", json={"question": question["id"], "answer": SPEECH}).json()
    assert [m["quote"] for m in tips["mistakes"]] == ["She go to school"]  # the other quote was never said
    assert [p["better"] for p in client.get("/api/practice/phrases").json()["due"]] == ["She goes to school"]


def test_phrases_come_back_until_they_are_learned(client, monkeypatch):
    take_exam(client)
    phrase = client.get("/api/practice/phrases").json()["due"][0]
    assert not say(client, phrase, "she go to school")["ok"]
    assert say(client, phrase, "She goes to school.")["days"] == 1
    assert client.get("/api/practice/phrases").json() == {"due": [], "later": 1, "learned": 0}
    now = time.time()
    for days in (3, 7):
        assert say(client, phrase, "she goes to school")["days"] == days
    assert practice.phrases(1, now + 8 * 86400)["due"]
    assert say(client, phrase, "she goes to school")["learned"]
    assert client.get("/api/practice/phrases").json() == {"due": [], "later": 0, "learned": 1}


def test_phrases_are_private_and_go_with_their_test(client):
    sid = take_exam(client)[0]
    phrase = client.get("/api/practice/phrases").json()["due"][0]
    sign_up(client, "ben@example.com")
    assert client.post(f"/api/practice/phrases/{phrase['id']}/skip").status_code == 404
    log_in(client, "ana@example.com")
    assert client.post(f"/api/practice/phrases/{phrase['id']}/skip").status_code == 204
    assert client.get("/api/practice/phrases").json() == {"due": [], "later": 0, "learned": 0}
    assert len(storage.list_phrases(1)) == 1
    client.delete(f"/api/sessions/{sid}")
    assert storage.list_phrases(1) == []


def test_under_18_needs_permission_to_practise_and_withdrawing_deletes_it(client):
    sign_up(client, "kid@example.com", f"{date.today().year - 14}-01-01")
    assert client.get("/api/practice/question?kind=part1").status_code == 403
    token = client.post("/api/parent-link").json()["token"]
    client.post("/api/parent/approve", json={"token": token, "name": "A Parent", "relationship": "mother", "language": "en", "agree": True})
    assert practise(client)[1].status_code == 200
    assert client.post("/api/parent/withdraw", json={"token": token}).status_code == 204
    assert client.get("/api/home").json()["activity"]["streak"] == 0


@pytest.mark.parametrize("quote, better, said, ok", [
    ("She go to school", "She goes to school", "she goes to school", True),
    ("She go to school", "She goes to school", "she go to school", False),
    ("I am agree with this", "I agree with this", "I agree with this.", True),
    ("I am agree with this", "I agree with this", "I am agree with this.", False),  # only takes a word away
    ("I have went there", "I have been there", "I've been there", True),
    ("it is depend on the weather", "it depends on the weather", "um it depends on weather", True),
    ("I like it", "I like it very much", "", False),
])
def test_corrected_words_must_be_said(quote, better, said, ok):
    assert practice.compare(quote, better, said)["ok"] is ok


def test_the_phrase_is_shown_as_written():
    words = practice.compare("I am have a car", "I don't have a car.", "I have a car")["words"]
    assert [w["word"] for w in words] == ["I", "don't", "have", "a", "car."]
    assert [w["heard"] for w in words] == [True, False, True, True, True]


def test_streak_follows_the_students_own_days():
    now = 1_800_000_000  # 08:00 UTC
    day = 86400
    assert practice.activity([now - day, now - 2 * day, now - 4 * day], now, 300)["streak"] == 2  # today is not over yet
    assert practice.activity([now - 2 * day], now, 0)["streak"] == 0
    late = now - 9 * 3600  # 23:00 yesterday in UTC, 04:00 today in Tashkent
    assert not practice.activity([late], now, 0)["today"] and practice.activity([late], now, 300)["today"]


def test_target_band(client):
    assert client.put("/api/me/goal", json={"goal": 6.5}).status_code == 204
    assert client.get("/api/me").json()["goal"] == 6.5
    assert client.put("/api/me/goal", json={"goal": 6.3}).status_code == 422
    client.put("/api/me/goal", json={"goal": None})
    assert client.get("/api/me").json()["goal"] is None


def test_coach_with_the_local_model(monkeypatch):
    monkeypatch.setattr(config, "LOCAL_MODEL", "small")

    async def answer(*args):
        return json.dumps({"good": "g", "mistakes": [], "stronger_answer": "s"})

    monkeypatch.setattr(llm, "_ask_local", answer)
    assert asyncio.run(llm.coach("part1", "q", "a", "uz")).stronger_answer == "s"

    async def broken(*args):
        raise httpx.ConnectError("off")

    monkeypatch.setattr(llm, "_ask_local", broken)
    with pytest.raises(llm.GradingError):
        asyncio.run(llm.coach("part1", "q", "a", "en"))


def test_phrases_use_the_natural_voice_and_check_its_words(client, monkeypatch):
    take_exam(client)
    phrase = client.get("/api/practice/phrases").json()["due"][0]
    url = f"/api/practice/phrases/{phrase['id']}/voice"
    assert client.get(url).status_code == 404
    monkeypatch.setattr(voice, "available", lambda: True)
    monkeypatch.setattr(voice, "speak", lambda text: b"simple")
    assert client.get(url).content == b"simple"

    made, room = [], [False]

    def make(text):
        made.append(text)
        return make_wav((0 if len(made) == 1 else 0.1, 0), (1, 8000), rate=24000)  # the first starts in the middle of a word

    heard = iter(["She goes to school.", "She go to school", "She goes to school."])
    monkeypatch.setattr(natural, "available", lambda: True)
    monkeypatch.setattr(natural, "_make", make)
    monkeypatch.setattr(intonation, "judge", lambda text, samples: 0)
    monkeypatch.setattr(listening, "available", lambda: True)
    monkeypatch.setattr(listening, "transcribe", lambda samples: next(heard))
    monkeypatch.setattr(llm, "make_room", lambda: room[0])
    assert client.get(url).content == b"simple" and not made  # a test needs the memory
    room[0] = True
    assert client.get(url).content[:4] == b"RIFF"
    assert client.get(url).content[:4] == b"RIFF" and made == ["She goes to school"] * 3  # abrupt, then wrong, then kept


def glide(start, end, seconds=1.2):
    """A buzz like a voice, level at first, whose pitch moves from `start` to `end` Hz in the last third of a second."""
    samples, phase = [], 0.0
    for i in range(int(seconds * 16000)):
        late = max(0, i / 16000 - (seconds - 0.4)) / 0.4
        phase += 2 * math.pi * start * (end / start) ** late / 16000
        samples.append(int(4000 * sum(math.sin(k * phase) / k for k in range(1, 8))))
    return samples


def test_a_sentence_must_end_with_its_natural_tone():
    assert intonation.rises("Do you live in a city?") and not intonation.rises("Do you like tea or coffee?")
    assert intonation.rises("Will you walk more or less?")
    assert not intonation.rises("What do you like?") and not intonation.rises("I do.")
    falling, rising, flat = (intonation.tune(glide(140, end)) for end in (95, 190, 140))
    assert falling["move"] < -3 and rising["move"] > 3 and abs(flat["move"]) < 0.5
    for sentence, right, wrong in (("What do you like?", falling, rising), ("Do you like it?", rising, falling)):
        assert intonation.distance(sentence, right) < intonation.distance(sentence, flat) < intonation.distance(sentence, wrong)
    assert intonation.tune([0] * 16000) is None


def test_only_the_owner_hears_a_stronger_answer(client, monkeypatch):
    async def coach(*args):
        return llm.Coaching(good="g", mistakes=[], stronger_answer="A better answer.")

    monkeypatch.setattr(llm, "coach", coach)
    monkeypatch.setattr(voice, "available", lambda: True)
    monkeypatch.setattr(voice, "speak", lambda text: text.encode())
    tips = client.post("/api/practice/tips", json={"question": next(iter(practice.QUESTIONS)), "answer": SPEECH}).json()
    assert client.get(tips["voice"][0]).content == b"A better answer."
    sign_up(client, "ben@example.com")
    assert client.get(tips["voice"][0]).status_code == 404


def test_the_model_stays_in_memory_during_a_test(monkeypatch):
    monkeypatch.setattr(config, "LOCAL_MODEL", "small")
    monkeypatch.setattr(llm, "_needed_until", 0.0)
    unloaded = []
    monkeypatch.setattr(httpx, "post", lambda url, **kw: unloaded.append(kw["json"]["keep_alive"]))
    assert llm.make_room() and unloaded == [0]
    with llm._using_model(llm.TEST_SECONDS):
        assert not llm.make_room()
    assert not llm.make_room() and unloaded == [0]


def test_long_texts_are_spoken_in_parts():
    text = " ".join(["This is one sentence that is quite long."] * 12)
    assert " ".join(natural.parts(text)) == text and all(len(p) <= natural.PART_LENGTH for p in natural.parts(text))


def test_english_feedback_is_spoken_by_the_examiner(client, monkeypatch):
    spoken = []
    monkeypatch.setattr(natural, "available", lambda: True)
    monkeypatch.setattr(natural, "rest", lambda: None)
    monkeypatch.setattr(natural, "speak", lambda text: spoken.append(text) or text.encode())
    sid, _, result = take_exam(client)
    for _ in range(50):
        if len(spoken) == 4:
            break
        time.sleep(0.05)
    assert spoken == ["one", "two", "three", "bye"]  # made before the student asks
    urls = result["voice"]
    assert client.get(urls["part2"][0]).content == b"two"
    assert client.get(urls["part2"][0][:-1] + "1").status_code == 404
    assert take_exam(client, language="uz")[2]["voice"] == {}
    sign_up(client, "ben@example.com")
    assert client.get(urls["part2"][0]).status_code == 404


def test_the_memory_is_free_once_a_test_is_over(monkeypatch):
    monkeypatch.setattr(config, "LOCAL_MODEL", "small")
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: None)
    with llm._using_model(llm.TEST_SECONDS):
        pass
    assert not llm.make_room()
    llm.test_over()
    assert llm.make_room()


def test_visitors_can_hear_questions_before_they_sign_up(client, tmp_path):
    question = client.get("/api/home").json()["question"]
    assert question["id"] in practice.QUESTIONS and question["kind"] == "part1"
    client.cookies.clear()
    questions = client.get("/api/welcome").json()
    assert len({q["text"] for q in questions}) == 4 and set(questions[0]) == {"id", "text", "clip", "starts"}
    assert client.get("/api/config").json()["cutout"] is None
    (tmp_path / "media").mkdir(exist_ok=True)
    (tmp_path / "media" / "cutout.png").write_bytes(b"x")
    assert client.get("/api/config").json()["cutout"] == "/examiner/cutout.png"


def test_home_has_no_question_without_a_parents_permission(client):
    sign_up(client, "kid@example.com", f"{date.today().year - 14}-01-01")
    assert client.get("/api/home").json()["question"] is None


def test_games_keep_the_best_score(client):
    def score(game, points):
        return client.post("/api/practice/scores", json={"game": game, "score": points}).json()

    assert score("talk", 40) == {"score": 40, "before": None, "record": True}
    assert score("talk", 25) == {"score": 25, "before": 40, "record": False}
    assert score("rapid", 10**6)["score"] == practice.GAMES["rapid"]
    assert client.get("/api/practice/scores").json() == client.get("/api/home").json()["best"]
    assert client.get("/api/home").json()["best"] == {"talk": 40, "rapid": practice.GAMES["rapid"]}
    assert client.post("/api/practice/scores", json={"game": "other", "score": 1}).status_code == 422
    sign_up(client, "ben@example.com")
    assert client.get("/api/home").json()["best"] == {}


def test_rapid_questions_are_different_and_can_be_answered(client):
    questions = client.get("/api/practice/rapid").json()
    assert len({q["id"] for q in questions}) == practice.RAPID_QUESTIONS
    assert all(q["id"] in practice.QUESTIONS for q in questions)


def test_repeating_after_the_examiner(client):
    sentence = client.get("/api/practice/echo").json()
    assert sentence["clip"] is None
    said = " ".join(sentence["text"].split()[1:])
    heard = client.post(f"/api/practice/echo/{sentence['id']}", data={"transcript": said},
                        files={"audio": ("a.wav", make_wav((1, 8000)), "audio/wav")}).json()["words"]
    assert " ".join(w["word"] for w in heard) == sentence["text"]
    assert not heard[0]["heard"] and all(w["heard"] for w in heard[2:])
    assert client.post("/api/practice/echo/nothing", files={"audio": ("a.wav", make_wav((1, 8000)), "audio/wav")}).status_code == 404


def test_older_practice_table_gets_scores(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    storage.init()
    with storage.connect() as con:
        con.execute("ALTER TABLE practice DROP COLUMN score")
    storage.init()
    assert storage.best_scores(1) == {}

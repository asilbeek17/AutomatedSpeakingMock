import asyncio
import io
import math
import random
import struct
import time
import wave

import pytest
from fastapi.testclient import TestClient

from app import accounts, clips, config, exam, grading, llm, server, speech, storage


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
    "strengths": ["s"], "study_plan": ["p"], "examiner_summary": "ok",
}
SPEECH = "She go to school every day because it is near and I like it very much."


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "AZURE_KEY", "")
    monkeypatch.setattr(config, "MEDIA_DIR", tmp_path / "media")
    monkeypatch.setattr(server, "_attempts", {})

    async def question(theme, history, scripted):
        return f"Generated after {len(history)} answers?"

    async def grade(answers, fluency, pronunciation, mode):
        if pronunciation:
            return llm.FullAssessment(**ASSESSMENT, pronunciation=criterion(6))
        return llm.LanguageAssessment(**ASSESSMENT)

    monkeypatch.setattr(llm, "next_question", question)
    monkeypatch.setattr(llm, "grade", grade)
    with TestClient(server.app) as c:
        sign_up(c, "ana@example.com")
        yield c


def sign_up(c, email):
    c.cookies.clear()
    response = c.post("/api/signup", json={"email": email, "name": email.split("@")[0], "password": "correct horse"})
    assert response.status_code == 201, response.text


def log_in(c, email):
    c.cookies.clear()
    assert c.post("/api/login", json={"email": email, "password": "correct horse"}).status_code == 204


def remaining(c):
    return c.get("/api/me").json()["tests_available"]


def submit(client, sid, seq, text=SPEECH, audio=None):
    return client.post(f"/api/sessions/{sid}/answers", data={"seq": seq, "transcript": text},
                       files={"audio": ("a.wav", audio or make_wav((1, 8000)), "audio/wav")})


def take_exam(client, text=SPEECH, mode="short"):
    session = client.post("/api/sessions", json={"mode": mode, "consent": True}).json()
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
    assert kinds == ["intro"] + ["part1"] * 12 + ["long_turn", "rounding"] + ["part3"] * 7 + ["end"]
    assert steps[13]["prep_seconds"] == 60 and steps[13]["max_seconds"] == 120
    assert steps[16]["text"] == "Generated after 1 answers?"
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
    assert client.post("/api/signup", json={"email": "ANA@example.com", "name": "x", "password": "12345678"}).status_code == 400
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

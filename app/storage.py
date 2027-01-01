import json
import shutil
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS schools (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, join_code TEXT NOT NULL UNIQUE,
    tests_left INTEGER NOT NULL CHECK (tests_left >= 0)
);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL, password TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'student', school_id INTEGER REFERENCES schools(id),
    tests_left INTEGER NOT NULL CHECK (tests_left >= 0), created REAL NOT NULL, birth_date TEXT
);
-- Permission for a student under 18. source is 'parent' (given through the link) or 'school' (a teacher confirmed
-- that the school holds a signed form). A school's confirmation only counts while the student is in that school.
CREATE TABLE IF NOT EXISTS permissions (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, source TEXT NOT NULL,
    school_id INTEGER REFERENCES schools(id), given_by TEXT NOT NULL, relationship TEXT, language TEXT,
    created REAL NOT NULL, PRIMARY KEY (user_id, source)
);
CREATE TABLE IF NOT EXISTS parent_links (
    token TEXT PRIMARY KEY, user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS logins (
    token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires REAL NOT NULL
);
-- paid_by is who was charged for the test: 'user', 'school:<id>', or NULL if nobody is currently charged.
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created REAL NOT NULL, status TEXT NOT NULL, paid_by TEXT,
    state TEXT NOT NULL, report TEXT, error TEXT
);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS answers (
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL, part INTEGER NOT NULL, kind TEXT NOT NULL,
    question TEXT NOT NULL, transcript TEXT NOT NULL,
    PRIMARY KEY (session_id, seq)
);
CREATE TABLE IF NOT EXISTS practice (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, kind TEXT NOT NULL, created REAL NOT NULL,
    score INTEGER  -- only for games
);
CREATE INDEX IF NOT EXISTS practice_user ON practice(user_id);
-- Corrected mistakes to say again. session_id is the test they came from, or NULL for quick practice.
CREATE TABLE IF NOT EXISTS phrases (
    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE, quote TEXT NOT NULL, better TEXT NOT NULL, why TEXT NOT NULL,
    level INTEGER NOT NULL DEFAULT 0, due REAL NOT NULL, UNIQUE (user_id, better)
);
"""

# For a query on "users u": who gave the permission that is valid now, or NULL. A parent's own answer comes first.
PERMISSION = ("(SELECT p.source FROM permissions p WHERE p.user_id = u.id AND (p.source='parent' OR p.school_id = u.school_id) "
              "ORDER BY p.source LIMIT 1)")


@contextmanager
def connect():
    """A transaction: commits on success and rolls back on error."""
    con = sqlite3.connect(config.DATA_DIR / "speakingmock.db", timeout=10, isolation_level="IMMEDIATE")
    try:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        with con:
            yield con
    finally:
        con.close()


def _run(sql: str, args: tuple = ()) -> int:
    with connect() as con:
        return con.execute(sql, args).rowcount


def init_schema() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with connect() as con:
        con.executescript(SCHEMA)
        present = [r["name"] for r in con.execute("PRAGMA table_info(users)")]
        for column, kind in {"birth_date": "TEXT", "goal": "REAL"}.items():
            if column not in present:  # databases made before this column existed
                con.execute(f"ALTER TABLE users ADD COLUMN {column} {kind}")
        if "score" not in [r["name"] for r in con.execute("PRAGMA table_info(practice)")]:
            con.execute("ALTER TABLE practice ADD COLUMN score INTEGER")


def init() -> None:
    init_schema()
    with connect() as con:
        # Grading runs in this process, so anything still "scoring" was cut off by a restart.
        cut_off = [r["id"] for r in con.execute("SELECT id FROM sessions WHERE status='scoring'")]
    for sid in cut_off:
        finish_scoring(sid, None, "Grading was interrupted. Please try again.")


def create_session(sid: str, user_id: int, created: float, state: dict) -> None:
    """Start a test. Only one can be open at a time, so any unfinished one is dropped."""
    with connect() as con:
        old = [r["id"] for r in con.execute("SELECT id FROM sessions WHERE user_id=? AND status='active'", (user_id,))]
        con.execute("DELETE FROM sessions WHERE user_id=? AND status='active'", (user_id,))
        con.execute("INSERT INTO sessions (id, user_id, created, status, state) VALUES (?,?,?,'active',?)",
                    (sid, user_id, created, json.dumps(state)))
    for other in old:
        _delete_audio(other)


def get_session(sid: str) -> dict | None:
    with connect() as con:
        row = con.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
    if row is None:
        return None
    session = dict(row)
    session["state"] = json.loads(session["state"])
    session["report"] = json.loads(session["report"]) if session["report"] else None
    return session


def save_state(sid: str, state: dict) -> None:
    _run("UPDATE sessions SET state=? WHERE id=?", (json.dumps(state), sid))


def begin_scoring(sid: str) -> str:
    """Claim the session for grading and charge one test. Returns "ok", "busy" or "no_tests"."""
    with connect() as con:
        con.execute("BEGIN IMMEDIATE")  # lock before reading, so two requests cannot both be charged
        row = con.execute("SELECT s.status, u.id, u.school_id FROM sessions s JOIN users u ON u.id = s.user_id "
                          "WHERE s.id=?", (sid,)).fetchone()
        if row is None or row["status"] not in ("active", "failed"):
            return "busy"
        # The student's own tests are used before the school's.
        if con.execute("UPDATE users SET tests_left=tests_left-1 WHERE id=? AND tests_left>0", (row["id"],)).rowcount:
            paid_by = "user"
        elif con.execute("UPDATE schools SET tests_left=tests_left-1 WHERE id=? AND tests_left>0",
                         (row["school_id"],)).rowcount:
            paid_by = f"school:{row['school_id']}"
        else:
            return "no_tests"
        con.execute("UPDATE sessions SET status='scoring', error=NULL, paid_by=? WHERE id=?", (paid_by, sid))
    return "ok"


def finish_scoring(sid: str, report: dict | None, error: str | None = None) -> None:
    """Save the result. A test that could not be graded is given back."""
    with connect() as con:
        if report:
            con.execute("UPDATE sessions SET status='done', report=?, error=NULL WHERE id=?", (json.dumps(report), sid))
            return
        row = con.execute("SELECT user_id, paid_by FROM sessions WHERE id=?", (sid,)).fetchone()
        if row and row["paid_by"] == "user":
            con.execute("UPDATE users SET tests_left=tests_left+1 WHERE id=?", (row["user_id"],))
        elif row and row["paid_by"]:
            con.execute("UPDATE schools SET tests_left=tests_left+1 WHERE id=?", (row["paid_by"].split(":")[1],))
        con.execute("UPDATE sessions SET status='failed', error=?, paid_by=NULL WHERE id=?", (error, sid))


def _summary(row: sqlite3.Row) -> dict:
    report = json.loads(row["report"]) if row["report"] else {}
    return {"id": row["id"], "created": row["created"], "status": row["status"], "mode": json.loads(row["state"])["mode"],
            "overall": report.get("overall"), "bands": {c["key"]: c["band"] for c in report.get("criteria", [])}}


def list_tests(user_id: int) -> list[dict]:
    with connect() as con:
        rows = con.execute("SELECT * FROM sessions WHERE user_id=? AND status<>'active' ORDER BY created DESC", (user_id,))
        return [_summary(r) for r in rows]


def list_students(school_id: int) -> list[dict]:
    with connect() as con:
        users = con.execute(f"SELECT id, name, email, birth_date, {PERMISSION} AS permission FROM users u "
                            "WHERE school_id=? AND role='student' ORDER BY name", (school_id,)).fetchall()
        return [{"id": u["id"], "name": u["name"], "email": u["email"], "birth_date": u["birth_date"],
                 "permission": u["permission"], "tests": [
            _summary(r) for r in con.execute(
                "SELECT * FROM sessions WHERE user_id=? AND status='done' ORDER BY created DESC", (u["id"],))]}
            for u in users]


def school_of_owner(sid: str) -> int | None:
    with connect() as con:
        row = con.execute("SELECT u.school_id FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.id=?", (sid,)).fetchone()
    return row["school_id"] if row else None


def add_answer(sid: str, step: dict, transcript: str, audio: bytes) -> None:
    question = step["text"]
    if "card" in step:
        card = step["card"]
        question = f"{card['topic']} You should say: {', '.join(card['points'])}, {card['final']}"
    path = audio_path(sid, step["seq"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(audio)
    _run("INSERT OR REPLACE INTO answers VALUES (?,?,?,?,?,?)",
         (sid, step["seq"], step["part"], step["kind"], question, transcript))


def get_answers(sid: str) -> list[dict]:
    with connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM answers WHERE session_id=? ORDER BY seq", (sid,))]


def audio_path(sid: str, seq: int) -> Path:
    return config.DATA_DIR / "recordings" / sid / f"{seq:02d}.wav"


def _delete_audio(sid: str) -> None:
    shutil.rmtree(config.DATA_DIR / "recordings" / sid, ignore_errors=True)


def delete_session(sid: str) -> None:
    _run("DELETE FROM sessions WHERE id=?", (sid,))
    _delete_audio(sid)


def delete_tests(user_id: int) -> bool:
    """Delete all of a student's tests. Returns False if one is still being graded, and keeps only that one."""
    with connect() as con:
        rows = con.execute("SELECT id, status FROM sessions WHERE user_id=?", (user_id,)).fetchall()
        con.execute("DELETE FROM practice WHERE user_id=?", (user_id,))
        con.execute("DELETE FROM phrases WHERE user_id=?", (user_id,))
    for row in rows:
        if row["status"] != "scoring":
            delete_session(row["id"])
    return all(row["status"] != "scoring" for row in rows)


def set_goal(user_id: int, goal: float | None) -> None:
    _run("UPDATE users SET goal=? WHERE id=?", (goal, user_id))


def add_practice(user_id: int, kind: str, now: float, score: int | None = None) -> None:
    _run("INSERT INTO practice (user_id, kind, created, score) VALUES (?,?,?,?)", (user_id, kind, now, score))


def best_scores(user_id: int) -> dict[str, int]:
    with connect() as con:
        return {r["kind"]: r["best"] for r in con.execute(
            "SELECT kind, MAX(score) AS best FROM practice WHERE user_id=? AND score IS NOT NULL GROUP BY kind", (user_id,))}


def active_times(user_id: int) -> list[float]:
    """When the student practised or finished a test."""
    with connect() as con:
        return [r["created"] for r in con.execute(
            "SELECT created FROM practice WHERE user_id=? UNION ALL "
            "SELECT created FROM sessions WHERE user_id=? AND status<>'active'", (user_id, user_id))]


def add_phrases(user_id: int, mistakes: list[dict], now: float, session_id: str | None = None) -> None:
    """Each mistake has a quote, a correction and an explanation. A correction the student already has is left alone."""
    with connect() as con:
        con.executemany("INSERT OR IGNORE INTO phrases (user_id, session_id, quote, better, why, due) VALUES (?,?,?,?,?,?)",
                        [(user_id, session_id, m["quote"], m["correction"], m["explanation"], now) for m in mistakes])


def collect_phrases(user_id: int, now: float) -> None:
    """Add the mistakes from graded tests."""
    with connect() as con:
        rows = con.execute("SELECT id, report FROM sessions WHERE user_id=? AND status='done' ORDER BY created DESC", (user_id,)).fetchall()
    for row in rows:
        add_phrases(user_id, json.loads(row["report"])["mistakes"], now, row["id"])


def list_phrases(user_id: int) -> list[dict]:
    with connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM phrases WHERE user_id=? ORDER BY due, id", (user_id,))]


def get_phrase(phrase_id: int, user_id: int) -> dict | None:
    with connect() as con:
        row = con.execute("SELECT * FROM phrases WHERE id=? AND user_id=?", (phrase_id, user_id)).fetchone()
    return dict(row) if row else None


def review_phrase(phrase_id: int, level: int, due: float) -> None:
    _run("UPDATE phrases SET level=?, due=? WHERE id=?", (level, due, phrase_id))


def delete_user(user_id: int) -> None:
    with connect() as con:
        sids = [r["id"] for r in con.execute("SELECT id FROM sessions WHERE user_id=?", (user_id,))]
        con.execute("DELETE FROM users WHERE id=?", (user_id,))
    for sid in sids:
        _delete_audio(sid)

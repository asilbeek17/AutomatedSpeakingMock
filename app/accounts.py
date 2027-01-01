"""Users, logins, schools and test allowances."""

import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from datetime import date

from . import storage

FREE_TESTS = 3
LOGIN_DAYS = 30
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no look-alike characters


class AccountError(Exception):
    """The message is safe to show to the user."""


def _hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024)


def _pack(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}:{_hash_password(password, salt).hex()}"


_DUMMY = _pack(secrets.token_hex(8))


def _matches(password: str, packed: str) -> bool:
    salt, digest = packed.split(":")
    return hmac.compare_digest(_hash_password(password, bytes.fromhex(salt)), bytes.fromhex(digest))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def is_adult(birth_date: str | None, today: date | None = None) -> bool:
    """An unknown birth date counts as under 18."""
    if not birth_date:
        return False
    born, today = date.fromisoformat(birth_date), today or date.today()
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day)) >= 18


def _check_birth_date(birth_date: date) -> None:
    if not 5 <= date.today().year - birth_date.year <= 110:
        raise AccountError("Please check your date of birth.")


def sign_up(email: str, name: str, birth_date: date, password: str) -> int:
    email, name = email.strip().lower(), name.strip()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise AccountError("Please enter a valid email address.")
    if not name:
        raise AccountError("Please enter your name.")
    _check_birth_date(birth_date)
    if len(password) < 8:
        raise AccountError("Your password needs at least 8 characters.")
    try:
        with storage.connect() as con:
            return con.execute("INSERT INTO users (email, name, password, tests_left, created, birth_date) VALUES (?,?,?,?,?,?)",
                               (email, name, _pack(password), FREE_TESTS, time.time(), birth_date.isoformat())).lastrowid
    except sqlite3.IntegrityError as e:
        raise AccountError("There is already an account with this email. Please log in.") from e


def check_password(email: str, password: str) -> int:
    with storage.connect() as con:
        row = con.execute("SELECT id, password FROM users WHERE email=?", (email.strip().lower(),)).fetchone()
    # Hash even when the email is unknown, so response time does not reveal who has an account.
    ok = _matches(password, row["password"] if row else _DUMMY)
    if not (row and ok):
        raise AccountError("The email or password is wrong.")
    return row["id"]


def create_login(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = time.time()
    with storage.connect() as con:
        con.execute("DELETE FROM logins WHERE expires < ?", (now,))
        con.execute("INSERT INTO logins VALUES (?,?,?)", (_token_hash(token), user_id, now + LOGIN_DAYS * 86400))
    return token


def end_login(token: str) -> None:
    with storage.connect() as con:
        con.execute("DELETE FROM logins WHERE token_hash=?", (_token_hash(token),))


def user_for_login(token: str) -> dict | None:
    with storage.connect() as con:
        row = con.execute(
            "SELECT u.id, u.email, u.name, u.role, u.tests_left, u.school_id, u.birth_date, u.goal, s.name AS school, "
            f"{storage.PERMISSION} AS permission, "
            "s.tests_left AS school_tests_left, s.join_code FROM logins l JOIN users u ON u.id = l.user_id "
            "LEFT JOIN schools s ON s.id = u.school_id WHERE l.token_hash=? AND l.expires > ?",
            (_token_hash(token), time.time())).fetchone()
    return dict(row) if row else None


def needs_permission(user: dict) -> bool:
    """True for a student under 18 with no valid permission from a parent or their school."""
    return not is_adult(user["birth_date"]) and not user["permission"]


def parent_link(user_id: int) -> str:
    """The same link every time, so one that was already sent keeps working."""
    with storage.connect() as con:
        con.execute("INSERT OR IGNORE INTO parent_links VALUES (?,?)", (secrets.token_urlsafe(24), user_id))
        return con.execute("SELECT token FROM parent_links WHERE user_id=?", (user_id,)).fetchone()["token"]


def student_for_link(token: str) -> dict | None:
    with storage.connect() as con:
        row = con.execute("SELECT u.id, u.name, EXISTS (SELECT 1 FROM permissions p WHERE p.user_id=u.id AND p.source='parent') "
                          "AS approved FROM parent_links l JOIN users u ON u.id=l.user_id WHERE l.token=?", (token,)).fetchone()
    return dict(row) if row else None


def give_parent_permission(user_id: int, name: str, relationship: str, language: str) -> None:
    if len(name.strip()) < 3:
        raise AccountError("Please enter your full name.")
    with storage.connect() as con:
        con.execute("INSERT OR REPLACE INTO permissions VALUES (?,'parent',NULL,?,?,?,?)",
                    (user_id, name.strip(), relationship, language, time.time()))


def withdraw_permission(user_id: int) -> None:
    """A parent's refusal also overrides what the school confirmed."""
    with storage.connect() as con:
        con.execute("DELETE FROM permissions WHERE user_id=?", (user_id,))


def confirm_school_permission(teacher: dict, student_id: int, confirmed: bool) -> None:
    with storage.connect() as con:
        if not con.execute("SELECT 1 FROM users WHERE id=? AND school_id=? AND role='student'",
                           (student_id, teacher["school_id"])).fetchone():
            raise AccountError("This student is not in your school.")
        if confirmed:
            con.execute("INSERT OR REPLACE INTO permissions VALUES (?,'school',?,?,NULL,NULL,?)",
                        (student_id, teacher["school_id"], teacher["email"], time.time()))
        else:
            con.execute("DELETE FROM permissions WHERE user_id=? AND source='school'", (student_id,))


def tests_available(user: dict) -> int:
    return user["tests_left"] + (user["school_tests_left"] or 0)


def join_school(user_id: int, code: str) -> None:
    with storage.connect() as con:
        school = con.execute("SELECT id FROM schools WHERE join_code=?", (code.strip().upper(),)).fetchone()
        if not school:
            raise AccountError("No school uses this code. Please check it with your teacher.")
        con.execute("UPDATE users SET school_id=? WHERE id=? AND role='student'", (school["id"], user_id))


def leave_school(user_id: int) -> None:
    with storage.connect() as con:
        con.execute("UPDATE users SET school_id=NULL WHERE id=? AND role='student'", (user_id,))


# Used by manage.py. There is deliberately no web page for these.

def create_school(name: str, tests: int) -> str:
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    with storage.connect() as con:
        con.execute("INSERT INTO schools (name, join_code, tests_left) VALUES (?,?,?)", (name, code, tests))
    return code


def _changed(sql: str, args: tuple, missing: str) -> None:
    with storage.connect() as con:
        if con.execute(sql, args).rowcount != 1:
            raise AccountError(missing)


def make_teacher(email: str, code: str) -> None:
    with storage.connect() as con:
        school = con.execute("SELECT id FROM schools WHERE join_code=?", (code.upper(),)).fetchone()
    if not school:
        raise AccountError("No school has that code.")
    _changed("UPDATE users SET role='teacher', school_id=? WHERE email=?", (school["id"], email.lower()),
             "No account has that email. The teacher must sign up first.")


def grant_user(email: str, tests: int) -> None:
    _changed("UPDATE users SET tests_left=tests_left+? WHERE email=?", (tests, email.lower()), "No account has that email.")


def grant_school(code: str, tests: int) -> None:
    _changed("UPDATE schools SET tests_left=tests_left+? WHERE join_code=?", (tests, code.upper()), "No school has that code.")


def set_birth_date(email: str, birth_date: date) -> None:
    _check_birth_date(birth_date)
    _changed("UPDATE users SET birth_date=? WHERE email=?", (birth_date.isoformat(), email.lower()), "No account has that email.")


def set_password(email: str, password: str) -> None:
    if len(password) < 8:
        raise AccountError("The password needs at least 8 characters.")
    _changed("UPDATE users SET password=? WHERE email=?", (_pack(password), email.lower()), "No account has that email.")
    with storage.connect() as con:
        con.execute("DELETE FROM logins WHERE user_id=(SELECT id FROM users WHERE email=?)", (email.lower(),))

"""Administration. Run with `python manage.py <command>`."""

import argparse
import csv
import getpass
import json
import sys
from datetime import date
from pathlib import Path

from app import accounts, clips, listening, practice, storage, voice


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("create-school", help="create a school and print its join code")
    p.add_argument("name")
    p.add_argument("--tests", type=int, default=0, help="tests shared by all its students")
    p = commands.add_parser("make-teacher", help="give an existing account access to a school's results")
    p.add_argument("email")
    p.add_argument("code")
    p = commands.add_parser("grant", help="add tests to an account")
    p.add_argument("email")
    p.add_argument("tests", type=int)
    p = commands.add_parser("grant-school", help="add tests to a school")
    p.add_argument("code")
    p.add_argument("tests", type=int)
    p = commands.add_parser("set-password", help="set a new password for an account")
    p.add_argument("email")
    p = commands.add_parser("set-birth-date", help="correct a date of birth, after checking a document")
    p.add_argument("email")
    p.add_argument("date", type=date.fromisoformat, help="YYYY-MM-DD")
    commands.add_parser("examiner-script", help="print every line the examiner must record, as CSV")
    p = commands.add_parser("make-voice", help="make a clip for every examiner line with the free voice")
    p.add_argument("out", type=Path, help="folder for the clips")
    p = commands.add_parser("cut-take", help="cut one long voice take into a clip for each scripted line")
    p.add_argument("audio", type=Path, help="16-bit mono WAV")
    p.add_argument("timings", type=Path, help="JSON list of characters with start_time and end_time")
    p.add_argument("out", type=Path, help="folder for the clips")
    commands.add_parser("time-words", help="prepare the recorded questions for practice, and measure when each word is said")
    args = parser.parse_args()

    storage.init_schema()
    try:
        if args.command == "create-school":
            print("Join code:", accounts.create_school(args.name, args.tests))
        elif args.command == "make-teacher":
            accounts.make_teacher(args.email, args.code)
        elif args.command == "grant":
            accounts.grant_user(args.email, args.tests)
        elif args.command == "grant-school":
            accounts.grant_school(args.code, args.tests)
        elif args.command == "set-password":
            accounts.set_password(args.email, getpass.getpass("New password: "))
        elif args.command == "set-birth-date":
            accounts.set_birth_date(args.email, args.date)
        elif args.command == "examiner-script":
            out = csv.writer(sys.stdout)
            out.writerow(["file name", "recorded", "line"])
            out.writerows([name + ".mp4", "yes" if clips.url(line) else "no", line] for name, line in clips.script())
        elif args.command == "make-voice":
            if not voice.available():
                sys.exit("The free voice is not installed. See README.md.")
            args.out.mkdir(parents=True, exist_ok=True)
            for name, line in clips.script():
                (args.out / f"{name}.wav").write_bytes(voice.speak(line))
        elif args.command == "cut-take":
            found = clips.cut_take(args.audio, json.loads(args.timings.read_text(encoding="utf-8")), args.out)
            left = [line for name, line in clips.script() if not any(args.out.glob(f"{name}.*"))]
            print(f"Cut {len(found)} lines. {len(left)} of {len(clips.script())} lines have no clip in {args.out} yet.")
        elif args.command == "time-words":
            if not listening.available():
                sys.exit("The free speech analysis is not installed. See README.md.")
            cut, timed = clips.time_words({q["text"]: q["line"] for q in practice.QUESTIONS.values()})
            print(f"Measured the words of {timed} questions, and took the reaction off {cut} of them.")
    except accounts.AccountError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()

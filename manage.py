"""Administration. Run with `python manage.py <command>`."""

import argparse
import csv
import getpass
import sys
from datetime import date

from app import accounts, clips, storage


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
    except accounts.AccountError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()

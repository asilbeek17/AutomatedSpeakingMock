# SpeakingMock

An English speaking mock test with an AI examiner. It has accounts with 3 free tests,
schools with a teacher page, recording, grading and a report. Payments are not built yet.

## Run

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env      # add the Azure Speech key and region
ant auth login            # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
.venv/bin/python main.py
```

Open http://localhost:8000 in Google Chrome. Run the tests with `.venv/bin/python -m pytest`.

## How it works

| File | Job |
|---|---|
| `app/exam.py` | Exam order and timing |
| `app/questions.py` | Original question bank |
| `app/llm.py`, `app/rubric.py` | Part 3 follow-ups and grading with Claude |
| `app/speech.py` | Pauses, and transcript and pronunciation from Azure Speech |
| `app/grading.py` | Builds the report |
| `app/accounts.py` | Users, logins, schools and test allowances |
| `app/clips.py` | Recorded examiner clips |
| `evals/` | Compares our bands with known bands |
| `static/` | The exam room |

Recordings and reports are stored in `data/`, which is not committed.

## Administration

```bash
.venv/bin/python manage.py create-school "School name" --tests 50   # prints the join code
.venv/bin/python manage.py make-teacher teacher@example.com CODE    # the teacher signs up first
.venv/bin/python manage.py grant student@example.com 5
```

A test is charged when grading starts and given back if grading fails.

## Examiner clips

`docs/examiner-script.csv` lists every scripted line with its file name. Put each recording in `media/examiner/` under
that name (`.mp4`, `.webm`, `.m4a` or `.mp3`), plus a silent looping `idle.mp4` of the examiner listening. Lines without
a recording use the computer voice. When a Part 3 question has a recording, it is asked as written and Claude does not
write a follow-up. Changing the wording of a line changes its file name, so recreate the script after editing questions:
`.venv/bin/python manage.py examiner-script > docs/examiner-script.csv`

## Checking the bands

`.venv/bin/python -m evals.run --repeat 3` grades the samples in `evals/synthetic.json`, which only checks that the grader
is sensible and consistent. To measure accuracy, make a file in the same format from tests graded by qualified examiners.
This calls Claude and costs money.

## Before real students use it

- Compare the bands with qualified examiners' bands on the same recordings.
- Confirm how the Speaking average is rounded. It is currently rounded down to a half band (`overall_band`).
- Add HTTPS (and set `COOKIE_SECURE=1`), email verification, password reset by email, payments, a retention period for recordings and verified parental consent for minors.
- The live transcript uses Chrome's speech recognition, which sends audio to Google. List it in the privacy policy with
  Azure and Anthropic.

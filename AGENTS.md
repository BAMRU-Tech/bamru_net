# Notes for coding agents

BAMRU.net runs a volunteer search and rescue team. It pages members by text, email, and phone notification at any
hour. A false page wakes volunteers and costs the team's trust, so these rules come first.

## Off limits unless a maintainer names the task

Don't change, run, or automate anything on the paging path, even in a small or test-only way:

- messages and pages: `main/models/message.py`, `main/views/message_views.py`, their tests in
  `main/tests/test_message.py`, and the message parts of `main/serializers.py` and `main/views/api_views.py`;
- callouts: operation events, `main/views/desk_views.py`, `main/views/remote_views.py`, `main/signals.py`, and the
  callout parts of the API;
- RSVP links, and the Twilio and Mailgun webhooks;
- push messages and outgoing webhooks: `main/lib/push.py`, `main/lib/webhook.py`;
- background tasks: `main/tasks.py`;
- the duty officer (DO) schedule and its Google group: `main/views/do_views.py`, `main/lib/groups.py`, the shift
  lookup (`DoAvailable` in `main/models/member.py`), and marking anyone AHC;
- the tests of the paging path, listed below;
- the test guard and CI's checks: `bamru_net/test_runner.py`, `main/tests/test_safety.py`,
  `scripts/check_test_changes.py`, `main/tests/gate_canary.py` and `.circleci/config.yml`.

`.claude/settings.json` makes Claude Code ask a person before it edits the paging files or their tests, and blocks
it from editing the test guard and CI's checks.

## Never

- Deploy, or use staging or production: both send real pages.
- Send a page, a text, or an email to anyone, from any environment.
- Use real keys or a copy of the production database, or read `.env`. Tests make their own database, and
  screenshots use made-up data.
- Merge a pull request, mark one ready for review, request reviewers, or @-mention anyone.

## Setup and tests

1. With Python 3.13, make the environment in `.venv`: `python3.13 -m venv .venv`, then
   `.venv/bin/pip install -r requirements/test.txt`.
2. Copy `dot_env.sample` to `.env`. It uses SQLite, and writes email and SMS to files.
3. Run `.venv/bin/python manage.py test main`, which takes about three minutes. Whatever `.env` holds, the test
   runner (`bamru_net/test_runner.py`) blanks every sending key, keeps texts and emails on this machine, and refuses
   connections to other machines, so no test can send.

`.claude/settings.json` lets Claude Code run the checks without asking, written exactly as here: the tests,
`.venv/bin/python manage.py makemigrations --check --dry-run` and `.venv/bin/python scripts/check_test_changes.py`.

While working, run the test file nearest your change, such as
`.venv/bin/python manage.py test main.tests.test_cert`. Run the whole suite before opening a pull request.

CI runs the same suite on Postgres, once for BAMRU and once for Malibu. It fails a model change that has no
migration, and lists the changed lines that no test runs.

## Tests of the paging path

These tests are the safety net for any change a maintainer asks for on the paging path. They run the site's own
code up to a stand-in for Twilio, Mailgun, and the push service, so they send nothing.

| File in `main/tests/` | What it tests |
|---|---|
| `test_page_send.py` | What posting a page stores and queues, and what the worker sends |
| `test_page_replies.py` | Answers by link and by text; Twilio's and Mailgun's receipts |
| `test_page_jobs.py` | Cert notices, patrol emails, meeting sign-in, archiving callouts |
| `test_page_libraries.py` | Twilio's and Anymail's libraries, up to a fake network |
| `test_page_form.py` | Who the Page form lists for each kind of page |
| `test_callout_notices.py` | Who a callout alerts; outgoing webhooks |
| `test_do_pages.py` | The DO schedule and the DO list |
| `test_paging_access.py` | Who may open and save each paging route |
| `test_paging_bad_input.py` | Bad input gives no server error and pages no one |

`main/tests/paging.py` holds what they share. When a maintainer names a task on the paging path:

- Run these files before and after the change. A change in what a page does comes with a test here.
- Keep each test's check that nothing went out. Don't loosen one to make a change pass.
- A `KNOWN_FAULTS` row, or a test commented out under a `TODO`, names a fault in the site. The pull request that
  fixes the fault removes the row or turns the test on.

## Tests in general

- A test checks what the site should do. Don't write a test that passes while a fault is there and fails once
  someone fixes it.
- A good test that fails on a fault you are not fixing stays in its file, commented out, under a `TODO` that names
  the fault.
- Each test costs run time. Don't add one that checks what another already checks.

## Packages

To add or change a package, edit `requirements/prod.in` or `requirements/test-only.in` and run
`scripts/compile_requirements.sh`, as the README describes. Don't edit the generated `.txt` files by hand. A bump to
Twilio, Anymail, or anything they need is on the paging path.

## Multiple teams run this code

BAMRU, Malibu, and other teams each run it with their own settings. A change must work for all of them:

- A team's own choice is a setting or a site preference, and its default changes nothing for the other teams.
- A new environment name is optional.
- No team's name, statuses, roles, or addresses are written into the code or the tests.
- The description says what the other teams need to do, which is usually nothing.

## Pull requests

- One thing per pull request. A bug found on the way gets its own issue or pull request.
- Open drafts only, with no reviewers and no mentions.
- Start the description with the effect and a link to the affected page on https://bamru.net, then give one line on
  why, then say how it was tested. Keep it short, without code terms or history.
- A change in behaviour comes with tests. A new test fails without the change.
- Removing, renaming, or skipping an existing test, or changing a saved copy in `main/tests/snapshots/`, needs a line
  in a commit message: `Test-Change: <test or file> -- <reason>`. CI fails without it and names the lines to add.
- A fault found on the way is reported, and fixed in its own pull request.
- A visible change needs before and after screenshots, with made-up data: the repository is public.
- A model change includes its migration.
- If a roster export changes on purpose, rewrite its saved copy in `main/tests/snapshots/` with
  `UPDATE_SNAPSHOTS=1 .venv/bin/python manage.py test main.tests.test_roster_exports`, and say why.

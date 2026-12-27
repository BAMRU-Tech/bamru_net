# BAMRU.net

## Running the tests

1. Install the requirements, with Python 3.13: `pip install -r requirements/test.txt`.
2. Copy `dot_env.sample` to `.env`. Its settings use SQLite, so no database server is needed.
3. Run `python manage.py test main`. Whatever `.env` holds, no test can send a message or connect to another
   machine: the test runner (`bamru_net/test_runner.py`) blanks every key first, so the few tests that need
   real keys are skipped. Twilio's test credentials are kept, and the one test that uses them runs when they
   are set.
4. The browser tests (`main/tests/test_browser.py`) use Chrome if the machine has it, or the browser that
   `playwright install chromium` installs. Without a browser or the internet, the test run skips them.

## Adding or changing a package

1. Edit `requirements/prod.in` (what the site uses) or `requirements/test-only.in` (what only the tests use). List
   the package by name, without a version.
2. Run `pip install pip-tools==7.7.0`, then `scripts/compile_requirements.sh`, with Python 3.13. The script rewrites
   `prod.txt` and `test-only.txt`, which pin every version. It leaves the existing pins alone.
3. Commit the `.in` file and the `.txt` file that changed. CI fails when they disagree.

`requirements/test.txt` installs `prod.txt` and then `test-only.txt`, so it never changes.

To move one package to a newer version, run `pip-compile --upgrade-package <name>` with the same options as the
script, from the `requirements` folder.

## Another team's rules

The activity reports' rules that differ from team to team, such as the hours that make a day attended or the
titles of test events, are set in `ACTIVITY_REPORTS` in `bamru_net/settings.py`: set only the keys to change.
Each key is listed, with its default, in `main/lib/report_settings.py`. A key or value the reports cannot use is
named in a warning at start-up (`main.W001`) and keeps its default, while the team's other keys apply. How the reports are built, and the
rule, setting and tests behind each figure, are in [docs/activity-reports.md](docs/activity-reports.md).

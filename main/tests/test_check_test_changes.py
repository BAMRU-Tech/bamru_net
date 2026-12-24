import contextlib
import io
import os
import subprocess
import tempfile
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from scripts import check_test_changes

TEST_FILE = 'main/tests/test_roster.py'
SNAPSHOT = 'main/tests/snapshots/roster.csv'
TWO_TESTS = '''
import unittest

class RosterTests(unittest.TestCase):
    def test_names(self):
        pass

    def test_phones(self):
        pass
'''


class CheckTestChangesTests(SimpleTestCase):
    """Each test makes commits on a branch of a small repository and checks them against its main."""

    def setUp(self):
        # A hook tells the git it runs which repository to use (GIT_DIR and the like). These tests use their own.
        own = {name: value for name, value in os.environ.items() if not name.startswith('GIT_')}
        self.enterContext(mock.patch.dict(os.environ, own, clear=True))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        self.git('init', '--quiet', '--initial-branch=main')
        self.commit({TEST_FILE: TWO_TESTS, SNAPSHOT: 'Name\n'}, 'Start')
        self.git('checkout', '--quiet', '-b', 'branch')

    def git(self, *args):
        subprocess.run(
            ['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com', '-c', 'commit.gpgsign=false',
             '-c', 'core.hooksPath=/dev/null', *args],
            cwd=self.repo, check=True, capture_output=True)

    def commit(self, files, message):
        """Write each file, or delete it when its content is None, and commit."""
        for path, content in files.items():
            if content is None:
                (self.repo / path).unlink()
            else:
                (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
                (self.repo / path).write_text(content)
        self.git('add', '--all')
        self.git('commit', '--quiet', '--message', message)

    def check(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exit_code = check_test_changes.main('main', str(self.repo))
        return exit_code, output.getvalue()

    def assert_needs_trailer(self, name):
        exit_code, output = self.check()
        self.assertEqual(exit_code, 1, output)
        self.assertIn(f'Test-Change: {name} -- <reason>', output)

    def test_adding_tests_passes(self):
        self.commit({TEST_FILE: TWO_TESTS + '    def test_emails(self):\n        pass\n',
                     'main/tests/test_new.py': TWO_TESTS,
                     'main/tests/snapshots/new.csv': 'Name\n'}, 'Add tests')
        self.assertEqual(self.check()[0], 0)

    def test_deleting_a_test_needs_a_trailer(self):
        self.commit({TEST_FILE: TWO_TESTS.replace('    def test_phones(self):\n        pass\n', '')}, 'Delete')
        self.assert_needs_trailer('main.tests.test_roster.RosterTests.test_phones')

    def test_renaming_a_test_needs_a_trailer_for_the_old_name(self):
        self.commit({TEST_FILE: TWO_TESTS.replace('test_phones', 'test_phone_numbers')}, 'Rename')
        self.assert_needs_trailer('main.tests.test_roster.RosterTests.test_phones')

    def test_deleting_a_test_file_needs_a_trailer(self):
        self.commit({TEST_FILE: None}, 'Delete the file')
        self.assert_needs_trailer(TEST_FILE)

    def test_a_skip_on_a_test_needs_a_trailer(self):
        self.commit({TEST_FILE: TWO_TESTS.replace(
            '    def test_phones', "    @unittest.skip('slow')\n    def test_phones")}, 'Skip')
        self.assert_needs_trailer('main.tests.test_roster.RosterTests.test_phones')

    def test_a_skip_inside_a_test_needs_a_trailer(self):
        self.commit({TEST_FILE: TWO_TESTS.replace(
            '        pass\n\n', "        self.skipTest('slow')\n\n")}, 'Skip')
        self.assert_needs_trailer('main.tests.test_roster.RosterTests.test_names')

    def test_a_skip_in_set_up_needs_a_trailer_for_each_of_the_classs_tests(self):
        self.commit({TEST_FILE: TWO_TESTS.replace(
            '    def test_names', "    def setUp(self):\n        self.skipTest('slow')\n\n    def test_names")}, 'Skip')
        self.assert_needs_trailer('main.tests.test_roster.RosterTests.test_names')
        self.assert_needs_trailer('main.tests.test_roster.RosterTests.test_phones')

    def test_a_variable_named_skip_is_no_skip(self):
        self.commit({TEST_FILE: TWO_TESTS.replace('        pass\n\n', '        skip = 1\n\n')}, 'Name')
        self.assertEqual(self.check()[0], 0)

    def test_a_changed_skip_needs_a_trailer(self):
        skipped = TWO_TESTS.replace('    def test_phones', "    @unittest.skipUnless(PHONES, 'no phones')\n    def test_phones")
        self.commit({TEST_FILE: skipped}, 'Skip\n\nTest-Change: main.tests.test_roster.RosterTests.test_phones -- no phones\n')
        self.git('checkout', '--quiet', 'main')
        self.git('merge', '--quiet', 'branch')
        self.git('checkout', '--quiet', 'branch')
        self.commit({TEST_FILE: skipped.replace("skipUnless(PHONES, 'no phones')", "skip('slow')")}, 'Always skip')
        self.assert_needs_trailer('main.tests.test_roster.RosterTests.test_phones')

    def test_a_class_that_inherits_its_tests_is_checked_as_the_one_that_has_them(self):
        inherited = TWO_TESTS + '\nclass OtherRosterTests(RosterTests):\n    pass\n'
        self.commit({TEST_FILE: inherited}, 'Add')
        self.git('checkout', '--quiet', 'main')
        self.git('merge', '--quiet', 'branch')
        self.git('checkout', '--quiet', 'branch')
        self.commit({TEST_FILE: inherited.replace('class Other', "@unittest.skip('slow')\nclass Other")}, 'Skip')
        self.assert_needs_trailer('main.tests.test_roster.OtherRosterTests.test_names')
        self.commit({TEST_FILE: TWO_TESTS}, 'Delete')
        self.assert_needs_trailer('main.tests.test_roster.OtherRosterTests.test_phones')

    def test_a_skip_at_the_top_of_a_file_needs_a_trailer_for_each_of_its_tests(self):
        self.commit({TEST_FILE: TWO_TESTS.replace('class', "raise unittest.SkipTest('slow')\n\nclass")}, 'Skip')
        self.assert_needs_trailer('main.tests.test_roster.RosterTests.test_names')

    def test_a_skip_on_a_class_needs_a_trailer_for_each_of_its_tests(self):
        self.commit({TEST_FILE: TWO_TESTS.replace('class', '@unittest.expectedFailure\nclass')}, 'Skip')
        self.assert_needs_trailer('main.tests.test_roster.RosterTests.test_names')
        self.assert_needs_trailer('main.tests.test_roster.RosterTests.test_phones')

    def test_changing_or_deleting_a_snapshot_needs_a_trailer(self):
        self.commit({SNAPSHOT: 'Name,Phone\n'}, 'Change the snapshot')
        self.assert_needs_trailer(SNAPSHOT)
        self.commit({SNAPSHOT: None}, 'Delete the snapshot')
        self.assert_needs_trailer(SNAPSHOT)

    def test_a_trailer_on_any_commit_of_the_branch_allows_the_change(self):
        self.commit({TEST_FILE: TWO_TESTS.replace('test_phones', 'test_phone_numbers')}, 'Rename')
        self.commit({SNAPSHOT: 'Name,Phone\n'}, (
            'Change the snapshot\n\n'
            'Test-Change: main.tests.test_roster.RosterTests.test_phones -- renamed, same checks\n'
            f'Test-Change: {SNAPSHOT} -- the roster gained a phone column\n'))
        self.assertEqual(self.check()[0], 0)

    def test_a_trailer_names_one_change_only(self):
        self.commit({TEST_FILE: None, SNAPSHOT: 'Name,Phone\n'},
                    f'Delete\n\nTest-Change: {SNAPSHOT} -- the roster gained a phone column\n')
        exit_code, output = self.check()
        self.assertEqual(exit_code, 1)
        self.assertIn(f'Test-Change: {TEST_FILE} -- <reason>', output)
        self.assertNotIn(f'Test-Change: {SNAPSHOT}', output)

    def test_a_trailer_needs_a_real_reason(self):
        self.commit({TEST_FILE: None}, f'Delete\n\nTest-Change: {TEST_FILE} -- <reason>\n')
        self.assert_needs_trailer(TEST_FILE)

    def test_tests_added_on_the_branch_are_free_to_change(self):
        new_file = 'main/tests/test_new.py'
        self.commit({new_file: TWO_TESTS}, 'Add')
        self.commit({new_file: TWO_TESTS.replace(
            '    def test_phones', "    @unittest.skip('later')\n    def test_calls")}, 'Rename and skip')
        self.commit({new_file: None}, 'Delete')
        self.assertEqual(self.check()[0], 0)

    def test_the_check_fails_when_it_cannot_compare(self):
        self.git('branch', '--quiet', '-D', 'main')
        with self.assertRaisesMessage(SystemExit, 'The test-change check could not run'):
            self.check()

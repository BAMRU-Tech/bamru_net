"""A test that always fails, so that every CI run proves a failing test fails the build.

CI runs it by name and expects it to fail. `manage.py test` only finds files named test*.py,
so the normal suite never runs it.
"""
from django.test import SimpleTestCase


class GateCanary(SimpleTestCase):
    def test_fails_on_purpose(self):
        self.fail('Expected: CI checks that this test fails.')

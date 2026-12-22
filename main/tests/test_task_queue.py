import os
import subprocess
import sys

from django.conf import settings
from django.test import SimpleTestCase
from django_q.conf import Conf


class TaskQueueNameTestCase(SimpleTestCase):
    """A site queues its tasks under its Q_CLUSTER_NAME, and under the shared default name without one."""

    def queue_name(self, q_cluster_name):
        shell = subprocess.run(
            [sys.executable, 'manage.py', 'shell', '-c', 'from django_q.conf import Conf; print(Conf.CLUSTER_NAME)'],
            cwd=settings.BASE_DIR, env={**os.environ, 'Q_CLUSTER_NAME': q_cluster_name},
            capture_output=True, text=True, check=True)
        return shell.stdout.split()[-1]

    def test_a_named_site_has_its_own_queue(self):
        self.assertEqual(self.queue_name('staging'), 'staging')

    def test_a_site_without_a_name_uses_the_default_queue(self):
        self.assertEqual(self.queue_name(''), Conf.PREFIX)

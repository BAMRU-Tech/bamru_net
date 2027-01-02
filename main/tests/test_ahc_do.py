from datetime import timedelta
from unittest.mock import patch

from django.utils import timezone
from model_mommy import mommy
from rest_framework.test import APITestCase

from main.models import Event, Member, MemberStatusType, Participant
from main.tasks import set_do


class AhcBecomesDoTestCase(APITestCase):
    """Ticking someone AHC makes them DO on an event that is on or ended
    within the site's ahc_do_days, and not on an older one."""
    def setUp(self):
        self.client.force_login(mommy.make(Member, status=MemberStatusType.objects.get(short='TM')))
        self.ahc = mommy.make(Member, status=MemberStatusType.objects.get(short='FM'))

    def period(self, ended_days_ago):
        finish = timezone.now() - timedelta(days=ended_days_ago)
        return mommy.make(Event, start_at=finish - timedelta(hours=8), finish_at=finish).period_set.first()

    def testAhcOnRecentEventBecomesDo(self):
        with patch('main.serializers.async_task') as task:
            response = self.client.post('/api/participants/', {'period': self.period(89).id, 'member': self.ahc.id,
                                                               'ahc': True}, format='json')
        self.assertEqual(response.status_code, 201)
        task.assert_called_once_with(set_do, self.ahc.pk, True)

    def testAhcOnOldEventDoesNot(self):
        with patch('main.serializers.async_task') as task:
            response = self.client.post('/api/participants/', {'period': self.period(91).id, 'member': self.ahc.id,
                                                               'ahc': True}, format='json')
        self.assertEqual(response.status_code, 201)
        task.assert_not_called()

    def testTickingAhcLaterOnOldEventDoesNot(self):
        entry = mommy.make(Participant, period=self.period(91), member=self.ahc, ahc=False)
        with patch('main.serializers.async_task') as task:
            response = self.client.patch('/api/participants/{}/'.format(entry.id), {'ahc': True}, format='json')
        self.assertEqual(response.status_code, 200)
        task.assert_not_called()

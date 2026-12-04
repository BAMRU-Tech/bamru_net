from django.test import TestCase

from main.models import MemberStatusType


class MemberStatusTypeTestCase(TestCase):
    def test_the_migrated_flags_hold_the_status_lists_they_replace(self):
        # BAMRU's lists on Member before the status table (6192ea1): CURRENT_MEMBERS, AVAILABLE_MEMBERS, PRO_MEMBERS,
        # DO_SHIFT_MEMBERS, GUESTS and NO_CONTACT. Paging, DO shifts and the reports choose people by these flags.
        flags = ('is_current', 'is_available', 'is_pro_eligible', 'is_do_eligible', 'is_guest', 'is_no_contact')
        held = {flag: set(MemberStatusType.objects.filter(**{flag: True}).values_list('short', flat=True))
                for flag in flags}
        self.assertEqual(held, {
            'is_current': {'TM', 'FM', 'T', 'R', 'S', 'A'},
            'is_available': {'TM', 'FM', 'T', 'S'},
            'is_pro_eligible': {'TM', 'FM', 'T', 'S'},
            'is_do_eligible': {'TM', 'FM', 'T', 'S'},
            'is_guest': {'G', 'GA', 'GN'},
            'is_no_contact': {'MN', 'GN'},
        })

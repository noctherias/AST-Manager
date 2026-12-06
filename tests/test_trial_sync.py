import unittest
from unittest.mock import Mock

from ast_app.central_sync import CentralSyncClient, CentralSyncError
from ast_app.trial_sync import TrialState, validate_row


def entry(revision, minutes=510):
    return dict(person="TEST-001", day="2026-11-30", minutes=minutes, revision=revision)


class TrialSyncTests(unittest.TestCase):
    def test_changes_keep_one_versioned_record_per_day(self):
        state = TrialState()
        self.assertEqual(state.apply_page(dict(changes=[entry(1)], more=True)), (True, True))
        self.assertEqual(state.apply_page(dict(changes=[entry(2, 480)], more=False)), (True, False))
        self.assertEqual(state.days, {("TEST-001", "2026-11-30"): (480, 2)})
        self.assertEqual(state.cursor, 2)

    def test_gap_or_invalid_record_does_not_advance_cursor(self):
        state = TrialState()
        with self.assertRaises(CentralSyncError):
            state.apply_page(dict(changes=[entry(1), entry(3)], more=False))
        self.assertEqual(state.days, {})
        self.assertEqual(state.cursor, 0)
        for field, value in (("person", "real-person"), ("minutes", True), ("day", "2026-11-31")):
            with self.assertRaises(CentralSyncError):
                validate_row({**entry(1), field: value})

    def test_retry_preserves_command_and_operation_identifier(self):
        client = CentralSyncClient("https://example.ch")
        client.request = Mock(return_value=entry(3))
        command = TrialState.command("TEST-001", "2026-11-30", 510, 2)
        client.trial_save("token", command)
        client.trial_save("token", command)
        first, second = client.request.call_args_list
        self.assertEqual(first, second)
        self.assertEqual(first.kwargs["login"]["expected_revision"], 2)
        self.assertRegex(first.kwargs["login"]["operation"], "^[0-9a-f]{32}$")

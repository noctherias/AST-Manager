import unittest
from unittest.mock import Mock, call

from ast_app.central_sync import CentralSyncClient, CentralSyncError, NoRedirect


class CentralSyncTests(unittest.TestCase):
    def test_requires_https_without_credentials(self):
        for address in ("http://example.ch", "https://user:pw@example.ch",
                        "https://example.ch/?redirect=1", ""):
            with self.subTest(address=address), self.assertRaises(CentralSyncError):
                CentralSyncClient(address)

    def test_check_only_authenticates_reads_status_and_revokes_session(self):
        client = CentralSyncClient("https://example.ch/")
        token = "a" * 64
        status = {"protocol": 1, "schema": 1, "initialized": False}
        client.request = Mock(side_effect=[{"token": token}, status, {"ok": True}])
        self.assertEqual(client.check_connection("a@example.ch", "test-password"), status)
        self.assertEqual(client.request.call_args_list, [
            call("login", login={"email": "a@example.ch", "password": "test-password"}, post=True),
            call("status", token=token),
            call("logout", token=token, post=True),
        ])
        self.assertTrue(any(isinstance(handler, NoRedirect) for handler in client.opener.handlers))

    def test_rejects_legacy_endpoint_and_revokes_session(self):
        client = CentralSyncClient("https://example.ch")
        client.request = Mock(side_effect=[{"token": "b" * 64}, {"schema": 1, "tables": {}}, {}])
        with self.assertRaisesRegex(CentralSyncError, "inkompatible"):
            client.check_connection("a@example.ch", "test-password")
        client.request.assert_called_with("logout", token="b" * 64, post=True)

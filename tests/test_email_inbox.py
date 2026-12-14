from __future__ import annotations

import unittest
from unittest.mock import patch

from core.email_connector import EmailConnector


class _Settings:
    def __init__(self, cfg):
        self.cfg = cfg

    def get(self, key):
        return self.cfg if key.startswith("imap.") else None


class _Imap:
    def __init__(self, *args, **kwargs):
        self.kwargs = kwargs
        self.selected = None
        self.fetches = []

    def login(self, *_):
        return "OK", []

    def select(self, mailbox, readonly=False):
        self.selected = (mailbox, readonly)
        return "OK", [b"2"]

    def uid(self, action, *args):
        if action == "search":
            return "OK", [b"1 2"]
        if action == "fetch":
            uid, _fields = args
            self.fetches.append(uid)
            header = (
                b"From: sender@example.com\r\nTo: user@example.com\r\n"
                b"Subject: Important update\r\nDate: Thu, 11 Dec 2026 12:00:00 +0000\r\n"
                b"Message-ID: <message@example.com>\r\n"
            )
            body = b"Your report is ready for review."
            meta = b"2 (UID 2 FLAGS () BODY[HEADER.FIELDS] {100})"
            return "OK", [(meta, header), (b"BODY[TEXT]<0> {40}", body)]
        raise AssertionError(action)

    def logout(self):
        return "BYE", []


class EmailInboxTests(unittest.TestCase):
    def _connector(self, config=None):
        return EmailConnector(None, _Settings(config), None, None)

    def test_returns_none_when_imap_is_not_configured(self):
        self.assertIsNone(self._connector().list_inbox("user@example.com"))

    def test_lists_recent_mail_read_only_with_bounded_preview(self):
        fake = _Imap()
        connector = self._connector({"host": "mail.example.com", "port": 993, "username": "user",
                                     "password": "secret", "use_ssl": True})
        with patch("core.email_connector.imaplib.IMAP4_SSL", return_value=fake):
            rows = connector.list_inbox("user@example.com", limit=1)
        self.assertEqual(fake.selected, ("INBOX", True))
        self.assertEqual(fake.fetches, [b"2"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["subject"], "Important update")
        self.assertEqual(rows[0]["sender"], "sender@example.com")
        self.assertEqual(rows[0]["snippet"], "Your report is ready for review.")
        self.assertTrue(rows[0]["unread"])


if __name__ == "__main__":
    unittest.main()

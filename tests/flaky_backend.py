"""An in-memory email backend that can simulate SMTP failures (tests only)."""

import smtplib

from django.core.mail.backends.locmem import EmailBackend


class FlakyBackend(EmailBackend):
    transient_failures = 0  # the next N sends raise SMTPServerDisconnected
    refused: set[str] = set()  # these recipients get a permanent 550
    opened = 0

    def open(self):
        FlakyBackend.opened += 1
        return True

    def send_messages(self, messages):
        for message in messages:
            if message.to[0] in FlakyBackend.refused:
                raise smtplib.SMTPRecipientsRefused({message.to[0]: (550, b"5.1.1 no such user")})
            if FlakyBackend.transient_failures > 0:
                FlakyBackend.transient_failures -= 1
                raise smtplib.SMTPServerDisconnected("connection unexpectedly closed")
        return super().send_messages(messages)

    @classmethod
    def reset(cls):
        cls.transient_failures = 0
        cls.refused = set()
        cls.opened = 0

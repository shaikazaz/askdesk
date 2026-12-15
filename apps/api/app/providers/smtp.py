"""Real email sender over SMTP: Mailpit in development, Gmail (app password) in production."""

import asyncio
import smtplib
import ssl
from email.message import EmailMessage as MimeMessage

from app.core.config import Settings
from app.providers.base import EmailMessage


class SmtpEmailSender:
    def __init__(self, settings: Settings, timeout: float = 15.0) -> None:
        self._s = settings
        self._timeout = timeout

    def build(self, message: EmailMessage) -> MimeMessage:
        mime = MimeMessage()
        mime["From"] = self._s.EMAIL_FROM
        mime["To"] = message.to
        mime["Subject"] = message.subject
        mime.set_content(message.text)
        return mime

    def send_sync(self, message: EmailMessage) -> None:
        s = self._s
        with smtplib.SMTP(s.SMTP_HOST, s.SMTP_PORT, timeout=self._timeout) as smtp:
            if s.SMTP_STARTTLS:
                smtp.starttls(context=ssl.create_default_context())
                if s.SMTP_USER and s.SMTP_PASSWORD:
                    smtp.login(s.SMTP_USER, s.SMTP_PASSWORD.get_secret_value())
            smtp.send_message(self.build(message))

    async def send(self, message: EmailMessage) -> None:
        await asyncio.to_thread(self.send_sync, message)

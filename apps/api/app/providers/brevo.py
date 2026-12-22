"""Real email sender over Brevo's HTTPS API (DECISIONS D79), as in the owner's QueueGate.

EMAIL_FROM must be an address verified in Brevo. Use a personal Gmail: a college address is
refused by the receiving server because of the college's own DMARC policy.
"""

from email.utils import parseaddr

import httpx

from app.core.config import Settings
from app.providers.base import EmailMessage

# Names that can never be a real mailbox (RFC 2606, 6761, 6762): Brevo would only bounce
# them, and that costs the free daily quota and the sender's reputation.
_TEST_TOP_LEVEL = {"test", "example", "localhost", "invalid", "local"}
_TEST_DOMAINS = ("example.com", "example.net", "example.org", "example.edu")


class EmailNotSentError(OSError):
    """Brevo can't take it right now. An OSError, so the `email.send` task tries again."""


class EmailRefusedError(RuntimeError):
    """Trying again can't help: a wrong key, an unverified sender or a test address."""


def is_test_address(address: str) -> bool:
    domain = address.rpartition("@")[2].lower().rstrip(".")
    if domain.rpartition(".")[2] in _TEST_TOP_LEVEL:
        return True
    return any(domain == d or domain.endswith("." + d) for d in _TEST_DOMAINS)


class BrevoEmailSender:
    URL = "https://api.brevo.com/v3/smtp/email"

    def __init__(
        self,
        settings: Settings,
        timeout: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,  # tests pass a mock transport
    ) -> None:
        self._s = settings
        self._timeout = timeout
        self._transport = transport

    async def send(self, message: EmailMessage) -> None:
        if is_test_address(message.to):
            raise EmailRefusedError("a test address is never sent to Brevo")
        key = self._s.BREVO_API_KEY.get_secret_value() if self._s.BREVO_API_KEY else ""
        if not key:
            raise EmailRefusedError("BREVO_API_KEY is empty")
        name, address = parseaddr(self._s.EMAIL_FROM)
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport
            ) as client:
                answer = await client.post(
                    self.URL,
                    headers={"api-key": key, "accept": "application/json"},
                    json={
                        "sender": {"email": address, "name": name or "AskDesk"},
                        "to": [{"email": message.to}],
                        "subject": message.subject,
                        "textContent": message.text,
                    },
                )
        except httpx.HTTPError as error:
            raise EmailNotSentError(type(error).__name__) from None
        # Only the status code goes into the error: the answer may repeat the address.
        if answer.status_code == 429 or answer.status_code >= 500:
            raise EmailNotSentError(f"Brevo answered {answer.status_code}")
        if answer.status_code >= 300:
            raise EmailRefusedError(f"Brevo answered {answer.status_code}")

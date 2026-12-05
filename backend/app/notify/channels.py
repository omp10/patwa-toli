"""Delivery channels. Each send raises on failure so the notifier can retry and log it."""
import asyncio
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage

import httpx

from app.core.config import Settings


class SendError(Exception):
    def __init__(self, msg: str, retry_after: float | None = None, permanent: bool = False):
        super().__init__(msg)
        self.retry_after, self.permanent = retry_after, permanent


@dataclass
class Attachment:
    filename: str
    content: bytes
    mime: str = "application/octet-stream"


@dataclass
class Message:
    subject: str
    text: str
    attachments: list[Attachment] = field(default_factory=list)


def _split(v: str) -> list[str]:
    return [x.strip() for x in (v or "").split(",") if x.strip()]


class Telegram:
    name = "telegram"
    API = "https://api.telegram.org"

    def __init__(self, s: Settings, client: httpx.AsyncClient | None = None):
        self.token = s.telegram_bot_token.get_secret_value()
        self.recipients = _split(s.telegram_chat_ids)
        self.client = client

    @property
    def configured(self) -> bool:
        return bool(self.token and self.recipients)

    async def send(self, to: str, m: Message) -> None:
        own = self.client is None
        c = self.client or httpx.AsyncClient(timeout=20)
        try:
            text = f"*{_md(m.subject)}*\n{_md(m.text)}"[:4000]
            r = await c.post(f"{self.API}/bot{self.token}/sendMessage",
                             json={"chat_id": to, "text": text, "parse_mode": "MarkdownV2",
                                   "disable_web_page_preview": True})
            _check(r)
            for a in m.attachments:
                r = await c.post(f"{self.API}/bot{self.token}/sendDocument", data={"chat_id": to},
                                 files={"document": (a.filename, a.content, a.mime)})
                _check(r)
        except httpx.HTTPError as e:   # network problems: retry
            raise SendError(f"telegram: {type(e).__name__}") from None   # never echo the URL (it holds the token)
        finally:
            if own:
                await c.aclose()


def _md(t: str) -> str:
    """Escape for Telegram MarkdownV2."""
    for ch in r"\_*[]()~`>#+-=|{}.!":
        t = t.replace(ch, "\\" + ch)
    return t


def _check(r: httpx.Response) -> None:
    if r.status_code == 200:
        return
    try:
        body = r.json()
    except ValueError:
        body = {}
    desc = str(body.get("description") or r.status_code)[:200]
    if r.status_code == 429:
        raise SendError(f"telegram rate limited: {desc}", retry_after=(body.get("parameters") or {}).get("retry_after"))
    raise SendError(f"telegram {r.status_code}: {desc}", permanent=400 <= r.status_code < 500)


class Email:
    name = "email"

    def __init__(self, s: Settings):
        self.s = s
        self.recipients = _split(s.alert_emails)

    @property
    def configured(self) -> bool:
        return bool(self.s.smtp_host and self.recipients and (self.s.smtp_from or self.s.smtp_user))

    def _send_sync(self, to: str, m: Message) -> None:
        s = self.s
        msg = EmailMessage()
        msg["Subject"] = f"[PATWA TOLI] {m.subject}"
        msg["From"] = s.smtp_from or s.smtp_user
        msg["To"] = to
        msg.set_content(m.text + "\n\n-- PATWA TOLI A+ ULTRA (paper trading only)")
        for a in m.attachments:
            main, _, sub = a.mime.partition("/")
            msg.add_attachment(a.content, maintype=main, subtype=sub or "octet-stream", filename=a.filename)
        ctx = ssl.create_default_context()
        try:
            if s.smtp_security == "ssl":
                server = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=30, context=ctx)
            else:
                server = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30)
            with server:
                if s.smtp_security == "starttls":
                    server.starttls(context=ctx)
                if s.smtp_user:
                    server.login(s.smtp_user, s.smtp_password.get_secret_value())
                server.send_message(msg)
        except smtplib.SMTPAuthenticationError as e:
            raise SendError(f"smtp auth failed ({e.smtp_code})", permanent=True) from None
        except smtplib.SMTPRecipientsRefused:
            raise SendError(f"smtp refused recipient {to}", permanent=True) from None
        except (smtplib.SMTPException, OSError) as e:
            raise SendError(f"smtp: {type(e).__name__}: {e}"[:300]) from None

    async def send(self, to: str, m: Message) -> None:
        await asyncio.to_thread(self._send_sync, to, m)

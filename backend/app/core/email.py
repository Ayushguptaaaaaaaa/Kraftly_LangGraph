"""Outgoing email: sign-up verification, password reset, staff invites.

EMAIL_BACKEND=console (development) writes each email to the log and keeps the last ones in `outbox` (tests read
links from there). EMAIL_BACKEND=acs sends through Azure Communication Services Email, in a background thread so
the request does not wait for delivery.
"""
from __future__ import annotations

import html
import logging
import threading
from collections import deque
from dataclasses import dataclass

from app.core.config import get_settings

log = logging.getLogger("kraftly.email")


@dataclass
class Email:
    to: str
    subject: str
    text: str
    html: str


outbox: deque[Email] = deque(maxlen=50)


def render(title: str, lines: list[str], button: tuple[str, str] | None = None, footer: str = "") -> tuple[str, str]:
    """Plain-text and HTML versions of a short email in Kraftly's gold-and-white style."""
    text_parts = [title, "", *lines]
    body = "".join(f'<p style="margin:0 0 12px">{html.escape(line)}</p>' for line in lines)
    if button:
        label, url = button
        text_parts += ["", f"{label}: {url}"]
        body += (f'<p style="margin:20px 0"><a href="{html.escape(url, quote=True)}" style="background:#cfa636;'
                 f'color:#16140f;padding:12px 20px;border-radius:10px;text-decoration:none;font-weight:600">'
                 f'{html.escape(label)}</a></p><p style="font-size:12px;color:#777">Or open this link: '
                 f'{html.escape(url)}</p>')
    if footer:
        text_parts += ["", footer]
        body += f'<p style="font-size:12px;color:#777;margin-top:24px">{html.escape(footer)}</p>'
    page = (f'<div style="font-family:Arial,sans-serif;max-width:520px;margin:auto;padding:24px;color:#222">'
            f'<div style="font-size:22px;font-weight:700;color:#a8841f;margin-bottom:16px">Kraftly</div>'
            f'<h2 style="font-size:18px;margin:0 0 16px">{html.escape(title)}</h2>{body}</div>')
    return "\n".join(text_parts), page


def send(to: str, subject: str, text: str, html_body: str) -> None:
    email = Email(to=to, subject=subject, text=text, html=html_body)
    if get_settings().EMAIL_BACKEND == "acs":
        threading.Thread(target=_send_acs, args=(email,), daemon=True, name="email").start()
        return
    outbox.append(email)
    log.info("Email (console backend, not sent) to=%s subject=%r\n%s", to, subject, text)


def _send_acs(email: Email) -> None:
    from azure.communication.email import EmailClient

    s = get_settings()
    try:
        client = EmailClient.from_connection_string(s.ACS_CONNECTION_STRING.get_secret_value())
        poller = client.begin_send({
            "senderAddress": s.EMAIL_FROM,
            "recipients": {"to": [{"address": email.to}]},
            "content": {"subject": email.subject, "plainText": email.text, "html": email.html},
        })
        result = poller.result(timeout=60)
        log.info("Email sent subject=%r status=%s", email.subject, (result or {}).get("status"))
    except Exception:  # noqa: BLE001 - delivery problems must not break the request that triggered them
        log.exception("Email could not be sent (subject=%r)", email.subject)

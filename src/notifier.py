from __future__ import annotations

import logging
import os
import smtplib
from email.message import EmailMessage
from typing import Dict, List, Optional, Union

import requests

from .models import AlertEvent, HeartbeatAlert, VooDipAlert

logger = logging.getLogger("etf_pullback_alert.notifier")


def _smtp_credentials(cfg: Dict) -> tuple[Optional[str], Optional[str]]:
    """SMTP login: os.getenv with config defaults (env set in CI; local uses config.yaml)."""
    email_username = os.getenv("EMAIL_USERNAME", cfg.get("username") or "")
    email_password = os.getenv("EMAIL_PASSWORD", cfg.get("password") or "")
    return email_username or None, email_password or None


class BaseNotifier:
    def send(self, alert: Union[AlertEvent, VooDipAlert, HeartbeatAlert]) -> None:  # pragma: no cover - IO wrapper
        raise NotImplementedError


class ConsoleNotifier(BaseNotifier):
    def send(self, alert: Union[AlertEvent, VooDipAlert, HeartbeatAlert]) -> None:
        if isinstance(alert, HeartbeatAlert):
            logger.info("HEARTBEAT: %s", alert.email_subject)
        elif isinstance(alert, VooDipAlert):
            logger.info("VOO DIP ALERT: %s", alert.sms_body)
        else:
            logger.info("ALERT: %s", alert.explanation)


class EmailNotifier(BaseNotifier):
    def __init__(self, cfg: Dict, dry_run: bool) -> None:
        self.cfg = cfg
        self.dry_run = dry_run
        if "EMAIL_USERNAME" in os.environ:
            logger.info("Using EMAIL_USERNAME from environment variables")

    def send(self, alert: Union[AlertEvent, VooDipAlert, HeartbeatAlert]) -> None:
        if not self.cfg.get("enabled", False):
            return

        if isinstance(alert, HeartbeatAlert):
            self._send_heartbeat(alert)
            return
        if isinstance(alert, VooDipAlert):
            self._send_voo_dip(alert)
            return

        if not self.cfg.get("smtp_host") or not self.cfg.get("to_email"):
            logger.warning("Email config incomplete; skipping email alert.")
            return

        msg = EmailMessage()
        msg["Subject"] = f"[ETF Pullback] {alert.ticker} {alert.alert_level} alert"
        msg["From"] = self.cfg.get("from_email")
        msg["To"] = self.cfg.get("to_email")
        body = alert.explanation + "\n\n" + f"Chart: {alert.chart_path or 'N/A'}"
        msg.set_content(body)

        if self.cfg.get("attach_chart_to_email_if_possible") and alert.chart_path:
            try:
                with open(alert.chart_path, "rb") as f:
                    data = f.read()
                maintype, subtype = "image", "png"
                msg.add_attachment(
                    data,
                    maintype=maintype,
                    subtype=subtype,
                    filename=alert.chart_path.split("/")[-1],
                )
            except Exception as exc:
                logger.warning("Failed to attach chart to email: %s", exc)

        if self.dry_run:
            logger.info("Dry run: would send email: %s", msg["Subject"])
            return

        try:
            logger.info("Sending real email (not dry-run)")
            with smtplib.SMTP(self.cfg["smtp_host"], self.cfg["smtp_port"]) as server:
                server.starttls()
                username, password = _smtp_credentials(self.cfg)
                if username and password:
                    server.login(username, password)
                server.send_message(msg)
            logger.info("Email sent successfully via Gmail SMTP")
        except Exception as exc:  # pragma: no cover - external IO
            logger.error("Failed to send email alert: %s", exc)

    def _send_heartbeat(self, alert: HeartbeatAlert) -> None:
        to_emails: List[str] = self.cfg.get("to_emails") or []
        if not to_emails and self.cfg.get("to_email"):
            to_emails = [self.cfg["to_email"]]
        if not self.cfg.get("smtp_host") or not to_emails:
            logger.warning("Email config incomplete (smtp_host / to_emails); skipping heartbeat.")
            return
        msg = EmailMessage()
        msg["Subject"] = alert.email_subject
        msg["From"] = self.cfg.get("from_email") or to_emails[0]
        msg["To"] = ", ".join(to_emails)
        msg.set_content(alert.email_body)
        if self.dry_run:
            logger.info("Dry run: would send heartbeat email to %s: %s", to_emails, msg["Subject"])
            return
        try:
            logger.info("Sending real email (not dry-run)")
            with smtplib.SMTP(self.cfg["smtp_host"], self.cfg["smtp_port"]) as server:
                server.starttls()
                username, password = _smtp_credentials(self.cfg)
                if username and password:
                    server.login(username, password)
                server.send_message(msg)
            logger.info("Heartbeat email sent successfully")
        except Exception as exc:
            logger.error("Failed to send heartbeat email: %s", exc)

    def _send_voo_dip(self, alert: VooDipAlert) -> None:
        to_emails: List[str] = self.cfg.get("to_emails") or []
        if not to_emails and self.cfg.get("to_email"):
            to_emails = [self.cfg["to_email"]]
        if not self.cfg.get("smtp_host") or not to_emails:
            logger.warning("Email config incomplete (smtp_host / to_emails); skipping.")
            return

        msg = EmailMessage()
        msg["Subject"] = alert.email_subject
        msg["From"] = self.cfg.get("from_email") or to_emails[0]
        msg["To"] = ", ".join(to_emails)
        msg.set_content(alert.email_body)

        if self.cfg.get("attach_chart_to_email_if_possible") and alert.chart_path:
            try:
                with open(alert.chart_path, "rb") as f:
                    data = f.read()
                msg.add_attachment(
                    data,
                    maintype="image",
                    subtype="png",
                    filename=alert.chart_path.split("/")[-1].split("\\")[-1],
                )
            except Exception as exc:
                logger.warning("Failed to attach chart to email: %s", exc)

        if self.dry_run:
            logger.info("Dry run: would send email to %s: %s", to_emails, msg["Subject"])
            logger.info("Dry run email body (first 500 chars):\n%s", alert.email_body[:500])
            return

        try:
            logger.info("Sending real email (not dry-run)")
            with smtplib.SMTP(self.cfg["smtp_host"], self.cfg["smtp_port"]) as server:
                server.starttls()
                username, password = _smtp_credentials(self.cfg)
                if username and password:
                    server.login(username, password)
                server.send_message(msg)
            logger.info("Email sent successfully via Gmail SMTP")
        except Exception as exc:
            logger.error("Failed to send VOO dip email: %s", exc)


class TelegramNotifier(BaseNotifier):
    def __init__(self, cfg: Dict, dry_run: bool) -> None:
        self.cfg = cfg
        self.dry_run = dry_run

    def send(self, alert: Union[AlertEvent, VooDipAlert, HeartbeatAlert]) -> None:
        if isinstance(alert, HeartbeatAlert):
            return
        if not self.cfg.get("enabled", False):
            return
        if not self.cfg.get("bot_token") or not self.cfg.get("chat_id"):
            logger.warning("Telegram config incomplete; skipping telegram alert.")
            return

        text = alert.explanation
        if alert.chart_path and self.cfg.get("send_chart_url_or_path_for_telegram_and_webhook"):
            text += f"\nChart: {alert.chart_path}"

        url = f"https://api.telegram.org/bot{self.cfg['bot_token']}/sendMessage"
        payload = {"chat_id": self.cfg["chat_id"], "text": text}

        if self.dry_run:
            logger.info("Dry run: would send Telegram message: %s", text)
            return

        try:
            requests.post(url, json=payload, timeout=10)
        except Exception as exc:  # pragma: no cover - external IO
            logger.error("Failed to send Telegram alert: %s", exc)


class TwilioSmsNotifier(BaseNotifier):
    """Send SMS via Twilio. Only handles VooDipAlert (no heartbeat SMS)."""

    def __init__(self, cfg: Dict, dry_run: bool) -> None:
        self.cfg = cfg
        self.dry_run = dry_run

    def send(self, alert: Union[AlertEvent, VooDipAlert, HeartbeatAlert]) -> None:
        if isinstance(alert, HeartbeatAlert) or not isinstance(alert, VooDipAlert):
            return
        if not self.cfg.get("enabled", False):
            return
        to_numbers = self.cfg.get("to_numbers") or []
        if not to_numbers:
            logger.warning("SMS to_numbers empty; skipping.")
            return
        account_sid = self.cfg.get("account_sid") or os.environ.get("TWILIO_ACCOUNT_SID")
        auth_token = self.cfg.get("auth_token") or os.environ.get("TWILIO_AUTH_TOKEN")
        from_number = self.cfg.get("from_number") or os.environ.get("TWILIO_FROM_NUMBER")
        if not account_sid or not auth_token or not from_number:
            logger.info("Twilio not configured (account_sid/auth_token/from_number); SMS skipped.")
            return

        if self.dry_run:
            logger.info("Dry run: would send SMS to %s: %s", to_numbers, alert.sms_body)
            return

        try:
            from twilio.rest import Client
            client = Client(account_sid, auth_token)
            for to in to_numbers:
                client.messages.create(body=alert.sms_body, from_=from_number, to=to)
        except ImportError:
            logger.error("twilio package not installed; pip install twilio")
        except Exception as exc:
            logger.error("Failed to send SMS: %s", exc)


class WebhookNotifier(BaseNotifier):
    def __init__(self, cfg: Dict, dry_run: bool) -> None:
        self.cfg = cfg
        self.dry_run = dry_run

    def send(self, alert: Union[AlertEvent, VooDipAlert, HeartbeatAlert]) -> None:
        if isinstance(alert, (VooDipAlert, HeartbeatAlert)):
            return
        if not self.cfg.get("enabled", False):
            return
        if not self.cfg.get("url"):
            logger.warning("Webhook URL missing; skipping webhook alert.")
            return

        payload = {
            "ticker": alert.ticker,
            "level": alert.alert_level,
            "timestamp": alert.timestamp.isoformat(),
            "close": alert.close,
            "short_ma": alert.short_ma,
            "medium_ma": alert.medium_ma,
            "long_ma": alert.long_ma,
            "recent_high": alert.recent_high,
            "drawdown_pct": alert.drawdown_pct,
            "zscore": alert.zscore,
            "long_ma_slope": alert.long_ma_slope,
            "explanation": alert.explanation,
            "chart_path": alert.chart_path,
        }
        headers = self.cfg.get("headers") or {}

        if self.dry_run:
            logger.info("Dry run: would POST webhook to %s with payload %s", self.cfg["url"], payload)
            return

        try:
            requests.post(self.cfg["url"], json=payload, headers=headers, timeout=10)
        except Exception as exc:  # pragma: no cover - external IO
            logger.error("Failed to send webhook alert: %s", exc)


class CompositeNotifier(BaseNotifier):
    def __init__(self, notifiers: Optional[list[BaseNotifier]] = None) -> None:
        self.notifiers = notifiers or []

    def send(self, alert: Union[AlertEvent, VooDipAlert, HeartbeatAlert]) -> None:
        for n in self.notifiers:
            try:
                n.send(alert)
            except Exception as exc:  # pragma: no cover - logging
                logger.error("Notifier %s failed: %s", type(n).__name__, exc)


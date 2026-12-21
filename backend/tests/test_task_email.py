from email import policy
from email.parser import BytesParser
from unittest.mock import patch

import pytest
from jinja2 import TemplateNotFound

from backend.services import smtp_sender, task_email
from backend.worker import task_support


@pytest.fixture
def event(monkeypatch):
    monkeypatch.setattr(task_email.config, "FRONTEND_URL", "https://vbio.example/")
    return dict(
        task_id="12345678-abc", name="对照组\r\n<script>", project_id="study", state="SUCCESS",
        workflow="prediction", engine="Protenix", seed=0, elapsed=103,
    )


def test_notification_alternatives(event, monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.example")
    monkeypatch.setenv("SMTP_USER", "sender@example.com")
    message = task_email.render_notification([event], 50)
    with patch.object(smtp_sender.smtplib, "SMTP_SSL") as smtp:
        assert smtp_sender.send_smtp("user@example.com", message.subject, message.text, message.html)
        assert smtp_sender.send_plain_smtp("user@example.com", "Reset", "Reset password")
    calls = smtp.return_value.__enter__.return_value.sendmail.call_args_list
    parser = BytesParser(policy=policy.default)
    mail, reset = [parser.parsebytes(call.args[2]) for call in calls]
    assert mail["Subject"] == "[V-Bio] Results ready · 对照组 <script>"
    assert mail.get_content_type() == "multipart/alternative"
    plain, html = [part.get_content() for part in mail.iter_parts()]
    assert "tab=results&task_id=12345678-abc" in plain
    assert "tab=results&amp;task_id=12345678-abc" in html
    assert "&lt;script&gt;" in html and "<script>" not in html
    for body in (plain, html):
        assert "Elapsed 1m 43s" in body
        assert "Seed 0" in body
    assert reset.get_content_type() == "text/plain"


@pytest.mark.parametrize("error, phrase", [
    (task_support.UserInputError, "inputs"),
    (task_support.SubprocessHardTimeout, "time limit"),
    (task_support.ResultUploadError, "upload"),
    (ConnectionError, "lost contact"),
    (RuntimeError, "Review the error"),
])
def test_failure_guidance(event, error, phrase):
    event.update(state="FAILURE", reason=task_support._failure_reason(error("/private/path")))
    message = task_email.render_notification([event], 50)
    for body in (message.text, message.html):
        assert phrase in body
        assert "tab=components" in body
        assert "Task ID" in body
        assert "/private/path" not in body


def test_missing_template_keeps_plain_text(event):
    with patch.object(task_email._TEMPLATES, "get_template", side_effect=TemplateNotFound("missing")):
        message = task_email.render_notification([event], 50)
    assert message.html is None
    assert "View prediction" in message.text

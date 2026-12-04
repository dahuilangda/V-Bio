from __future__ import annotations

from backend.worker import task_support


def test_subprocess_failure_text_drops_nul_bytes_from_stdio_tails():
    stderr = "bus error in worker.\n\x00ERROR: Unexpected bus error encountered in worker."

    message = task_support.format_subprocess_failure("prediction", "task-1", 1, stderr, "")

    assert "\x00" not in message
    assert "bus error in worker.\nERROR: Unexpected bus error" in message


def test_failure_meta_drops_nul_bytes_from_the_exception_message():
    try:
        raise RuntimeError("failed\x00 here")
    except RuntimeError as error:
        meta = task_support.build_failure_meta(error)

    assert meta["exc_message"] == "failed here"


def test_truncation_applies_after_nul_bytes_are_dropped():
    text = "a\x00" * 10

    assert task_support.truncate_text(text, 100) == "a" * 10
    assert task_support.truncate_text(text, 5, prefer_tail=True) == "a" * 5

"""Verify scheduler handling of pending and failed purge attempts."""

from unittest.mock import Mock
from uuid import uuid4

from backend.app.workers import purge_scheduler as scheduler


def test_completed_purge_does_not_schedule_retry(monkeypatch):
    deletion_id = uuid4()
    monkeypatch.setattr(scheduler, "claim", lambda _kind: (deletion_id, 1))
    reschedule = Mock()
    monkeypatch.setattr(scheduler, "reschedule", reschedule)

    purge = Mock(return_value="complete")
    monkeypatch.setitem(scheduler.PURGERS, "invoice", purge)

    scheduler.process_one("invoice")

    purge.assert_called_once_with(deletion_id)
    reschedule.assert_not_called()


def test_active_worker_defers_purge(monkeypatch):
    deletion_id = uuid4()
    monkeypatch.setattr(scheduler, "claim", lambda _kind: (deletion_id, 2))
    monkeypatch.setitem(scheduler.PURGERS, "account", Mock(return_value="pending_worker"))
    reschedule = Mock()
    monkeypatch.setattr(scheduler, "reschedule", reschedule)

    scheduler.process_one("account")

    reschedule.assert_called_once_with("account", deletion_id, 2, 30)


def test_failed_purge_backs_off_without_logging_exception_message(monkeypatch, caplog):
    deletion_id = uuid4()
    marker = "synthetic-private-storage-detail"
    monkeypatch.setattr(scheduler, "claim", lambda _kind: (deletion_id, 3))
    monkeypatch.setitem(scheduler.PURGERS, "invoice", Mock(side_effect=OSError(marker)))
    reschedule = Mock()
    monkeypatch.setattr(scheduler, "reschedule", reschedule)

    scheduler.process_one("invoice")

    reschedule.assert_called_once_with("invoice", deletion_id, 3, 120)
    assert "purge_failed" in caplog.text
    assert marker not in caplog.text


def test_retry_delay_is_capped():
    assert scheduler.retry_delay(1) == 30
    assert scheduler.retry_delay(2) == 60
    assert scheduler.retry_delay(100) == 900
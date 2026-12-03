from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select

from extensions import db
from models import AdminNotification


TYPE_BOOKING = "new_booking"
TYPE_QUOTE = "new_quote"
TYPE_CONTACT = "new_contact"


def create_notification(
    *,
    type: str,
    title: str,
    message: str | None = None,
    link: str | None = None,
    source_type: str | None = None,
    source_id: str | None = None,
) -> AdminNotification:
    if source_type and source_id:
        existing = db.session.scalar(
            select(AdminNotification).where(
                AdminNotification.source_type == source_type,
                AdminNotification.source_id == source_id,
                AdminNotification.type == type,
            )
        )
        if existing is not None:
            return existing

    notification = AdminNotification(
        type=type,
        title=title.strip(),
        message=(message or "").strip() or None,
        link=link,
        source_type=source_type,
        source_id=source_id,
        is_read=False,
    )
    db.session.add(notification)
    db.session.flush()
    return notification


def unread_count() -> int:
    return int(db.session.scalar(
        select(func.count()).select_from(AdminNotification).where(
            AdminNotification.is_read.is_(False)
        )
    ) or 0)


def recent_notifications(limit: int = 8) -> list[AdminNotification]:
    return list(db.session.scalars(
        select(AdminNotification)
        .order_by(
            AdminNotification.is_read.asc(),
            AdminNotification.created_at.desc(),
            AdminNotification.id.desc(),
        )
        .limit(limit)
    ))


def mark_read(notification_id: int) -> bool:
    notification = db.session.get(AdminNotification, notification_id)
    if notification is None:
        return False
    notification.is_read = True
    notification.read_at = notification.read_at or datetime.now(timezone.utc)
    db.session.commit()
    return True


def mark_all_read() -> int:
    notifications = list(db.session.scalars(
        select(AdminNotification).where(AdminNotification.is_read.is_(False))
    ))
    now = datetime.now(timezone.utc)
    for notification in notifications:
        notification.is_read = True
        notification.read_at = now
    db.session.commit()
    return len(notifications)

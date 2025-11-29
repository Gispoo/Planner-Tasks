"""Сервис для работы с записями активности.

Этот класс инкапсулирует бизнес‑логику: создание новой записи,
получение записей за день и агрегация данных.  Он не знает, как
именно данные сохраняются — для этого используется абстрактное
хранилище.
"""

from __future__ import annotations

from datetime import datetime, date
from typing import Iterable, Dict, List

from models import ActivityLog
from storage.base import Storage


class TrackingService:
    """Управление записями активности."""

    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    def record_activity(self, user_id: int, start_time: datetime,
                        end_time: datetime, description: str) -> ActivityLog:
        log = ActivityLog(id=None, user_id=user_id, start_time=start_time,
                          end_time=end_time, description=description)
        return self.storage.add_log(log)

    def get_daily_logs(self, user_id: int, on_date: date) -> List[ActivityLog]:
        return self.storage.get_logs_for_day(user_id, on_date)

    def get_logs(self, user_id: int, start: datetime | None = None,
                 end: datetime | None = None) -> List[ActivityLog]:
        return self.storage.get_logs(user_id, start=start, end=end)

    def compute_summary_by_description(self, logs: Iterable[ActivityLog]) -> Dict[str, float]:
        summary: Dict[str, float] = {}
        for log in logs:
            duration = (log.end_time - log.start_time).total_seconds() / 3600.0
            summary[log.description] = summary.get(log.description, 0.0) + duration
        return summary
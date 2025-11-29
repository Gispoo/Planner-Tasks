"""Абстрактный интерфейс хранилища для PlannerTasks.

Здесь определены методы, которые должен реализовать любой класс
хранилища, используемый ботом.  Такой подход (инверсия зависимостей)
позволяет легко заменить SQLite на другой движок, не трогая
остальной код.
"""

from __future__ import annotations

import abc
from datetime import datetime, date
from typing import List

from models import ActivityLog


class Storage(abc.ABC):
    """Базовый класс для всех реализаций хранилищ."""

    @abc.abstractmethod
    def add_log(self, log: ActivityLog) -> ActivityLog:
        """Сохранить новую запись и вернуть её (с назначенным id)."""

    @abc.abstractmethod
    def get_logs(self, user_id: int, start: datetime | None = None,
                 end: datetime | None = None) -> List[ActivityLog]:
        """Получить все записи пользователя в заданном диапазоне."""

    @abc.abstractmethod
    def get_logs_for_day(self, user_id: int, on_date: date) -> List[ActivityLog]:
        """Получить записи пользователя за указанный день."""

    @abc.abstractmethod
    def close(self) -> None:
        """Закрыть ресурсы, если это необходимо."""
"""Хранилище на основе SQLite для PlannerTasks.

Данный модуль реализует интерфейс :class:`Storage`, используя
SQLAlchemy для взаимодействия с базой данных SQLite.  При желании
вы можете переключиться на PostgreSQL, изменив только строку
подключения и не меняя остальной код.
"""

from __future__ import annotations

from datetime import datetime, date, timedelta
from typing import List

from sqlalchemy import (create_engine, Column, Integer, DateTime, String,
                        select)
from sqlalchemy.orm import declarative_base, Session

from .base import Storage
from models import ActivityLog


Base = declarative_base()


class LogRecord(Base):
    """ORM‑модель таблицы `logs`."""

    __tablename__ = 'logs'

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False)
    start_time = Column(DateTime(timezone=True), nullable=False)
    end_time = Column(DateTime(timezone=True), nullable=False)
    description = Column(String, nullable=False)


class SQLiteStorage(Storage):
    """Реализация хранилища на SQLite."""

    def __init__(self, db_path: str = 'planner.db') -> None:
        self.engine = create_engine(f'sqlite:///{db_path}', echo=False, future=True)
        Base.metadata.create_all(self.engine)

    def add_log(self, log: ActivityLog) -> ActivityLog:
        with Session(self.engine) as session:
            record = LogRecord(
                user_id=log.user_id,
                start_time=log.start_time,
                end_time=log.end_time,
                description=log.description,
            )
            session.add(record)
            session.commit()
            session.refresh(record)
            log.id = record.id
            return log

    def get_logs(self, user_id: int, start: datetime | None = None,
                 end: datetime | None = None) -> List[ActivityLog]:
        with Session(self.engine) as session:
            stmt = select(LogRecord).where(LogRecord.user_id == user_id)
            if start is not None:
                stmt = stmt.where(LogRecord.end_time > start)
            if end is not None:
                stmt = stmt.where(LogRecord.start_time < end)
            stmt = stmt.order_by(LogRecord.start_time)
            results = session.execute(stmt).scalars().all()
            return [ActivityLog(
                id=rec.id,
                user_id=rec.user_id,
                start_time=rec.start_time,
                end_time=rec.end_time,
                description=rec.description
            ) for rec in results]

    def get_logs_for_day(self, user_id: int, on_date: date) -> List[ActivityLog]:
        start = datetime.combine(on_date, datetime.min.time())
        end = start + timedelta(days=1)
        return self.get_logs(user_id, start=start, end=end)

    def close(self) -> None:
        self.engine.dispose()
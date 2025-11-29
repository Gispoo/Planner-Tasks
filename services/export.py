"""Сервис экспорта записей в формат iCalendar (.ics).

Использует библиотеку `icalendar` для создания календаря и событий.
Каждая активность превращается в событие с началом и концом,
описание переносится в поле summary.  Такой файл можно импортировать
в Google Календарь или другой календарь, поддерживающий iCal
спецификацию【734902162914443†L92-L113】.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Iterable

from icalendar import Calendar, Event

from models import ActivityLog


class ExportService:
    """Экспорт записей в формат iCal."""

    def __init__(self, product_id: str = '-//PlannerTasksBot//Export//') -> None:
        self.product_id = product_id

    def export_to_ics(self, logs: Iterable[ActivityLog], filepath: Path) -> Path:
        cal = Calendar()
        cal.add('prodid', self.product_id)
        cal.add('version', '2.0')
        for log in logs:
            event = Event()
            event.add('summary', log.description)
            event.add('dtstart', log.start_time)
            event.add('dtend', log.end_time)
            event.add('dtstamp', datetime.now(log.start_time.tzinfo))
            event['uid'] = f'{log.id}@planner-tasks'
            cal.add_component(event)
        if filepath.is_dir():
            filename = f'planner_export_{datetime.now().strftime("%Y%m%dT%H%M%S")}.ics'
            filepath = filepath / filename
        with open(filepath, 'wb') as f:
            f.write(cal.to_ical())
        return filepath
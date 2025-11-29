"""Конфигурация приложения PlannerTasks.

Перенос всех настраиваемых параметров в отдельный файл упрощает
эксплуатацию: токен, путь к базе данных, часовой пояс и список
категорий можно редактировать здесь без изменения исходного кода.
"""

from dataclasses import dataclass, field
from typing import List
import os


@dataclass
class Config:
    """Класс конфигурации для бота PlannerTasks."""

    token: str = '8458351720:AAHO6uihqdg3R7SVtWTH_eKa0U7Na0XqMdo'
    db_path: str = 'planner.db'
    timezone: str = 'Asia/Novosibirsk'
    categories: List[str] = field(default_factory=lambda: [
        'Работа', 'Учёба', 'Спорт', 'Досуг', 'Сон', 'Другое'
    ])
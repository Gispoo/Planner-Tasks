"""Сервис генерации графиков на основе данных активности.

Для построения изображений используется библиотека Matplotlib.  Сервис
возвращает готовый буфер изображений, который можно отправить
пользователю через Telegram.  Если вы захотите использовать другую
библиотеку, например Plotly, измените код здесь — остальной
функционал останется нетронутым.
"""

from __future__ import annotations

import io
from datetime import datetime
from typing import Iterable, Dict, Tuple

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

from models import ActivityLog


class ChartService:
    """Создание графиков для статистики."""

    def __init__(self) -> None:
        self.palette = plt.cm.get_cmap('tab20')

    def _assign_colors(self, descriptions: Iterable[str]) -> Dict[str, Tuple[float, float, float, float]]:
        unique = list(dict.fromkeys(descriptions))
        colours = {}
        for idx, desc in enumerate(unique):
            colours[desc] = self.palette(idx % self.palette.N)
        return colours

    def generate_daily_timeline(self, logs: Iterable[ActivityLog]) -> io.BytesIO:
        logs = list(logs)
        if not logs:
            raise ValueError("Нет данных для построения графика")
        descriptions = [log.description for log in logs]
        colours = self._assign_colors(descriptions)
        categories = list(dict.fromkeys(descriptions))
        y_positions = {desc: idx for idx, desc in enumerate(categories)}
        fig, ax = plt.subplots(figsize=(8, 2 + 0.5 * len(categories)))
        for log in logs:
            start_hour = log.start_time.hour + log.start_time.minute / 60.0
            end_hour = log.end_time.hour + log.end_time.minute / 60.0
            duration = end_hour - start_hour
            y = y_positions[log.description]
            ax.broken_barh([(start_hour, duration)], (y - 0.4, 0.8),
                           facecolors=colours[log.description])
        ax.set_yticks(list(y_positions.values()))
        ax.set_yticklabels(categories)
        ax.set_xlim(0, 24)
        ax.set_xticks(range(0, 25, 2))
        ax.set_xticklabels([f"{h:02d}:00" for h in range(0, 25, 2)])
        ax.set_xlabel('Время суток')
        ax.set_title('Хронология дня')
        ax.grid(True, axis='x', linestyle=':', alpha=0.5)
        fig.tight_layout()
        buf = io.BytesIO()
        plt.savefig(buf, format='png')
        buf.seek(0)
        plt.close(fig)
        return buf

    def generate_summary_chart(self, summary: Dict[str, float]) -> io.BytesIO:
        if not summary:
            raise ValueError("Нет данных для построения сводной диаграммы")
        categories = list(summary.keys())
        values = [summary[c] for c in categories]
        colours = self._assign_colors(categories)
        fig, ax = plt.subplots(figsize=(6, 0.4 * len(categories) + 2))
        y_pos = list(range(len(categories)))
        ax.barh(y_pos, values, color=[colours[c] for c in categories])
        ax.set_yticks(y_pos)
        ax.set_yticklabels(categories)
        ax.set_xlabel('Часы')
        ax.set_title('Время по активностям')
        for i, v in enumerate(values):
            ax.text(v + 0.05, i, f"{v:.1f} ч", va='center')
        fig.tight_layout()
        buf = io.BytesIO()
        plt.savefig(buf, format='png')
        buf.seek(0)
        plt.close(fig)
        return buf
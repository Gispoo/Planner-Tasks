from __future__ import annotations

"""
Telegram-бот PlannerTasks.

Функционал:
- приветствие и основное меню;
- часовые напоминания «что делал в прошлый час»;
- запись активности в базу;
- построение графика за сегодня;
- экспорт всех записей в .ics для Google Календаря;
- "тихие интервалы" (регулярные и разовые), когда бот не задает вопрос.
"""

import io
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from zoneinfo import ZoneInfo

import matplotlib
matplotlib.use("Agg")  # рендер без окна
import matplotlib.pyplot as plt
from icalendar import Calendar, Event
from telegram.error import TimedOut
from telegram import (
    Update,
    ReplyKeyboardMarkup,
    KeyboardButton,
    InputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

from config import Config
from models import ActivityLog
from storage.sqlite_storage import SQLiteStorage


# Основные кнопки на клавиатуре под строкой ввода
BTN_LOG = "📥 Зафиксировать прошедший час"
BTN_STATS = "📊 Статистика за сегодня"
BTN_EXPORT = "📤 Экспорт в календарь"
BTN_QUIET = "🤫 Тихие интервалы"

# Внутреннее меню настройки тихих интервалов
QUIET_REGULAR = "🛏 Регулярно (каждый день)"
QUIET_TODAY = "📅 Только сегодня"
QUIET_BACK = "⬅ Назад"
QUIET_DELETE = "🗑 Удалить интервалы"


@dataclass
class PendingLog:
    """Ожидание описания прошедшего часа от пользователя."""
    start_time: datetime
    end_time: datetime


class PlannerTasksBot:
    """Основной класс Telegram-бота PlannerTasks."""

    def __init__(self, config: Config, storage: SQLiteStorage) -> None:
        self.config = config
        self.storage = storage
        self.tz = ZoneInfo(config.timezone)

        self.log = logging.getLogger(self.__class__.__name__)

        # Создаём приложение PTB
        self.application = Application.builder().token(config.token).build()

        # Регистрируем обработчики
        self._register_handlers()

    # ---------- Регистрация хендлеров ----------

    def _register_handlers(self) -> None:
        # /start
        self.application.add_handler(CommandHandler("start", self.start))

        # Кнопки из главной клавиатуры
        self.application.add_handler(
            MessageHandler(
                filters.TEXT & filters.Regex(f"^{BTN_LOG}$"),
                self.handle_menu_log,
            )
        )
        self.application.add_handler(
            MessageHandler(
                filters.TEXT & filters.Regex(f"^{BTN_STATS}$"),
                self.handle_menu_stats,
            )
        )
        self.application.add_handler(
            MessageHandler(
                filters.TEXT & filters.Regex(f"^{BTN_EXPORT}$"),
                self.handle_menu_export,
            )
        )
        self.application.add_handler(
            MessageHandler(
                filters.TEXT & filters.Regex(f"^{BTN_QUIET}$"),
                self.handle_menu_quiet,
            )
        )

        # Обработка нажатия inline-кнопок удаления интервалов
        self.application.add_handler(
            CallbackQueryHandler(
                self.handle_quiet_delete_callback,
                pattern=r"^quiet_del:",
            )
        )

        # Любой другой текст — либо описание активности, либо ввод интервала, либо "непонятно"
        self.application.add_handler(
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                self.handle_free_text,
            )
        )

    # ---------- Вспомогательные методы ----------

    def _build_main_keyboard(self) -> ReplyKeyboardMarkup:
        """Основная клавиатура под строкой ввода."""
        keyboard = [
            [KeyboardButton(BTN_LOG)],
            [KeyboardButton(BTN_STATS)],
            [KeyboardButton(BTN_EXPORT)],
            [KeyboardButton(BTN_QUIET)],
        ]
        return ReplyKeyboardMarkup(
            keyboard,
            resize_keyboard=True,
            one_time_keyboard=False,
        )

    def _build_quiet_keyboard(self) -> ReplyKeyboardMarkup:
        """Клавиатура настроек тихих интервалов."""
        keyboard = [
            [KeyboardButton(QUIET_REGULAR)],
            [KeyboardButton(QUIET_TODAY)],
            [KeyboardButton(QUIET_DELETE)],
            [KeyboardButton(QUIET_BACK)],
        ]
        return ReplyKeyboardMarkup(
            keyboard,
            resize_keyboard=True,
            one_time_keyboard=False,
        )


    def _compute_summary_by_description(
        self,
        logs: List[ActivityLog],
    ) -> Dict[str, float]:
        """Сколько часов заняла каждая активность (по описанию)."""
        summary: Dict[str, float] = {}
        for log in logs:
            duration_hours = (log.end_time - log.start_time).total_seconds() / 3600.0
            summary[log.description] = summary.get(log.description, 0.0) + duration_hours
        return summary

    def _build_summary_chart(
        self,
        summary: Dict[str, float],
    ) -> io.BytesIO:
        """Строим горизонтальную диаграмму: описание -> часы."""
        if not summary:
            raise ValueError("Нет данных для построения графика")

        categories = list(summary.keys())
        values = [summary[c] for c in categories]

        fig, ax = plt.subplots(figsize=(6, 0.4 * len(categories) + 2))
        y_pos = list(range(len(categories)))
        ax.barh(y_pos, values)
        ax.set_yticks(y_pos)
        ax.set_yticklabels(categories)
        ax.set_xlabel("Часы")
        ax.set_title("Время по активностям за день")
        for i, v in enumerate(values):
            ax.text(v + 0.05, i, f"{v:.1f} ч", va="center")
        fig.tight_layout()
        buf = io.BytesIO()
        plt.savefig(buf, format="png")
        buf.seek(0)
        plt.close(fig)
        return buf

    def _export_logs_to_ics(
        self,
        logs: List[ActivityLog],
        base_dir: Path | None = None,
    ) -> Path:
        """Экспорт всех записей пользователя в .ics файл."""
        if base_dir is None:
            base_dir = Path(".")

        cal = Calendar()
        cal.add("prodid", "-//PlannerTasks Bot//planner-tasks//RU")
        cal.add("version", "2.0")

        for log in logs:
            event = Event()
            event.add("summary", log.description)
            event.add("dtstart", log.start_time)
            event.add("dtend", log.end_time)
            event.add("dtstamp", datetime.now(tz=log.start_time.tzinfo or self.tz))
            uid = f"{log.id or int(log.start_time.timestamp())}-{log.user_id}@planner-tasks"
            event.add("uid", uid)
            cal.add_component(event)

        filename = f"planner_export_{datetime.now(self.tz).strftime('%Y%m%dT%H%M%S')}.ics"
        path = base_dir / filename
        with open(path, "wb") as f:
            f.write(cal.to_ical())
        return path

    def _get_today_logs(self, user_id: int) -> List[ActivityLog]:
        """Получить записи за сегодняшний день для пользователя."""
        today = datetime.now(self.tz).date()
        return self.storage.get_logs_for_day(user_id, today)

    # ---------- ТИХИЕ ИНТЕРВАЛЫ ----------

    def _parse_time_interval(self, text: str) -> Optional[Tuple[int, int, int, int]]:
        """
        Парсер строки интервала в формате 'HH:MM-HH:MM'.

        Возвращает (start_h, start_m, end_h, end_m) или None, если формат неверный.
        """
        try:
            raw = text.strip()
            if "-" not in raw:
                return None
            start_s, end_s = [p.strip() for p in raw.split("-", 1)]
            def parse_part(p: str) -> Tuple[int, int]:
                if ":" in p:
                    h_s, m_s = p.split(":", 1)
                else:
                    h_s, m_s = p, "00"
                h = int(h_s)
                m = int(m_s)
                if not (0 <= h <= 23 and 0 <= m <= 59):
                    raise ValueError
                return h, m

            sh, sm = parse_part(start_s)
            eh, em = parse_part(end_s)
            return sh, sm, eh, em
        except Exception:
            return None

    def _is_quiet_time(self, context: ContextTypes.DEFAULT_TYPE, now: datetime) -> bool:
        """
        Проверить, попадает ли заданное время в "тихий" интервал.

        quiet_daily: список (sh, sm, eh, em) — каждый день.
        quiet_once: список (start_dt, end_dt) — на конкретные даты.
        """
        data = context.chat_data
        h, m = now.hour, now.minute

        # Регулярные интервалы
        for sh, sm, eh, em in data.get("quiet_daily", []):
            start = (sh, sm)
            end = (eh, em)
            current = (h, m)
            if start <= end:
                # Обычный интервал в пределах дня (например 09:00-18:00)
                if start <= current < end:
                    return True
            else:
                # Перекрывает полночь (например 23:00-07:00)
                if current >= start or current < end:
                    return True

        # Разовые интервалы
        for start_dt, end_dt in data.get("quiet_once", []):
            if start_dt <= now < end_dt:
                return True

        return False

    # ---------- Обработчики команд и сообщений ----------

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Приветствие, показ клавиатуры и запуск часовых напоминаний."""
        chat_id = update.effective_chat.id
        self.log.info("Пользователь %s вызвал /start", chat_id)

        reply_markup = self._build_main_keyboard()

        if update.message:
            await update.message.reply_text(
                "Добро пожаловать! Я помогу вам отслеживать, чем вы занимались каждый час.\n"
                "Выберите действие на клавиатуре ниже.",
                reply_markup=reply_markup,
            )

        # Планирование напоминаний (если JobQueue доступна)
        if context.job_queue:
            jobs = context.chat_data.get("jobs")
            if not jobs:
                now = datetime.now(self.tz)
                next_hour = (now.replace(minute=0, second=0, microsecond=0)
                             + timedelta(hours=1))
                delay = (next_hour - now).total_seconds()
                job = context.job_queue.run_repeating(
                    self.prompt_previous_hour,
                    interval=3600,
                    first=delay,
                    data={"chat_id": chat_id},
                    name=f"hourly_{chat_id}",
                )
                context.chat_data["jobs"] = [job]
                self.log.info("Запланированы часовые напоминания для чата %s", chat_id)
        else:
            self.log.warning("JobQueue не инициализирована – напоминания отключены")

    async def prompt_previous_hour(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Джоб: спросить пользователя, чем он занимался в прошлый час."""
        job = context.job
        if not job:
            return

        chat_id = job.data["chat_id"]
        now = datetime.now(self.tz).replace(minute=0, second=0, microsecond=0)

        # Если сейчас "тихий" интервал — просто молчим.
        if self._is_quiet_time(context, now):
            self.log.info("Чат %s в тихом интервале, вопрос пропускаем", chat_id)
            return

        start = now - timedelta(hours=1)
        end = now

        # сохраняем ожидание в chat_data
        context.chat_data["pending_log"] = PendingLog(start_time=start, end_time=end)

        text = (
            f"Чем вы занимались с {start.strftime('%H:%M')} до {end.strftime('%H:%M')}?\n"
            "Отправьте одним сообщением краткое описание."
        )

        await context.bot.send_message(chat_id=chat_id, text=text)

    async def handle_menu_log(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Пользователь нажал 'Зафиксировать прошедший час'."""
        now = datetime.now(self.tz).replace(minute=0, second=0, microsecond=0)
        start = now - timedelta(hours=1)
        end = now

        context.chat_data["pending_log"] = PendingLog(start_time=start, end_time=end)

        await update.message.reply_text(
            f"Ок, давайте зафиксируем прошедший час.\n"
            f"Чем вы занимались с {start.strftime('%H:%M')} до {end.strftime('%H:%M')}?\n"
            "Отправьте одним сообщением краткое описание.",
        )

    async def handle_menu_stats(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Показать статистику за сегодня с графиком."""
        user_id = update.effective_chat.id
        logs = self._get_today_logs(user_id)

        if not logs:
            await update.message.reply_text("За сегодня пока нет записей.")
            return

        summary = self._compute_summary_by_description(logs)
        try:
            buf = self._build_summary_chart(summary)
        except ValueError:
            await update.message.reply_text("Недостаточно данных для построения графика.")
            return

        caption_lines = ["Статистика за сегодня:"]
        for desc, hours in summary.items():
            caption_lines.append(f"- {desc}: {hours:.1f} ч")
        caption = "\n".join(caption_lines)

        await update.message.reply_photo(
            photo=InputFile(buf, filename="stats.png"),
            caption=caption,
        )

    async def handle_menu_export(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Экспорт всех записей пользователя в .ics и отправка файла."""
        user_id = update.effective_chat.id
        logs = self.storage.get_logs(user_id)

        if not logs:
            await update.message.reply_text("Пока нечего экспортировать – записей нет.")
            return

        path = self._export_logs_to_ics(logs)
        await update.message.reply_document(
            document=InputFile(path.open("rb"), filename=path.name),
            caption="Файл экспорта для импорта в Google Календарь.",
        )

    # ---------- Меню "тихих интервалов" ----------

    async def _show_quiet_list_for_delete(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Показать список тихих интервалов с inline-кнопками для удаления."""
        quiet_daily = context.chat_data.get("quiet_daily") or []
        quiet_once = context.chat_data.get("quiet_once") or []

        records = []
        lines = []
        idx = 1

        # Ежедневные интервалы
        for i, (sh, sm, eh, em) in enumerate(quiet_daily):
            records.append({"kind": "daily", "index": i})
            lines.append(f"{idx}) Ежедневно {sh:02d}:{sm:02d}-{eh:02d}:{em:02d}")
            idx += 1

        # Разовые интервалы (на сегодня)
        for j, (start_dt, end_dt) in enumerate(quiet_once):
            records.append({"kind": "once", "index": j})
            lines.append(
                f"{idx}) Сегодня {start_dt.strftime('%H:%M')}-"
                f"{end_dt.strftime('%H:%M')}"
            )
            idx += 1

        if not records:
            # нет интервалов — просто сообщаем и выходим в главное меню
            context.chat_data["quiet_state"] = {}
            await update.message.reply_text(
                "Сейчас тихих интервалов нет.",
                reply_markup=self._build_main_keyboard(),
            )
            return

        # сохраняем маппинг для удаления по номерам и по callback'у
        quiet_state = context.chat_data.get("quiet_state") or {}
        quiet_state["step"] = "delete_choose"
        quiet_state["delete_map"] = records
        context.chat_data["quiet_state"] = quiet_state

        list_text = "\n".join(lines)

        # Строим inline-клавиатуру: одна кнопка на каждый интервал
        inline_rows = []
        for i, line in enumerate(lines, start=1):
            label = line.split(") ", 1)[1] if ") " in line else line
            inline_rows.append(
                [InlineKeyboardButton(label, callback_data=f"quiet_del:{i}")]
            )

        inline_kb = InlineKeyboardMarkup(inline_rows)

        await update.message.reply_text(
            "Список тихих интервалов:\n"
            f"{list_text}\n\n"
            "Можно:\n"
            "• нажать на кнопку интервала ниже, чтобы удалить его;\n"
            "• или отправить номера интервалов через пробел, например: 1 3;\n"
            "• или отправить 0, чтобы ничего не удалять.",
            reply_markup=inline_kb,
        )


    async def handle_menu_quiet(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Пользователь нажал 'Тихие интервалы'."""
        # состояние настройки
        context.chat_data["quiet_state"] = {"step": "choose_type"}

        await update.message.reply_text(
            "Тихие интервалы — время, когда бот не будет спрашивать, чем вы занимались.\n"
            "Выберите вариант:",
            reply_markup=self._build_quiet_keyboard(),
        )


    async def handle_quiet_menu_choice(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Обработка выбора типа тихого интервала."""
        text = (update.message.text or "").strip()
        state = context.chat_data.get("quiet_state") or {}

        # Если пользователь нажал "Назад" — возвращаем основное меню
        if text == QUIET_BACK:
            context.chat_data["quiet_state"] = {}
            await update.message.reply_text(
                "Настройка тихих интервалов отменена.",
                reply_markup=self._build_main_keyboard(),
            )
            return

        if text == QUIET_REGULAR:
            state["step"] = "enter_interval"
            state["kind"] = "daily"
            context.chat_data["quiet_state"] = state
            await update.message.reply_text(
                "Укажите регулярный интервал в формате HH:MM-HH:MM.\n"
                "Например: 23:00-07:00 (сон каждый день).",
            )
            return

        if text == QUIET_TODAY:
            state["step"] = "enter_interval"
            state["kind"] = "once"
            context.chat_data["quiet_state"] = state
            await update.message.reply_text(
                "Укажите интервал только на сегодня в формате HH:MM-HH:MM.\n"
                "Например: 13:00-19:00.",
            )
            return

        # Если что-то странное — просто вернёмся к основному меню
        await update.message.reply_text(
            "Неизвестный вариант. Возвращаю основное меню.",
            reply_markup=self._build_main_keyboard(),
        )
        context.chat_data["quiet_state"] = {}

    async def handle_free_text(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """
        Обработка произвольного текста.

        Приоритет:
        1. Если пользователь в режиме выбора типа тихого интервала — разбираем выбор.
        2. Если пользователь в режиме ввода интервала — парсим HH:MM-HH:MM.
        3. Если пользователь в режиме удаления интервалов — удаляем по номеру.
        4. Если ждём описание прошедшего часа — сохраняем запись.
        5. Иначе — подсказываем про кнопки.
        """
        text = (update.message.text or "").strip()

        # Если пользователь явно нажал "🗑 Удалить интервалы" (или ввёл этот текст) —
        # всегда показываем список с кнопками, вне зависимости от состояния.
        if text == QUIET_DELETE:
            await self._show_quiet_list_for_delete(update, context)
            return

        quiet_state = context.chat_data.get("quiet_state") or {}

        # 1. Пользователь выбирает тип тихого интервала (после кнопки "Тихие интервалы")
        if quiet_state.get("step") == "choose_type":
            if text == QUIET_BACK:
                context.chat_data["quiet_state"] = {}
                await update.message.reply_text(
                    "Настройка тихих интервалов отменена.",
                    reply_markup=self._build_main_keyboard(),
                )
                return

            if text == QUIET_REGULAR:
                quiet_state["step"] = "enter_interval"
                quiet_state["kind"] = "daily"
                context.chat_data["quiet_state"] = quiet_state
                await update.message.reply_text(
                    "Укажите регулярный интервал в формате HH:MM-HH:MM.\n"
                    "Например: 23:00-07:00 (сон каждый день).",
                )
                return

            if text == QUIET_TODAY:
                quiet_state["step"] = "enter_interval"
                quiet_state["kind"] = "once"
                context.chat_data["quiet_state"] = quiet_state
                await update.message.reply_text(
                    "Укажите интервал только на сегодня в формате HH:MM-HH:MM.\n"
                    "Например: 13:00-19:00.",
                )
                return

            # Любой другой текст в этом состоянии — непонятен
            await update.message.reply_text(
                "Неизвестный вариант. Выберите один из пунктов на клавиатуре "
                "или нажмите «Назад».",
            )
            return

        # 2. Пользователь вводит сам интервал (после выбора регулярный/разовый)
        if quiet_state.get("step") == "enter_interval":
            parsed = self._parse_time_interval(text)
            if not parsed:
                await update.message.reply_text(
                    "Не удалось разобрать интервал. Укажите его в формате HH:MM-HH:MM.\n"
                    "Например: 23:00-07:00",
                )
                return

            sh, sm, eh, em = parsed
            kind = quiet_state.get("kind")

            if kind == "daily":
                daily = context.chat_data.get("quiet_daily") or []
                daily.append((sh, sm, eh, em))
                context.chat_data["quiet_daily"] = daily
                context.chat_data["quiet_state"] = {}
                await update.message.reply_text(
                    f"Добавлен ежедневный тихий интервал {sh:02d}:{sm:02d}-{eh:02d}:{em:02d}.\n"
                    "Во время него бот не будет задавать вопросы.",
                    reply_markup=self._build_main_keyboard(),
                )
                return

            if kind == "once":
                now = datetime.now(self.tz)
                start_dt = now.replace(hour=sh, minute=sm, second=0, microsecond=0)
                end_dt = now.replace(hour=eh, minute=em, second=0, microsecond=0)

                if end_dt <= start_dt:
                    await update.message.reply_text(
                        "Для разового интервала конец должен быть позже начала в тот же день.\n"
                        "Попробуйте ещё раз (формат HH:MM-HH:MM).",
                    )
                    return

                once_list = context.chat_data.get("quiet_once") or []
                once_list.append((start_dt, end_dt))
                context.chat_data["quiet_once"] = once_list
                context.chat_data["quiet_state"] = {}
                await update.message.reply_text(
                    f"Добавлен тихий интервал на сегодня {sh:02d}:{sm:02d}-{eh:02d}:{em:02d}.\n"
                    "Во время него бот не будет задавать вопросы.",
                    reply_markup=self._build_main_keyboard(),
                )
                return

            # Непонятный kind — сбрасываем состояние
            context.chat_data["quiet_state"] = {}
            await update.message.reply_text(
                "Что-то пошло не так при настройке тихих интервалов. "
                "Попробуйте ещё раз через кнопку.",
                reply_markup=self._build_main_keyboard(),
            )
            return

        # 3. Пользователь выбирает, что удалить
        if quiet_state.get("step") == "delete_choose":
            if text == "0":
                context.chat_data["quiet_state"] = {}
                await update.message.reply_text(
                    "Удаление отменено.",
                    reply_markup=self._build_main_keyboard(),
                )
                return

            parts = text.replace(",", " ").split()
            nums: List[int] = []
            for p in parts:
                if p.isdigit():
                    n = int(p)
                    if n > 0:
                        nums.append(n)

            nums = sorted(set(nums))
            delete_map = quiet_state.get("delete_map") or []
            if not nums:
                await update.message.reply_text(
                    "Не удалось распознать номера интервалов. "
                    "Отправьте номера через пробел, например: 1 3\n"
                    "Или 0, чтобы отменить.",
                )
                return

            quiet_daily = context.chat_data.get("quiet_daily") or []
            quiet_once = context.chat_data.get("quiet_once") or []

            deleted_labels: List[str] = []
            daily_to_delete: List[int] = []
            once_to_delete: List[int] = []

            for n in nums:
                idx0 = n - 1
                if 0 <= idx0 < len(delete_map):
                    rec = delete_map[idx0]
                    kind = rec["kind"]
                    orig_index = rec["index"]
                    if kind == "daily" and 0 <= orig_index < len(quiet_daily):
                        sh, sm, eh, em = quiet_daily[orig_index]
                        daily_to_delete.append(orig_index)
                        deleted_labels.append(
                            f"Ежедневно {sh:02d}:{sm:02d}-{eh:02d}:{em:02d}"
                        )
                    elif kind == "once" and 0 <= orig_index < len(quiet_once):
                        start_dt, end_dt = quiet_once[orig_index]
                        once_to_delete.append(orig_index)
                        deleted_labels.append(
                            f"Сегодня {start_dt.strftime('%H:%M')}-"
                            f"{end_dt.strftime('%H:%M')}"
                        )

            # Удаляем с конца, чтобы индексы не съезжали
            if daily_to_delete:
                daily_to_delete.sort(reverse=True)
                for i in daily_to_delete:
                    del quiet_daily[i]
                context.chat_data["quiet_daily"] = quiet_daily

            if once_to_delete:
                once_to_delete.sort(reverse=True)
                for i in once_to_delete:
                    del quiet_once[i]
                context.chat_data["quiet_once"] = quiet_once

            context.chat_data["quiet_state"] = {}

            if deleted_labels:
                msg = "Удалены интервалы:\n" + "\n".join(f"- {s}" for s in deleted_labels)
            else:
                msg = "Ничего не было удалено."

            await update.message.reply_text(
                msg,
                reply_markup=self._build_main_keyboard(),
            )
            return

        # 4. Ожидание описания прошедшего часа
        pending: Optional[PendingLog] = context.chat_data.get("pending_log")
        if pending:
            user_id = update.effective_chat.id
            log = ActivityLog(
                id=None,
                user_id=user_id,
                start_time=pending.start_time,
                end_time=pending.end_time,
                description=text,
            )
            self.storage.add_log(log)
            context.chat_data.pop("pending_log", None)
            await update.message.reply_text("Записал 👍")
            return

        # 5. Остальной текст — просто подсказка
        await update.message.reply_text(
            "Если хотите зафиксировать прошедший час – нажмите кнопку "
            f"«{BTN_LOG}» на клавиатуре.\n"
            "Также доступны статистика, экспорт и настройка тихих интервалов.",
        )

    async def handle_quiet_delete_callback(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Обработка нажатия inline-кнопки удаления конкретного интервала."""
        query = update.callback_query
        await query.answer()

        data = query.data or ""
        # формат: "quiet_del:<n>"
        try:
            _, num_s = data.split(":", 1)
            n = int(num_s)
        except Exception:
            await query.edit_message_reply_markup(reply_markup=None)
            await query.message.reply_text(
                "Не удалось распознать интервал. Попробуйте ещё раз через меню.",
                reply_markup=self._build_main_keyboard(),
            )
            return

        quiet_state = context.chat_data.get("quiet_state") or {}
        delete_map = quiet_state.get("delete_map") or []

        idx0 = n - 1
        if not (0 <= idx0 < len(delete_map)):
            await query.edit_message_reply_markup(reply_markup=None)
            await query.message.reply_text(
                "Интервал уже изменён или не найден. "
                "Если нужно, откройте меню тихих интервалов заново.",
                reply_markup=self._build_main_keyboard(),
            )
            context.chat_data["quiet_state"] = {}
            return

        rec = delete_map[idx0]

        quiet_daily = context.chat_data.get("quiet_daily") or []
        quiet_once = context.chat_data.get("quiet_once") or []

        deleted_label = None

        if rec["kind"] == "daily":
            orig_index = rec["index"]
            if 0 <= orig_index < len(quiet_daily):
                sh, sm, eh, em = quiet_daily[orig_index]
                deleted_label = f"Ежедневно {sh:02d}:{sm:02d}-{eh:02d}:{em:02d}"
                del quiet_daily[orig_index]
                context.chat_data["quiet_daily"] = quiet_daily
        elif rec["kind"] == "once":
            orig_index = rec["index"]
            if 0 <= orig_index < len(quiet_once):
                start_dt, end_dt = quiet_once[orig_index]
                deleted_label = (
                    f"Сегодня {start_dt.strftime('%H:%M')}-{end_dt.strftime('%H:%M')}"
                )
                del quiet_once[orig_index]
                context.chat_data["quiet_once"] = quiet_once

        # После одноразового удаления очищаем состояние
        context.chat_data["quiet_state"] = {}

        # Убираем inline-клавиатуру у старого сообщения
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            # если сообщение уже нельзя редактировать — просто игнорируем
            pass

        if deleted_label:
            await query.message.reply_text(
                f"Удалён интервал: {deleted_label}",
                reply_markup=self._build_main_keyboard(),
            )
        else:
            await query.message.reply_text(
                "Интервал уже был удалён или не найден.",
                reply_markup=self._build_main_keyboard(),
            )

    # ---------- Запуск ----------

    def run(self) -> None:
        """Запустить бота (режим polling) с аккуратной остановкой по Ctrl+C."""
        self.log.info("Запускаю бота PlannerTasks… Нажмите Ctrl+C для остановки.")
        try:
            # close_loop=False — чтобы не рушить event loop и не получать
            # "Event loop is closed" и "Task was destroyed but it is pending".
            self.application.run_polling(close_loop=False)
        except KeyboardInterrupt:
            self.log.info("Остановка бота по Ctrl+C.")
        except TimedOut:
            # Иногда при остановке может прилетать TimedOut от getUpdates —
            # это нормальная ситуация, не считаем её ошибкой.
            self.log.info("Остановка бота: таймаут при завершении (игнорируем).")


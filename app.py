from __future__ import annotations

"""
Точка входа для бота учёта активности PlannerTasks.

Здесь только «склейка»:
- читаем конфигурацию,
- создаём хранилище,
- создаём экземпляр бота и запускаем его.

Вся логика Telegram-бота живёт в файле ``telegram_bot.py``.
"""

import logging

from config import Config
from storage.sqlite_storage import SQLiteStorage
from telegram_bot import PlannerTasksBot


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    config = Config()
    if not config.token:
        raise RuntimeError(
            "Не указан токен бота. Установите TELEGRAM_BOT_TOKEN в переменных среды "
            "или впишите токен прямо в config.Config.token."
        )

    # создаём хранилище и передаём его в бота
    storage = SQLiteStorage(config.db_path)

    bot = PlannerTasksBot(config=config, storage=storage)
    bot.run()


if __name__ == "__main__":
    main()

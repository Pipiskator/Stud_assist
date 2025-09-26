# main.py

import os
import asyncio
from aiogram import Bot, Dispatcher, Router
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.filters import BaseFilter
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from dotenv import load_dotenv
import logging
import time
import subprocess
import sys
from threading import Thread
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

from doc_to_chroma import doc_to_chroma_main

# === Логирование === #
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# === Загрузка переменных окружения === #
load_dotenv()

# === Импорты из модулей === #
from handlers.main_mode import main_router, init_db
from handlers.llm_mode import llm_router

# === FSM для режимов === #
class BotMode(StatesGroup):
    main_mode = State()
    llm_mode = State()

# === Фильтр по режиму === #
class CurrentModeFilter(BaseFilter):
    def __init__(self, mode: str):
        self.mode = mode  # 'main' or 'llm'

    async def __call__(self, message: Message, state: FSMContext):
        current_state = await state.get_state()
        if self.mode == "main" and current_state == BotMode.main_mode:
            return True
        elif self.mode == "llm" and current_state == BotMode.llm_mode:
            return True
        return False

# === Главное меню === #
def main_menu_kb():
    kb = ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text="📅 Запись")],

        [KeyboardButton(text="❓ Задать вопрос")]
    ], resize_keyboard=True)
    return kb

# === Роутер для кнопок переключения режимов === #
switch_router = Router()

@switch_router.message(lambda m: m.text == "📅 Запись")
async def switch_to_booking(message: Message, state: FSMContext):
    await state.set_state(BotMode.main_mode)
    await message.answer("Вы в режиме записи на консультацию.", reply_markup=ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📅 Записаться")],
            [KeyboardButton(text="📖 Мои записи"), KeyboardButton(text="❌ Отменить запись")],
            [KeyboardButton(text="↩️ Назад в меню")]
        ], resize_keyboard=True
    ))


@switch_router.message(lambda m: m.text == "❓ Задать вопрос")
async def switch_to_llm(message: Message, state: FSMContext):
    await state.set_state(BotMode.llm_mode)
    await message.answer("Вы в режиме вопросов. Задайте ваш вопрос:", reply_markup=ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="↩️ Назад в меню")]],
        resize_keyboard=True
    ))

@switch_router.message(lambda m: m.text == "↩️ Назад в меню")
async def go_back_to_menu(message: Message, state: FSMContext):
    await state.set_state(BotMode.main_mode)
    await message.answer("Выберите действие:", reply_markup=main_menu_kb())

# === Привязка фильтров к роутерам === #
# main_router.message.filter(CurrentModeFilter(mode="main"))
# llm_router.message.filter(CurrentModeFilter(mode="llm"))



# --- Наблюдатель за файлами --- #
WATCHED_FOLDERS = ['loaded docs', 'new docs']

# Путь к директории проекта
PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))

# Пути к скриптам
LLM_MODE_PATH = os.path.join(PROJECT_DIR, "handlers", "llm_mode.py")
DOC_TO_CHROMA_PATH = os.path.join(PROJECT_DIR, "handlers", "doc_to_chroma.py")
import threading
class DocsChangeHandler(FileSystemEventHandler):
    def __init__(self):
        self.processing = False
        self.debounce_timer = None

    def _handle_change(self):
        if self.processing:
            return
        self.processing = True
        try:
            print("🔄 Запуск doc_to_chroma.py...")
            doc_to_chroma_main()

            print("🔄 Перезапуск modes/llm_mode.py...")
            subprocess.run(
                [sys.executable, "llm_mode.py"],
                cwd=os.path.join(PROJECT_DIR, "handlers"),
                check=True
            )

            print("✅ Система успешно обновлена.")
        except subprocess.CalledProcessError as e:
            print(f"❌ Ошибка при выполнении скрипта: {e}")
        finally:
            self.processing = False

    def _debounced_handle(self):
        if self.debounce_timer:
            self.debounce_timer.cancel()
        self.debounce_timer = threading.Timer(1.0, self._handle_change)
        self.debounce_timer.start()

    def on_modified(self, event):
        if not event.is_directory and any(folder in event.src_path for folder in WATCHED_FOLDERS):
            print(f"📁 Обнаружено изменение: {event.src_path}")
            self._debounced_handle()

    def on_created(self, event):
        self.on_modified(event)

    def on_deleted(self, event):
        self.on_modified(event)

def start_watcher():
    event_handler = DocsChangeHandler()
    observer = Observer()
    for folder in WATCHED_FOLDERS:
        if not os.path.exists(folder):
            os.makedirs(folder)
        observer.schedule(event_handler, path=folder, recursive=True)
    observer.start()
    print("Наблюдатель запущен. Ожидание изменений в папках...")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        observer.stop()
    observer.join()

# === Main === #
async def main():
    await init_db()
    bot = Bot(token=os.getenv("BOT_TOKEN"))
    dp = Dispatcher()

    # Подключение роутеров
    dp.include_router(switch_router)
    dp.include_router(main_router)
    dp.include_router(llm_router)

    @dp.message(CommandStart())
    async def cmd_start(message: Message, state: FSMContext):
        await state.set_state(BotMode.main_mode)
        await message.answer("Выберите действие:", reply_markup=main_menu_kb())

    logger.info("🤖 Бот запущен...")
    await dp.start_polling(bot)

# === Запуск бота и наблюдателя === #
if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO)

    # Запуск наблюдателя в отдельном потоке
    watcher_thread = Thread(target=start_watcher, daemon=True)
    watcher_thread.start()

    # Запуск бота
    asyncio.run(main())
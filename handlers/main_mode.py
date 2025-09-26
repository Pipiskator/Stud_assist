# handlers/main_mode.py

from aiogram import Router
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
import asyncpg
import asyncio
import os
from datetime import datetime, date, timedelta
import logging

# === Логирование === #
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# === FSM состояния === #
class BookingStates(StatesGroup):
    waiting_for_date = State()
    waiting_for_time = State()
    cancel_waiting_for_date = State()

# === Подключение к БД === #
db_pool = None

async def init_db():
    global db_pool
    try:
        db_pool = await asyncpg.create_pool(
            host=os.getenv("DB_HOST"),
            port=os.getenv("DB_PORT"),
            user=os.getenv("DB_USER"),
            password=os.getenv("DB_PASSWORD"),
            database=os.getenv("DB_NAME")
        )
        logger.info("✅ Успешно подключились к базе данных")
    except Exception as e:
        logger.error(f"❌ Ошибка при подключении к БД: {e}")

async def get_db():
    return db_pool

# === Автоматическое добавление пользователя === #
async def add_user_if_not_exists(user_id, first_name, role='client'):
    pool = await get_db()
    async with pool.acquire() as conn:
        exists = await conn.fetchval("SELECT 1 FROM users WHERE id = $1", user_id)
        if not exists:
            email = f"{user_id}@example.com"
            password_hash = "temp_hash"
            await conn.execute("""
                INSERT INTO users (id, email, password_hash, first_name, role)
                VALUES ($1, $2, $3, $4, $5)
            """, user_id, email, password_hash, first_name, role)
            logger.info(f"✅ Пользователь {user_id} добавлен в БД")

# === Главное меню с кнопками === #
def main_menu_kb():
    kb = ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text="📅 Записаться")],
        [KeyboardButton(text="📖 Мои записи"), KeyboardButton(text="❌ Отменить запись")],
        [KeyboardButton(text="↩️ Назад в меню")]
    ], resize_keyboard=True)
    return kb

# === Клавиатура: календарь === #
def generate_calendar(user_id: int, selected_date=None):
    now = datetime.now()
    if selected_date:
        now = selected_date
    markup = InlineKeyboardMarkup(inline_keyboard=[])
    header = [InlineKeyboardButton(text=now.strftime("%B %Y"), callback_data="select_month")]
    markup.inline_keyboard.append(header)
    days_row = [InlineKeyboardButton(text=d, callback_data="ignore") for d in ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']]
    markup.inline_keyboard.append(days_row)
    first_day = now.replace(day=1)
    starting_weekday = first_day.weekday()
    current = first_day
    week = []
    for _ in range(starting_weekday):
        week.append(InlineKeyboardButton(text=" ", callback_data="ignore"))
    while current.month == now.month:
        week.append(InlineKeyboardButton(
            text=str(current.day),
            callback_data=f"date_{current.date()}"
        ))
        if len(week) == 7:
            markup.inline_keyboard.append(week)
            week = []
        current += timedelta(days=1)
    if week:
        while len(week) < 7:
            week.append(InlineKeyboardButton(text=" ", callback_data="ignore"))
        markup.inline_keyboard.append(week)
    prev_month = (now.replace(day=1) - timedelta(days=1)).replace(day=1)
    next_month = (now.replace(day=1) + timedelta(days=32)).replace(day=1)
    nav_buttons = [
        InlineKeyboardButton(text="⬅️", callback_data=f"cal_prev_{prev_month.strftime('%Y-%m')}"),
        InlineKeyboardButton(text="➡️", callback_data=f"cal_next_{next_month.strftime('%Y-%m')}")
    ]
    markup.inline_keyboard.append(nav_buttons)
    return markup

# === Генерация доступного времени === #
async def generate_available_times(db_pool, date_str):
    default_slots = ["10:00", "11:00", "12:00", "13:00", "14:00", "15:00", "16:00", "17:00"]
    parsed_date = date.fromisoformat(date_str)
    async with db_pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT consultation_time FROM consultations WHERE consultation_date = $1",
            parsed_date
        )
        booked = [row['consultation_time'].strftime("%H:%M") for row in rows]
    available_slots = [t for t in default_slots if t not in booked]
    if not available_slots:
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Записей на этот месяц нет", callback_data="ignore")]])
    buttons = []
    for t in default_slots:
        if t in booked:
            buttons.append([InlineKeyboardButton(text=f"❌ {t}", callback_data="ignore")])
        else:
            buttons.append([InlineKeyboardButton(text=t, callback_data=f"time_{t}")])
    buttons.append([InlineKeyboardButton(text="↩️ Назад", callback_data="action_back")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

# === Выбор месяца из выпадающего списка === #
def generate_month_selector():
    months = {
        1: "Январь", 2: "Февраль", 3: "Март", 4: "Апрель",
        5: "Май", 6: "Июнь", 7: "Июль", 8: "Август",
        9: "Сентябрь", 10: "Октябрь", 11: "Ноябрь", 12: "Декабрь"
    }
    current_year = datetime.now().year
    keyboard = []
    for year_offset in [-1, 0, 1]:
        year = current_year + year_offset
        row = []
        for month_num in range(1, 13):
            if year_offset == -1 and (month_num > datetime.now().month):
                continue
            if year_offset == 1 and (month_num < datetime.now().month):
                continue
            btn_text = f"{months[month_num]} {year}"
            btn_data = f"month_select_{year}-{month_num:02d}-01"
            row.append(InlineKeyboardButton(text=btn_text, callback_data=btn_data))
            if len(row) == 3:
                keyboard.append(row)
                row = []
        if row:
            keyboard.append(row)
    keyboard.append([InlineKeyboardButton(text="↩️ Назад", callback_data="action_back_to_calendar")])
    return InlineKeyboardMarkup(inline_keyboard=keyboard)

# === Роутер и обработчики === #
main_router = Router()

# @main_router.message(lambda m: m.text == "/start")
# async def cmd_start(message: Message, state: FSMContext):
#     await state.clear()
#     await message.answer("Выберите действие:", reply_markup=main_menu_kb())

@main_router.message(lambda m: m.text == "🤖 Авто-старт")
async def auto_start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Выберите действие:", reply_markup=main_menu_kb())

@main_router.message(lambda m: m.text == "📅 Записаться")
async def start_booking(message: Message, state: FSMContext):
    user_id = message.from_user.id
    first_name = message.from_user.first_name or "Неизвестный"
    await add_user_if_not_exists(user_id, first_name, role='client')
    await message.answer("Выберите дату:", reply_markup=generate_calendar(user_id))
    await state.set_state(BookingStates.waiting_for_date)

@main_router.callback_query(lambda c: c.data.startswith("cal_prev_") or c.data.startswith("cal_next_"))
async def navigate_calendar(callback: CallbackQuery):
    action, month_str = callback.data.split("_")[1], callback.data.split("_")[2]
    year, month = map(int, month_str.split("-"))
    new_month = datetime(year, month, 1)
    if action == "prev":
        new_month = (new_month - timedelta(days=1)).replace(day=1)
    elif action == "next":
        new_month = (new_month + timedelta(days=32)).replace(day=1)
    await callback.message.edit_text("Выберите дату:", reply_markup=generate_calendar(callback.from_user.id, new_month))

@main_router.callback_query(lambda c: c.data == "select_month")
async def open_month_selector(callback: CallbackQuery):
    await callback.message.edit_text("Выберите месяц:", reply_markup=generate_month_selector())

@main_router.callback_query(lambda c: c.data.startswith("month_select_"))
async def select_month_from_list(callback: CallbackQuery, state: FSMContext):
    date_str = callback.data.split("_")[2]
    selected_date = datetime.strptime(date_str, "%Y-%m-%d")
    await callback.message.edit_text("Выберите дату:", reply_markup=generate_calendar(callback.from_user.id, selected_date))

@main_router.callback_query(lambda c: c.data == "action_back_to_calendar")
async def back_to_calendar(callback: CallbackQuery):
    await callback.message.edit_text("Выберите дату:", reply_markup=generate_calendar(callback.from_user.id))

@main_router.callback_query(lambda c: c.data.startswith("date_"))
async def select_date(callback: CallbackQuery, state: FSMContext):
    date_str = callback.data.split("_")[1]
    await state.update_data(date=date_str)
    pool = await get_db()
    time_kb = await generate_available_times(pool, date_str)
    await callback.message.edit_text("Выберите время:", reply_markup=time_kb)
    await state.set_state(BookingStates.waiting_for_time)

@main_router.callback_query(lambda c: c.data.startswith("time_"))
async def select_time(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    if "date" not in data:
        logger.warning("⚠️ Дата не найдена в состоянии")
        await callback.message.answer("❌ Выберите дату сначала.")
        await state.clear()
        return
    time_str = callback.data.split("_")[1]
    selected_date = data["date"]
    try:
        parsed_date = datetime.strptime(selected_date, "%Y-%m-%d").date()
        parsed_time = datetime.strptime(time_str, "%H:%M").time()
    except ValueError as ve:
        logger.error(f"Ошибка парсинга даты или времени: {ve}")
        await callback.message.answer("❌ Не удалось распознать дату или время.")
        return
    psychologist_id = 1
    client_id = callback.from_user.id
    client_first_name = callback.from_user.first_name or "Неизвестный"
    await add_user_if_not_exists(client_id, client_first_name, role='client')
    pool = await get_db()
    try:
        async with pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO consultations 
                (psychologist_id, client_id, consultation_date, consultation_time, status)
                VALUES ($1, $2, $3, $4, 'scheduled')
            """, psychologist_id, client_id, parsed_date, parsed_time)
        await callback.message.edit_text(f"Вы записаны на {parsed_date} в {time_str}")
        logger.info(f"Запись: {callback.from_user.full_name} → {parsed_date} {time_str}")
    except Exception as e:
        logger.error(f"❌ Ошибка при сохранении записи: {e}")
        await callback.message.answer("❌ Произошла ошибка при записи. Попробуйте снова.")
    finally:
        await state.clear()
        await callback.message.answer("Выберите действие:", reply_markup=main_menu_kb())

@main_router.callback_query(lambda c: c.data == "action_back")
async def go_back(callback: CallbackQuery, state: FSMContext):
    current_state = await state.get_state()
    if current_state == BookingStates.waiting_for_time:
        await state.set_state(BookingStates.waiting_for_date)
        await callback.message.edit_text("Выберите дату:", reply_markup=generate_calendar(callback.from_user.id))
    elif current_state == BookingStates.waiting_for_date:
        await state.clear()
        await callback.message.answer("Выберите действие:", reply_markup=main_menu_kb())
    elif current_state == BookingStates.cancel_waiting_for_date:
        await state.clear()
        await callback.message.answer("Выберите действие:", reply_markup=main_menu_kb())

# === /my_consultations — показывает свои записи === #
@main_router.message(lambda m: m.text == "📖 Мои записи")
async def my_consultations(message: Message):
    client_id = message.from_user.id
    pool = await get_db()
    try:
        async with pool.acquire() as conn:
            records = await conn.fetch("""
                SELECT * FROM consultations
                WHERE client_id = $1 AND status = 'scheduled'
                ORDER BY consultation_date, consultation_time
            """, client_id)
        if not records:
            await message.answer("📅 У вас нет активных записей.")
            return
        response = "📅 Ваши записи:\n"
        for r in records:
            date_str = r['consultation_date'].strftime("%d.%m.%Y")
            time_str = r['consultation_time'].strftime("%H:%M")
            response += f"- {date_str} в {time_str}\n"
        await message.answer(response)
    except Exception as e:
        logger.error(f"❌ Ошибка при получении записей: {e}")
        await message.answer("❌ Не удалось загрузить ваши записи.")

# === /cancel_consultation — отмена записи === #
@main_router.message(lambda m: m.text == "❌ Отменить запись")
async def cancel_consultation_start(message: Message, state: FSMContext):
    client_id = message.from_user.id
    pool = await get_db()
    try:
        async with pool.acquire() as conn:
            records = await conn.fetch("""
                SELECT * FROM consultations
                WHERE client_id = $1 AND status = 'scheduled'
                ORDER BY consultation_date, consultation_time
            """, client_id)
        if not records:
            await message.answer("❌ У вас нет записей для отмены.")
            return
        keyboard = []
        for idx, r in enumerate(records):
            date_str = r['consultation_date'].strftime("%d.%m.%Y")
            time_str = r['consultation_time'].strftime("%H:%M")
            keyboard.append([InlineKeyboardButton(text=f"{date_str} {time_str}", callback_data=f"cancel_idx_{idx}")])
        keyboard.append([InlineKeyboardButton(text="↩️ Назад", callback_data="action_back")])
        await message.answer("Выберите запись для отмены:", reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard))
        await state.update_data(records=records)
        await state.set_state(BookingStates.cancel_waiting_for_date)
    except Exception as e:
        logger.error(f"❌ Ошибка при получении записей: {e}")
        await message.answer("❌ Не удалось загрузить ваши записи.")

@main_router.callback_query(lambda c: c.data.startswith("cancel_idx_"))
async def confirm_cancel(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    index = int(callback.data.split("_")[2])
    records = data.get("records")
    if not records or index >= len(records):
        await callback.message.answer("❌ Запись не найдена.")
        return
    record = records[index]
    await state.update_data(record_to_cancel=record)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Подтвердить", callback_data="confirm_cancel_yes")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="action_back")]
    ])
    date_str = record['consultation_date'].strftime("%d.%m.%Y")
    time_str = record['consultation_time'].strftime("%H:%M")
    await callback.message.edit_text(f"Вы уверены, что хотите отменить запись на {date_str} в {time_str}?", reply_markup=kb)

@main_router.callback_query(lambda c: c.data == "confirm_cancel_yes")
async def perform_cancel(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    record = data.get("record_to_cancel")
    if not record:
        await callback.message.answer("❌ Не удалось найти запись для отмены.")
        return
    pool = await get_db()
    try:
        async with pool.acquire() as conn:
            await conn.execute("""
                UPDATE consultations SET status = 'cancelled'
                WHERE id = $1
            """, record['id'])
        await callback.message.edit_text("✅ Запись успешно отменена.")
        await asyncio.sleep(1)
        await callback.message.answer("Выберите действие:", reply_markup=main_menu_kb())
    except Exception as e:
        logger.error(f"❌ Ошибка при отмене записи: {e}")
        await callback.message.answer("❌ Не удалось отменить запись.")
    finally:
        await state.clear()
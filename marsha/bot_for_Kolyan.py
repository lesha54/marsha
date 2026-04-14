# bot_for_Kolyan.py
import asyncio
import os
import re
import json
import uuid
from datetime import datetime, timedelta

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton, FSInputFile, BotCommand
from aiogram.utils.keyboard import InlineKeyboardBuilder
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeout

# ================= НАСТРОЙКИ =================
BOT_TOKEN = "7119492324:AAH5I0Cjn4lsFN6Ge2uSDj0WLBzkcrROVlo"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(SCRIPT_DIR, "users_data.json")

# ================= ИНИЦИАЛИЗАЦИЯ =================
bot = Bot(token=BOT_TOKEN)
storage = MemoryStorage()
dp = Dispatcher(storage=storage)

# ================= ДАННЫЕ =================
DATA = {"settings": {}, "profiles": {}}
ACTIVE_LOOPS = {}

def load_data():
    global DATA
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if "settings" not in loaded: loaded["settings"] = {}
            if "profiles" not in loaded: loaded["profiles"] = {}
            DATA = loaded
        except Exception: DATA = {"settings": {}, "profiles": {}}
    else:
        DATA = {"settings": {}, "profiles": {}}

def save_data():
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(DATA, f, ensure_ascii=False, indent=2)
    except Exception as e: print(f"❌ Ошибка записи: {e}")

def get_settings(chat_id):
    uid = str(chat_id)
    defaults = {
        "site": "globusbus", "route": "minsk_stolin",
        "departure": "Минск", "arrival": "Столин",
        "date": "", "time_start": 10, "time_end": 15,
        "auto_book_start": 8, "monitoring": False, 
        "auto_book": False, "active_profile": None,
        "extra_routes": []  # 🔹 Для мониторинга нескольких маршрутов
    }
    if uid not in DATA["settings"]:
        DATA["settings"][uid] = defaults.copy()
    else:
        for k, v in defaults.items():
            if k not in DATA["settings"][uid]: DATA["settings"][uid][k] = v
        for k in ["time_start", "time_end", "auto_book_start"]:
            if k in DATA["settings"][uid]:
                try: DATA["settings"][uid][k] = int(DATA["settings"][uid][k])
                except: DATA["settings"][uid][k] = defaults[k]
    return DATA["settings"][uid]

def update_settings(chat_id, **kwargs):
    s = get_settings(chat_id)
    for k in ["time_start", "time_end", "auto_book_start"]:
        if k in kwargs: kwargs[k] = int(kwargs[k])
    s.update(kwargs)
    save_data()

def should_auto_book(settings):
    if not settings.get("auto_book", False): return False
    return datetime.now().hour >= int(settings.get("auto_book_start", 0))

def create_profile(chat_id, name, phone, password):
    uid = str(chat_id)
    pid = str(uuid.uuid4())
    DATA["profiles"].setdefault(uid, {})[pid] = {"name": name, "phone": phone, "password": password}
    get_settings(chat_id)["active_profile"] = pid
    save_data()
    return pid

def get_active_profile(chat_id):
    uid = str(chat_id)
    pid = get_settings(chat_id).get("active_profile")
    return DATA.get("profiles", {}).get(uid, {}).get(pid, {}) if pid else {}

# ================= FSM =================
class AppStates(StatesGroup):
    creating_profile_name = State()
    creating_profile_phone = State()
    creating_profile_pass = State()
    setting_date_manual = State()
    setting_auto_start = State()
    editing_profile_name = State()
    editing_profile_phone = State()
    editing_profile_pass = State()

# ================= КЛАВИАТУРЫ =================
def get_header_text(chat_id):
    s = get_settings(chat_id)
    prof = get_active_profile(chat_id)
    prof_name = prof.get("name", "Не выбран")
    site = "🌐 GlobusBus" if s.get("site") == "globusbus" else "🌐 Baranovichi"
    route = f"{s.get('departure', '?')} → {s.get('arrival', '?')}"
    time = f"{int(s.get('time_start',10)):02d}:00 - {int(s.get('time_end',15)):02d}:00"
    extra = f" (+{len(s.get('extra_routes', []))} доп.)" if s.get('extra_routes') else ""
    mon_icon = "🟢" if s.get("monitoring") else "🔴"
    return f"📋 Главное меню {mon_icon}\n👤 Профиль: <code>{prof_name}</code>\n{site}{extra}\n🛣 <code>{route}</code>\n⏰ <code>{time}</code>"

def main_menu_kb(chat_id):
    s = get_settings(chat_id)
    site_name = "🌐 GlobusBus" if s.get("site") == "globusbus" else "🌐 Baranovichi"
    auto_icon = "✅" if s.get("auto_book") else "❌"
    auto_start = int(s.get("auto_book_start", 8))

    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text=site_name, callback_data="select_site"),
          InlineKeyboardButton(text=f"🛣 Маршрут", callback_data="select_route"))
    b.row(InlineKeyboardButton(text=f"⏱ Автобронь с: {auto_start:02d}:00", callback_data="set_auto_start"),
          InlineKeyboardButton(text=f"🤖 Автобронь {auto_icon}", callback_data="toggle_auto"))
    b.row(InlineKeyboardButton(text="⚙️ Настройки", callback_data="open_settings"),
          InlineKeyboardButton(text="👤 Профили", callback_data="manage_profiles"))
    b.row(InlineKeyboardButton(text=f"▶️ Старт", callback_data="start_monitor"),
          InlineKeyboardButton(text="⏹ Стоп", callback_data="stop_monitor"))
    return b.as_markup()

def site_kb():
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="🌐 GlobusBus (Столин)", callback_data="site_globusbus"))
    b.row(InlineKeyboardButton(text="🌐 Baranovichi Express", callback_data="site_baranovichi"))
    b.row(InlineKeyboardButton(text="🔙 Назад", callback_data="main_menu"))
    return b.as_markup()

def route_kb(site):
    b = InlineKeyboardBuilder()
    if site == "baranovichi":
        b.row(InlineKeyboardButton(text="🚍 Барановичи → Минск", callback_data="route_baran_minsk"))
        b.row(InlineKeyboardButton(text="🚍 Минск → Барановичи", callback_data="route_minsk_baran"))
    else:
        b.row(InlineKeyboardButton(text="🚌 Минск → Столин", callback_data="route_minsk_stolin"))
        b.row(InlineKeyboardButton(text="🚌 Столин → Минск", callback_data="route_stolin_minsk"))
    b.row(InlineKeyboardButton(text="🔙 Назад", callback_data="main_menu"))
    return b.as_markup()

def settings_kb(chat_id):
    s = get_settings(chat_id)
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text=f"📅 Дата: {s.get('date') or 'Не задана'}", callback_data="set_date"))
    b.row(InlineKeyboardButton(text=f"⏰ Поиск: {int(s.get('time_start',10)):02d}:00 - {int(s.get('time_end',15)):02d}:00", callback_data="set_time"))
    b.row(InlineKeyboardButton(text="🔙 Главное меню", callback_data="main_menu"))
    return b.as_markup()

def hour_kb():
    b = InlineKeyboardBuilder()
    for h in range(24): b.row(InlineKeyboardButton(text=f"{h:02d}:00", callback_data=f"hour_{h}"))
    b.row(InlineKeyboardButton(text="✅ Готово", callback_data="main_menu"))
    return b.as_markup()

def time_kb():
    b = InlineKeyboardBuilder()
    for h in range(6, 23): b.row(InlineKeyboardButton(text=f"{h:02d}:00", callback_data=f"time_{h:02d}"))
    b.row(InlineKeyboardButton(text="✅ Готово", callback_data="time_done"))
    b.row(InlineKeyboardButton(text="🔙 Назад", callback_data="open_settings"))
    return b.as_markup()

def profile_menu_kb(chat_id):
    uid = str(chat_id)
    profiles = DATA.get("profiles", {}).get(uid, {})
    b = InlineKeyboardBuilder()
    for pid, p in profiles.items():
        active = get_settings(chat_id).get("active_profile") == pid
        text = f"{'✅ ' if active else ''}{p['name']}"
        b.row(
            InlineKeyboardButton(text=text, callback_data=f"prof_select:{pid}"),
            InlineKeyboardButton(text="✏️", callback_data=f"prof_edit:{pid}"),
            InlineKeyboardButton(text="🗑", callback_data=f"prof_del:{pid}")
        )
    b.row(InlineKeyboardButton(text="➕ Создать новый", callback_data="prof_create"))
    b.row(InlineKeyboardButton(text="🔙 Назад", callback_data="main_menu"))
    return b.as_markup()

# ================= ДИАГНОСТИКА =================
async def handle_error(chat_id, step: str, e: Exception, send_func, page=None):
    err_msg = str(e)
    ts = int(datetime.now().timestamp())
    debug_path = os.path.join(SCRIPT_DIR, f"debug_{chat_id}_{ts}.png")
    if page:
        try: await page.screenshot(path=debug_path, full_page=True)
        except: pass
    print(f"❌ Ошибка на шаге '{step}': {err_msg}")
    caption = f"❌ Сбой на шаге: <code>{step}</code>\n<pre>{err_msg[:400]}</pre>"
    if os.path.exists(debug_path):
        try: await send_func(caption, photo_path=debug_path)
        except: pass
    else:
        try: await send_func(caption)
        except: pass
    return False

# ================= МОНИТОРИНГ: СТОЛИН =================
async def run_stolin(chat_id, settings, profile, send_func):
    dep, arr, date = settings.get("departure", ""), settings.get("arrival", ""), settings.get("date", "")
    t_start, t_end = int(settings.get("time_start", 10)), int(settings.get("time_end", 15))
    if not all([dep, arr, date]): return False
    
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(viewport={"width": 1920, "height": 1080})
            page = await context.new_page()
            step = "Открытие сайта"
            await page.goto("https://globusbus.by/", wait_until="domcontentloaded")
            await page.wait_for_timeout(2000)

            for label, city in [("Откуда", dep), ("Куда", arr)]:
                await page.locator(f'.select2-container:has(.select2-selection__placeholder:has-text("{label}"))').first.click()
                sf = page.locator('input.select2-search__field').first
                await sf.wait_for(state="visible", timeout=5000)
                await sf.fill(city); await page.wait_for_timeout(800)
                opt = page.locator('.select2-results__option[role="option"]').filter(has_text=city).first
                if await opt.count() > 0: await opt.click()
                else: await page.keyboard.press("Enter")
                await page.keyboard.press("Escape")

            await page.locator('input[name="date_of_journey"]#date').first.fill(date)
            await page.locator('button.btn.btn__main:has-text("Найти")').first.click()
            await page.wait_for_load_state("domcontentloaded"); await page.wait_for_timeout(4000)

            def check_time(dt):
                m = re.search(r'(\d{1,2}):(\d{2})', dt)
                return m and (t_start*60) <= int(m.group(1))*60 + int(m.group(2)) <= (t_end*60)

            async def find_ticket():
                for i in range(await page.locator('article.tickets-item').count()):
                    t = page.locator('article.tickets-item').nth(i)
                    try:
                        dt = (await t.locator('.tickets-way__point-time').first.text_content()).strip()
                        if check_time(dt):
                            return t, dt, (await t.locator('.tickets-item__way-mini').first.text_content()).strip(), (await t.locator('.tickets-item__price b').first.text_content()).strip()
                    except: pass
                return None

            step = "Проверка мест"
            target = await find_ticket()
            if not target:
                if not get_settings(chat_id).get("monitoring"): return False
                return await send_func(f"ℹ️ Мест нет {date} ({t_start:02d}:00–{t_end:02d}:00)")

            ticket, dt, rt, pr = target
            if not should_auto_book(settings) or not profile.get("phone"):
                await send_func(f"✅ Места есть!\n⏰ {dt}\n📍 {rt}\n💰 {pr}"); return False

            step = "Клик 'Занять очередь'"
            await ticket.locator('a.btn__main:has-text("Занять очередь")').first.click()
            await page.wait_for_timeout(3000)

            step = "Авторизация"
            if await page.locator('input[name="username"], input[placeholder*="+375"]').first.count() > 0:
                await page.locator('input[name="username"], input[placeholder*="+375"]').first.fill(profile["phone"])
                await page.locator('input#password[name="password"]').first.fill(profile["password"])
                await page.locator('button.btn__main[type="submit"][form="signin"]:has-text("Войти"), a.btn:has-text("Войти")').first.click()
                await page.wait_for_timeout(4000)

            step = "Кнопка 'Отлично'"
            if await page.locator('button.btn__main.buy-success__btn:has-text("Отлично")').first.count() > 0:
                await page.locator('button.btn__main.buy-success__btn:has-text("Отлично")').first.click()
            await page.wait_for_timeout(2000)

            step = "Перепроверка рейса"
            target2 = await find_ticket()
            if not target2: return False
            ticket2, *_ = target2
            
            step = "Повторный клик 'Занять очередь'"
            await ticket2.locator('a.btn__main:has-text("Занять очередь")').first.click()
            await page.wait_for_timeout(3000)

            step = "Подтверждение #btn-confirm-modal"
            await page.locator('button#btn-confirm-modal.btn__main:has-text("Занять место")').first.click()
            await page.wait_for_timeout(2000)

            step = "Подтверждение #btnbook_confirm"
            await page.locator('button#btnbook_confirm[form="booking_form"]').first.click()
            await page.wait_for_timeout(4000)

            path = os.path.join(SCRIPT_DIR, f"stolin_{chat_id}.png")
            await page.screenshot(path=path, full_page=True)
            await send_func(f"✅ СТОЛИН ЗАБРОНИРОВАН!\n🚌 {dt}\n💰 {pr}", photo_path=path)
            await browser.close(); return True
    except Exception as e: 
        return await handle_error(chat_id, step, e, send_func, page)

# ================= МОНИТОРИНГ: БАРАНОВИЧИ =================
async def run_baranovichi(chat_id, settings, profile, send_func):
    dep, arr, date = settings.get("departure", ""), settings.get("arrival", ""), settings.get("date", "")
    t_start, t_end = int(settings.get("time_start", 10)), int(settings.get("time_end", 15))
    if not all([dep, arr, date]): return False
    
    base_url = "https://tickets.baranovichi-express.by/tickets/search?" \
               "pickup=2&destination=1&seats_limit=1&" \
               f"date_of_journey={date}&" \
               "sort=datetime_start&direction=asc&"
    
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(viewport={"width": 1920, "height": 1080})
            page = await context.new_page()
            step = "Инициализация"
            
            if settings.get("auto_book") and profile.get("phone"):
                step = "Авторизация"
                try:
                    await page.goto("https://tickets.baranovichi-express.by/login", wait_until="domcontentloaded")
                    await page.locator('input[name="phone"], input[type="tel"]').first.wait_for(state="visible", timeout=10000)
                    await page.locator('input[name="phone"]').first.fill(profile["phone"])
                    await page.locator('input[name="password"]').first.fill(profile["password"])
                    await page.locator('button:has-text("Войти")').first.click()
                    await page.wait_for_timeout(4000)
                except: pass
            
            found = False
            for page_num in range(1, 6):
                if not get_settings(chat_id).get("monitoring"): return False
                step = f"Страница {page_num}"
                await page.goto(f"{base_url}page={page_num}", wait_until="networkidle")
                await page.wait_for_timeout(1500)
                
                min_time_str, max_time_str = f"{t_start:02d}:00", f"{t_end:02d}:00"
                try:
                    mn = page.locator('input.to_departure_min.filter-input').first
                    mx = page.locator('input.to_departure_max.filter-input').first
                    await mn.wait_for(state="visible", timeout=5000)
                    await mn.click(); await mn.fill(min_time_str); await mn.press("Tab")
                    await page.wait_for_timeout(300)
                    await mx.click(); await mx.fill(max_time_str); await mx.press("Enter")
                    await page.wait_for_timeout(1500)
                except: pass
                
                buy_buttons = page.locator('button:has-text("Купить"), a:has-text("Купить"), .btn-buy')
                count = await buy_buttons.count()
                if count == 0: continue
                
                for i in range(count):
                    btn = buy_buttons.nth(i)
                    try:
                        row_text = await btn.evaluate('(el) => { let p = el.closest("tr, article, .item, .ticket, .card"); return p ? p.innerText : ""; }')
                    except: continue
                    
                    clean = " ".join(row_text.split())
                    m = re.search(r'(\d{1,2}):(\d{2})', clean)
                    if not m: continue
                    
                    total = int(m.group(1))*60 + int(m.group(2))
                    if not ((t_start*60) <= total <= (t_end*60)): continue
                    
                    bus_time = f"{m.group(1)}:{m.group(2)}"
                    found = True
                    
                    if not (settings.get("auto_book") and profile.get("phone")):
                        await send_func(f"✅ Места есть!\n⏰ {bus_time}\n📍 {clean[:100]}..."); return False

                    print(f"🚀 БРОНИРОВАНИЕ {bus_time}...")
                    step = "Клик Купить"
                    try:
                        await btn.click(); await page.wait_for_timeout(3000)
                        
                        if await page.locator('input[name="phone"]:visible').first.count() > 0:
                            await page.locator('input[name="phone"]:visible').first.fill(profile["phone"])
                            if await page.locator('input[name="password"]:visible').first.count() > 0:
                                await page.locator('input[name="password"]:visible').first.fill(profile["password"])
                            await page.locator('button:has-text("Войти"):visible').first.click()
                            await page.wait_for_timeout(3000)

                        seats = page.locator('.seat.free, .place.available, div[title="Свободно"]')
                        try:
                            await seats.first.wait_for(state="visible", timeout=3000)
                            await seats.first.click(); await page.wait_for_timeout(1000)
                        except: pass

                        step = "Подтверждение 1"
                        b1 = page.locator('button[form="booking_form"]').first
                        await b1.wait_for(state="visible", timeout=10000); await b1.click()
                        await page.wait_for_timeout(1500)

                        step = "Подтверждение 2"
                        b2 = page.locator('button#btnbook_confirm').first
                        await b2.wait_for(state="visible", timeout=10000); await b2.click()
                        await page.wait_for_timeout(2000)
                        try:
                            if await b2.is_visible(): await b2.click()
                        except: pass
                        
                        await page.wait_for_timeout(3000)
                        path = os.path.join(SCRIPT_DIR, f"baranovichi_{chat_id}.png")
                        await page.screenshot(path=path, full_page=True)
                        await send_func(f"✅БАРАНОВИЧИ ЗАБРОНИРОВАНЫ!\n🚌 {bus_time}\n📍 {clean[:100]}...", photo_path=path)
                        await browser.close(); return True
                    except Exception as e:
                        await handle_error(chat_id, step, e, send_func, page)
                        await browser.close(); return False
                if found: break
                
            if not found: 
                if get_settings(chat_id).get("monitoring"):
                    return await send_func(f"ℹ️ Мест нет {date} ({t_start:02d}:00–{t_end:02d}:00)")
                return False
            await browser.close(); return False
    except Exception as e: 
        return await handle_error(chat_id, step, e, send_func, page)

# ================= МОНИТОР ЛУП (С ПОДДЕРЖКОЙ НЕСКОЛЬКИХ МАРШРУТОВ) =================
async def monitor_loop(chat_id):
    async def send(text, photo_path=None):
        try:
            if photo_path and os.path.exists(photo_path):
                await bot.send_photo(chat_id, FSInputFile(photo_path), caption=text, parse_mode="HTML")
            else: await bot.send_message(chat_id, text, parse_mode="HTML")
        except Exception as e: print(f"[SEND] {e}")
        finally:
            # 🗑 Автоудаление скриншота после отправки
            if photo_path and os.path.exists(photo_path):
                try: os.remove(photo_path)
                except: pass

    s = get_settings(chat_id)
    # 🔹 Формируем список маршрутов для проверки (основной + дополнительные)
    routes = [s] + s.get("extra_routes", [])
    
    while True:
        if not s.get("monitoring"): break
        
        for route_cfg in routes:
            if not get_settings(chat_id).get("monitoring"): break
            
            prof = get_active_profile(chat_id)
            if route_cfg.get("site") == "baranovichi":
                success = await run_baranovichi(chat_id, route_cfg, prof, send)
            else:
                success = await run_stolin(chat_id, route_cfg, prof, send)
                
            if success:
                update_settings(chat_id, monitoring=False)
                try: await bot.send_message(chat_id, "🛑 Мониторинг остановлен.\n✅ Место успешно забронировано!", parse_mode="HTML")
                except: pass
                return
                
        # 🔧 Ожидание с проверкой кнопки СТОП (раз в секунду)
        for _ in range(60):
            if not get_settings(chat_id).get("monitoring"): break
            await asyncio.sleep(1)

# ================= ОБРАБОТЧИКИ =================
@dp.message(CommandStart())
async def cmd_start(m: Message):
    await m.answer(get_header_text(m.chat.id), reply_markup=main_menu_kb(m.chat.id), parse_mode="HTML")

@dp.callback_query(F.data == "main_menu")
async def back_main(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.message.edit_text(get_header_text(cb.message.chat.id), reply_markup=main_menu_kb(cb.message.chat.id), parse_mode="HTML")

@dp.callback_query(F.data == "select_site")
async def sel_site(cb: CallbackQuery):
    await cb.message.edit_text("🌐 Выберите сайт:", reply_markup=site_kb())

@dp.callback_query(F.data.startswith("site_"))
async def pick_site(cb: CallbackQuery, state: FSMContext):
    site = cb.data.split("_")[1]
    route = "minsk_baran" if site == "baranovichi" else "minsk_stolin"
    dep, arr = ("Минск", "Барановичи") if site == "baranovichi" else ("Минск", "Столин")
    update_settings(cb.message.chat.id, site=site, route=route, departure=dep, arrival=arr)
    await cb.message.edit_text(get_header_text(cb.message.chat.id), reply_markup=main_menu_kb(cb.message.chat.id), parse_mode="HTML")
    await state.clear()

@dp.callback_query(F.data == "select_route")
async def sel_route(cb: CallbackQuery):
    await cb.message.edit_text("🛣 Выберите направление:", reply_markup=route_kb(get_settings(cb.message.chat.id).get("site", "globusbus")))

@dp.callback_query(F.data.startswith("route_"))
async def pick_route(cb: CallbackQuery, state: FSMContext):
    route = cb.data.split("route_")[1]
    routes_map = {
        "minsk_stolin": ("Минск", "Столин"), "stolin_minsk": ("Столин", "Минск"),
        "minsk_baran": ("Минск", "Барановичи"), "baran_minsk": ("Барановичи", "Минск")
    }
    dep, arr = routes_map[route]
    update_settings(cb.message.chat.id, route=route, departure=dep, arrival=arr)
    await cb.message.edit_text(get_header_text(cb.message.chat.id), reply_markup=main_menu_kb(cb.message.chat.id), parse_mode="HTML")
    await state.clear()

@dp.callback_query(F.data == "set_auto_start")
async def set_auto_start(cb: CallbackQuery, state: FSMContext):
    await cb.message.edit_text("⏱ Укажите час, с которого разрешена автобронь:", reply_markup=hour_kb())
    await state.set_state(AppStates.setting_auto_start)

@dp.callback_query(F.data.startswith("hour_"))
async def pick_hour(cb: CallbackQuery, state: FSMContext):
    h = int(cb.data.split("_")[1])
    update_settings(cb.message.chat.id, auto_book_start=h)
    await cb.answer(f"✅ Автобронь включится с {h:02d}:00")
    await cb.message.edit_text(get_header_text(cb.message.chat.id), reply_markup=main_menu_kb(cb.message.chat.id), parse_mode="HTML")
    await state.clear()

@dp.callback_query(F.data == "toggle_auto")
async def toggle_auto(cb: CallbackQuery, state: FSMContext):
    s = get_settings(cb.message.chat.id)
    update_settings(cb.message.chat.id, auto_book=not s.get("auto_book", False))
    await cb.answer(f"Автобронь: {'✅' if not s.get('auto_book', False) else '❌'}")
    await cb.message.edit_text(get_header_text(cb.message.chat.id), reply_markup=main_menu_kb(cb.message.chat.id), parse_mode="HTML")

@dp.callback_query(F.data == "open_settings")
async def open_set(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.message.edit_text("⚙️ Настройки поиска:", reply_markup=settings_kb(cb.message.chat.id))

@dp.callback_query(F.data == "set_date")
async def set_date_menu(cb: CallbackQuery, state: FSMContext):
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="📅 Сегодня", callback_data="date_today"),
          InlineKeyboardButton(text="📅 Завтра", callback_data="date_tomorrow"))
    b.row(InlineKeyboardButton(text="✍️ Вручную", callback_data="date_manual"),
          InlineKeyboardButton(text="🔙 Назад", callback_data="open_settings"))
    await cb.message.edit_text("📅 Выберите дату:", reply_markup=b.as_markup())

@dp.callback_query(F.data.in_(["date_today", "date_tomorrow"]))
async def save_date_auto(cb: CallbackQuery, state: FSMContext):
    d = datetime.now().strftime("%d.%m.%Y") if cb.data == "date_today" else (datetime.now()+timedelta(1)).strftime("%d.%m.%Y")
    update_settings(cb.message.chat.id, date=d)
    await cb.message.edit_text(get_header_text(cb.message.chat.id), reply_markup=main_menu_kb(cb.message.chat.id), parse_mode="HTML")
    await state.clear()

@dp.callback_query(F.data == "date_manual")
async def date_manual(cb: CallbackQuery, state: FSMContext):
    await cb.message.edit_text("✍️ Введите ДД.ММ.ГГГГ:", reply_markup=InlineKeyboardBuilder().row(InlineKeyboardButton(text="🔙 Назад", callback_data="set_date")).as_markup())
    await state.set_state(AppStates.setting_date_manual)

@dp.message(AppStates.setting_date_manual)
async def save_date_man(m: Message, state: FSMContext):
    if re.match(r'\d{2}\.\d{2}\.\d{4}', m.text):
        update_settings(m.chat.id, date=m.text.strip())
        await m.answer(f"✅ {m.text.strip()}", reply_markup=settings_kb(m.chat.id))
    else: await m.answer("❌ Формат: ДД.ММ.ГГГГ")
    await state.clear()

@dp.callback_query(F.data == "set_time")
async def time_menu(cb: CallbackQuery, state: FSMContext):
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="🕐 Начало", callback_data="time_start_sel"),
          InlineKeyboardButton(text="🕔 Конец", callback_data="time_end_sel"))
    b.row(InlineKeyboardButton(text="✅ Готово", callback_data="time_done"),
          InlineKeyboardButton(text="🔙 Назад", callback_data="open_settings"))
    s = get_settings(cb.message.chat.id)
    await cb.message.edit_text(f"⏰ Диапазон поиска: {int(s.get('time_start',10)):02d}:00 – {int(s.get('time_end',15)):02d}:00", reply_markup=b.as_markup())

@dp.callback_query(F.data.in_(["time_start_sel", "time_end_sel"]))
async def pick_time_side(cb: CallbackQuery, state: FSMContext):
    await cb.message.edit_text("🕐 Выберите час:", reply_markup=time_kb())
    await state.update_data(side="start" if cb.data == "time_start_sel" else "end")

@dp.callback_query(F.data.startswith("time_") & (F.data != "time_done"))
async def pick_time_val(cb: CallbackQuery, state: FSMContext):
    try:
        h = int(cb.data.split("_")[1])
        side = (await state.get_data()).get("side", "start")
        update_settings(cb.message.chat.id, **{f"time_{side}": h})
        await cb.answer(f"✅ {h:02d}:00")
        await pick_time_side(cb, state)
    except: await cb.answer("❌")

@dp.callback_query(F.data == "time_done")
async def time_done(cb: CallbackQuery, state: FSMContext):
    await cb.message.edit_text(get_header_text(cb.message.chat.id), reply_markup=main_menu_kb(cb.message.chat.id), parse_mode="HTML")
    await state.clear()

# ================= ПРОФИЛИ =================
@dp.callback_query(F.data == "manage_profiles")
async def manage_prof(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.message.edit_text("👤 Управление профилями:", reply_markup=profile_menu_kb(cb.message.chat.id))

@dp.callback_query(F.data == "prof_create")
async def create_prof_start(cb: CallbackQuery, state: FSMContext):
    await cb.message.edit_text("👤 Введите имя профиля:", reply_markup=InlineKeyboardBuilder().row(InlineKeyboardButton(text="🔙 Назад", callback_data="manage_profiles")).as_markup())
    await state.set_state(AppStates.creating_profile_name)

@dp.message(AppStates.creating_profile_name)
async def prof_name(m: Message, state: FSMContext):
    await state.update_data(name=m.text.strip())
    await m.answer("📱 Введите номер телефона:")
    await state.set_state(AppStates.creating_profile_phone)

@dp.message(AppStates.creating_profile_phone)
async def prof_phone(m: Message, state: FSMContext):
    await state.update_data(phone=m.text.strip())
    await m.answer("🔑 Введите пароль:")
    await state.set_state(AppStates.creating_profile_pass)

@dp.message(AppStates.creating_profile_pass)
async def prof_pass(m: Message, state: FSMContext):
    d = await state.get_data()
    pid = create_profile(m.chat.id, d["name"], d["phone"], m.text.strip())
    await m.answer(f"✅ Профиль '{d['name']}' создан!", reply_markup=main_menu_kb(m.chat.id))
    await state.clear()

@dp.callback_query(F.data.startswith("prof_select:"))
async def select_prof(cb: CallbackQuery, state: FSMContext):
    pid = cb.data.split(":")[1]
    get_settings(cb.message.chat.id)["active_profile"] = pid
    save_data()
    await cb.message.edit_text(get_header_text(cb.message.chat.id), reply_markup=main_menu_kb(cb.message.chat.id), parse_mode="HTML")
    await state.clear()

@dp.callback_query(F.data.startswith("prof_edit:"))
async def start_edit_profile(cb: CallbackQuery, state: FSMContext):
    pid = cb.data.split(":")[1]
    await state.update_data(edit_pid=pid)
    p = DATA["profiles"].get(str(cb.message.chat.id), {}).get(pid, {})
    await cb.message.edit_text(f"✏️ Редактирование: {p.get('name')}\nВведите новое имя (или `-` чтобы оставить старое):")
    await state.set_state(AppStates.editing_profile_name)

@dp.message(AppStates.editing_profile_name)
async def edit_name(m: Message, state: FSMContext):
    data = await state.get_data()
    pid = data.get("edit_pid")
    if m.text.strip() != "-":
        DATA["profiles"][str(m.chat.id)][pid]["name"] = m.text.strip()
    save_data()
    await m.answer("📱 Введите новый номер телефона (или `-`):")
    await state.set_state(AppStates.editing_profile_phone)

@dp.message(AppStates.editing_profile_phone)
async def edit_phone(m: Message, state: FSMContext):
    data = await state.get_data()
    pid = data.get("edit_pid")
    if m.text.strip() != "-":
        DATA["profiles"][str(m.chat.id)][pid]["phone"] = m.text.strip()
    save_data()
    await m.answer("🔑 Введите новый пароль (или `-`):")
    await state.set_state(AppStates.editing_profile_pass)

@dp.message(AppStates.editing_profile_pass)
async def edit_pass(m: Message, state: FSMContext):
    data = await state.get_data()
    pid = data.get("edit_pid")
    if m.text.strip() != "-":
        DATA["profiles"][str(m.chat.id)][pid]["password"] = m.text.strip()
    save_data()
    await m.answer("✅ Профиль обновлён!", reply_markup=main_menu_kb(m.chat.id))
    await state.clear()

@dp.callback_query(F.data.startswith("prof_del:"))
async def delete_profile(cb: CallbackQuery, state: FSMContext):
    pid = cb.data.split(":")[1]
    uid = str(cb.message.chat.id)
    if pid in DATA.get("profiles", {}).get(uid, {}):
        del DATA["profiles"][uid][pid]
        if get_settings(cb.message.chat.id).get("active_profile") == pid:
            get_settings(cb.message.chat.id)["active_profile"] = None
        save_data()
    await cb.message.edit_text(get_header_text(cb.message.chat.id), reply_markup=main_menu_kb(cb.message.chat.id), parse_mode="HTML")
    await state.clear()

@dp.callback_query(F.data == "start_monitor")
async def start_mon(cb: CallbackQuery):
    s = get_settings(cb.message.chat.id)
    if not all([s.get('date'), get_active_profile(cb.message.chat.id).get('phone')]):
        return await cb.answer("⚠️ Укажите дату и выберите профиль!", show_alert=True)
    update_settings(cb.message.chat.id, monitoring=True)
    save_data()
    try:
        await cb.message.edit_text(get_header_text(cb.message.chat.id), 
                                   reply_markup=main_menu_kb(cb.message.chat.id), 
                                   parse_mode="HTML")
    except TelegramBadRequest: pass
    await cb.answer("▶️ Мониторинг запущен! 60 сек")
    if cb.message.chat.id not in ACTIVE_LOOPS or not ACTIVE_LOOPS[cb.message.chat.id].running():
        task = asyncio.create_task(monitor_loop(cb.message.chat.id))
        ACTIVE_LOOPS[cb.message.chat.id] = task

@dp.callback_query(F.data == "stop_monitor")
async def stop_mon(cb: CallbackQuery):
    update_settings(cb.message.chat.id, monitoring=False)
    save_data()
    try:
        await cb.message.edit_text(get_header_text(cb.message.chat.id), 
                                   reply_markup=main_menu_kb(cb.message.chat.id), 
                                   parse_mode="HTML")
    except TelegramBadRequest: pass
    await bot.send_message(cb.message.chat.id, "🛑 Мониторинг остановлен!\nБот больше не проверяет рейсы.", parse_mode="HTML")
    await cb.answer("⏹ Остановлен.")

@dp.callback_query()
async def catch_all(cb: CallbackQuery): await cb.answer("ℹ️", show_alert=False)

# ================= ЗАПУСК =================
async def main():
    load_data()
    await bot.set_my_commands([BotCommand(command="start", description="🏠 Главное меню")])
    print("🚀 Бот запущен.")
    await dp.start_polling(bot, skip_updates=True)

if __name__ == "__main__":
    asyncio.run(main())
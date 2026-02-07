import os
import json
import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import (
    Message, CallbackQuery,
    ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton
)

from telethon import TelegramClient

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")
SESSION_NAME = os.getenv("SESSION_NAME", "my_user")

_raw_admins = os.getenv("CONTROL_ADMIN_IDS", "").strip()
CONTROL_ADMIN_IDS = set(int(x.strip()) for x in _raw_admins.split(",") if x.strip().isdigit())

TZ = ZoneInfo("Europe/Stockholm")

DATA_FILE = "data.json"

DEFAULT_DATA = {
    "owner_id": None,         
    "running": False,          
    "text": "",
    "cooldown_sec": 1.0,
    "send_time": "10:00",      
    "targets": [],             
    "send_now": False          
}

STATE = {}  


def load_data() -> dict:
    if not os.path.exists(DATA_FILE):
        save_data(dict(DEFAULT_DATA))
        return dict(DEFAULT_DATA)
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    changed = False
    for k, v in DEFAULT_DATA.items():
        if k not in data:
            data[k] = v
            changed = True
    if changed:
        save_data(data)
    return data


def save_data(data: dict) -> None:
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def is_allowed(user_id: int) -> bool:
    """
    Access control for CONTROL bot.
    - If CONTROL_ADMIN_IDS is set: only those IDs allowed.
    - Else: lock to data.json["owner_id"] (first /start becomes owner).
    """
    if CONTROL_ADMIN_IDS:
        return user_id in CONTROL_ADMIN_IDS
    data = load_data()
    owner = data.get("owner_id")
    if owner is None:
        data["owner_id"] = user_id
        save_data(data)
        return True
    return user_id == owner


def main_menu_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🎯 Получатели"), KeyboardButton(text="📝 Текст")],
            [KeyboardButton(text="🕒 Время"), KeyboardButton(text="⏱ КД")],
            [KeyboardButton(text="▶️ Запустить"), KeyboardButton(text="⏹ Остановить")],
            [KeyboardButton(text="🚀 Отправить сейчас"), KeyboardButton(text="📊 Статус")],
        ],
        resize_keyboard=True
    )


def targets_inline_kb(page: int = 0, per_page: int = 8) -> InlineKeyboardMarkup:
    d = load_data()
    targets = d.get("targets", [])

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    start = page * per_page
    end = start + per_page
    chunk = targets[start:end]

    for idx, t in enumerate(chunk, start=start):
        mark = "✅" if t.get("enabled", True) else "⬜"
        kb.inline_keyboard.append([
            InlineKeyboardButton(text=f"{mark} {t['peer']}", callback_data=f"tg:{idx}:{page}")
        ])

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"pg:{page-1}"))
    nav.append(InlineKeyboardButton(text="➕ Добавить", callback_data="add_target"))
    if end < len(targets):
        nav.append(InlineKeyboardButton(text="➡️", callback_data=f"pg:{page+1}"))
    kb.inline_keyboard.append(nav)

    kb.inline_keyboard.append([InlineKeyboardButton(text="🗑 Удалить", callback_data=f"del:{page}")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="🔙 Закрыть", callback_data="close")])
    return kb


def delete_inline_kb(page: int = 0, per_page: int = 8) -> InlineKeyboardMarkup:
    d = load_data()
    targets = d.get("targets", [])

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    start = page * per_page
    end = start + per_page
    chunk = targets[start:end]

    for idx, t in enumerate(chunk, start=start):
        kb.inline_keyboard.append([
            InlineKeyboardButton(text=f"🗑 {t['peer']}", callback_data=f"delone:{idx}:{page}")
        ])

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"delpg:{page-1}"))
    nav.append(InlineKeyboardButton(text="✅ Готово", callback_data=f"back_targets:{page}"))
    if end < len(targets):
        nav.append(InlineKeyboardButton(text="➡️", callback_data=f"delpg:{page+1}"))
    kb.inline_keyboard.append(nav)

    kb.inline_keyboard.append([InlineKeyboardButton(text="🔙 Закрыть", callback_data="close")])
    return kb


def status_text() -> str:
    d = load_data()
    total = len(d.get("targets", []))
    enabled = sum(1 for t in d.get("targets", []) if t.get("enabled", True))
    text_set = "да" if (d.get("text") or "").strip() else "нет"
    running = "✅ запущен" if d.get("running") else "⛔ остановлен"
    owner = d.get("owner_id")
    owner_line = f"\n👤 Владелец: {owner}" if owner else ""

    return (
        "📊 Статус\n\n"
        f"▶️ Режим: {running}\n"
        f"🕒 Время: {d.get('send_time')}\n"
        f"⏱ КД: {d.get('cooldown_sec')} сек\n"
        f"📝 Текст задан: {text_set}\n"
        f"🎯 Получателей: {total} (включено {enabled})"
        f"{owner_line}\n"
    )


def valid_hhmm(s: str) -> str | None:
    s = (s or "").strip()
    if len(s) != 5 or s[2] != ":":
        return None
    hh, mm = s.split(":")
    if not (hh.isdigit() and mm.isdigit()):
        return None
    h, m = int(hh), int(mm)
    if 0 <= h <= 23 and 0 <= m <= 59:
        return f"{h:02d}:{m:02d}"
    return None


def next_run_dt(hhmm: str) -> datetime:
    now = datetime.now(TZ)
    hh, mm = map(int, hhmm.split(":"))
    cand = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if cand <= now:
        cand += timedelta(days=1)
    return cand


tclient = TelegramClient(SESSION_NAME, API_ID, API_HASH)

async def broadcast_now() -> tuple[int, list[tuple[str, str]]]:
    """
    Send current text to enabled targets with cooldown.
    Returns: (ok_count, errors_list)
    """
    d = load_data()
    text = (d.get("text") or "").strip()
    targets = [t for t in d.get("targets", []) if t.get("enabled", True)]
    cd = float(d.get("cooldown_sec", 1.0))

    if not text or not targets:
        return 0, [("—", "нет текста или нет включённых получателей")]

    ok = 0
    errors: list[tuple[str, str]] = []

    if cd < 0.2:
        cd = 0.2

    for t in targets:
        peer = str(t.get("peer", "")).strip()
        if not peer:
            continue
        try:
            await tclient.send_message(peer, text)
            ok += 1
        except Exception as e:
            errors.append((peer, str(e)))
        await asyncio.sleep(cd)

    return ok, errors


async def sender_loop():
    """
    Robust scheduler:
      - works reliably on Windows (no "missed second" issues)
      - sends only when running=True
      - supports send_now flag
    """
    await tclient.start()
    await tclient.send_message("me", "✅ бот запущен.")

    last_sent_key = None  
    last_time_seen = None 

    while True:
        d = load_data()

        if not d.get("running", False):
            await asyncio.sleep(0.5)
            continue

        if d.get("send_now", False):
            d["send_now"] = False
            save_data(d)
            ok, errors = await broadcast_now()
            msg = f"🚀 SendNow: {ok} отправлено, ошибок: {len(errors)}"
            if errors:
                msg += "\n\nОшибки:\n" + "\n".join([f"- {p}: {e}" for p, e in errors[:10]])
                if len(errors) > 10:
                    msg += f"\n...и ещё {len(errors)-10}"
            await tclient.send_message("me", msg)
            await asyncio.sleep(0.2)
            continue

        send_time = d.get("send_time", "10:00")
        if not valid_hhmm(send_time):
            send_time = "10:00"

        nr = next_run_dt(send_time)

        while True:
            d2 = load_data()

            if not d2.get("running", False):
                break
            if d2.get("send_now", False):
                break

            send_time2 = d2.get("send_time", "10:00")
            if send_time2 != send_time:
                send_time = send_time2 if valid_hhmm(send_time2) else "10:00"
                nr = next_run_dt(send_time)

            remaining = (nr - datetime.now(TZ)).total_seconds()
            if remaining <= 0:
                key = nr.strftime("%Y-%m-%d %H:%M")
                if key != last_sent_key:
                    ok, errors = await broadcast_now()
                    last_sent_key = key
                    msg = f"🕒 По расписанию ({send_time}): {ok} отправлено, ошибок: {len(errors)}"
                    if errors:
                        msg += "\n\nОшибки:\n" + "\n".join([f"- {p}: {e}" for p, e in errors[:10]])
                        if len(errors) > 10:
                            msg += f"\n...и ещё {len(errors)-10}"
                    await tclient.send_message("me", msg)
                break

            await asyncio.sleep(min(0.5, remaining))


bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


async def deny(m: Message):
    await m.answer("⛔ Доступ запрещён.")
    return


async def deny_cb(c: CallbackQuery):
    await c.answer("⛔", show_alert=True)
    return


@dp.message(Command("start"))
async def cmd_start(m: Message):
    if not is_allowed(m.from_user.id):
        await deny(m)
        return
    STATE[m.from_user.id] = None
    await m.answer("Выбери действие:", reply_markup=main_menu_kb())


@dp.message(F.text == "📊 Статус")
async def cmd_status(m: Message):
    if not is_allowed(m.from_user.id):
        await deny(m)
        return
    STATE[m.from_user.id] = None
    await m.answer(status_text(), reply_markup=main_menu_kb())


@dp.message(F.text == "🎯 Получатели")
async def cmd_targets(m: Message):
    if not is_allowed(m.from_user.id):
        await deny(m)
        return
    STATE[m.from_user.id] = None
    await m.answer("🎯 Получатели (нажимай чтобы включить/выключить):", reply_markup=main_menu_kb())
    await m.answer("Список:", reply_markup=targets_inline_kb(page=0))


@dp.message(F.text == "📝 Текст")
async def cmd_text(m: Message):
    if not is_allowed(m.from_user.id):
        await deny(m)
        return
    STATE[m.from_user.id] = "WAIT_TEXT"
    await m.answer("Отправь текст рассылки следующим сообщением.", reply_markup=main_menu_kb())


@dp.message(F.text == "🕒 Время")
async def cmd_time(m: Message):
    if not is_allowed(m.from_user.id):
        await deny(m)
        return
    STATE[m.from_user.id] = "WAIT_TIME"
    await m.answer("Отправь время в формате HH:MM (например 17:00). Часовой пояс: Europe/Stockholm.", reply_markup=main_menu_kb())


@dp.message(F.text == "⏱ КД")
async def cmd_cd(m: Message):
    if not is_allowed(m.from_user.id):
        await deny(m)
        return
    STATE[m.from_user.id] = "WAIT_CD"
    await m.answer("Отправь КД (задержку) в секундах, например 1.2", reply_markup=main_menu_kb())


@dp.message(F.text == "▶️ Запустить")
async def cmd_run_on(m: Message):
    if not is_allowed(m.from_user.id):
        await deny(m)
        return
    d = load_data()
    d["running"] = True
    save_data(d)
    await m.answer("✅ Запущено. Рассылка будет работать по расписанию, пока не нажмёшь ⏹ Остановить.", reply_markup=main_menu_kb())


@dp.message(F.text == "⏹ Остановить")
async def cmd_run_off(m: Message):
    if not is_allowed(m.from_user.id):
        await deny(m)
        return
    d = load_data()
    d["running"] = False
    d["send_now"] = False
    save_data(d)
    await m.answer("⛔ Остановлено. Рассылка отключена.", reply_markup=main_menu_kb())


@dp.message(F.text == "🚀 Отправить сейчас")
async def cmd_send_now(m: Message):
    if not is_allowed(m.from_user.id):
        await deny(m)
        return
    d = load_data()
    if not d.get("running", False):
        await m.answer("⛔ Сначала нажми ▶️ Запустить, чтобы включить рассылку.", reply_markup=main_menu_kb())
        return
    d["send_now"] = True
    save_data(d)
    await m.answer("🚀 Ок! Запрос отправки поставлен.", reply_markup=main_menu_kb())


@dp.callback_query(F.data == "close")
async def cb_close(c: CallbackQuery):
    if not is_allowed(c.from_user.id):
        await deny_cb(c)
        return
    await c.answer()
    try:
        await c.message.delete()
    except Exception:
        pass


@dp.callback_query(F.data.startswith("pg:"))
async def cb_page(c: CallbackQuery):
    if not is_allowed(c.from_user.id):
        await deny_cb(c)
        return
    page = int(c.data.split(":")[1])
    await c.answer()
    await c.message.edit_reply_markup(reply_markup=targets_inline_kb(page=page))


@dp.callback_query(F.data.startswith("tg:"))
async def cb_toggle(c: CallbackQuery):
    if not is_allowed(c.from_user.id):
        await deny_cb(c)
        return
    _, idx, page = c.data.split(":")
    idx, page = int(idx), int(page)
    d = load_data()
    if 0 <= idx < len(d["targets"]):
        d["targets"][idx]["enabled"] = not d["targets"][idx].get("enabled", True)
        save_data(d)
    await c.answer("Ок")
    await c.message.edit_reply_markup(reply_markup=targets_inline_kb(page=page))


@dp.callback_query(F.data == "add_target")
async def cb_add_target(c: CallbackQuery):
    if not is_allowed(c.from_user.id):
        await deny_cb(c)
        return
    await c.answer()
    STATE[c.from_user.id] = "WAIT_ADD_TARGET"
    await c.message.answer("Отправь peer получателя: @channel или -100... или user_id", reply_markup=main_menu_kb())


@dp.callback_query(F.data.startswith("del:"))
async def cb_del_mode(c: CallbackQuery):
    if not is_allowed(c.from_user.id):
        await deny_cb(c)
        return
    page = int(c.data.split(":")[1])
    await c.answer("Удаление")
    await c.message.edit_text("🗑 Нажми на получателя, чтобы удалить:")
    await c.message.edit_reply_markup(reply_markup=delete_inline_kb(page=page))


@dp.callback_query(F.data.startswith("delpg:"))
async def cb_del_page(c: CallbackQuery):
    if not is_allowed(c.from_user.id):
        await deny_cb(c)
        return
    page = int(c.data.split(":")[1])
    await c.answer()
    await c.message.edit_reply_markup(reply_markup=delete_inline_kb(page=page))


@dp.callback_query(F.data.startswith("delone:"))
async def cb_del_one(c: CallbackQuery):
    if not is_allowed(c.from_user.id):
        await deny_cb(c)
        return
    _, idx, page = c.data.split(":")
    idx, page = int(idx), int(page)
    d = load_data()
    if 0 <= idx < len(d["targets"]):
        removed = d["targets"].pop(idx)["peer"]
        save_data(d)
        await c.answer(f"Удалил: {removed}")
    else:
        await c.answer("Не найдено")
    await c.message.edit_reply_markup(reply_markup=delete_inline_kb(page=page))


@dp.callback_query(F.data.startswith("back_targets:"))
async def cb_back_targets(c: CallbackQuery):
    if not is_allowed(c.from_user.id):
        await deny_cb(c)
        return
    page = int(c.data.split(":")[1])
    await c.answer()
    await c.message.edit_text("🎯 Получатели (нажимай чтобы включить/выключить):")
    await c.message.edit_reply_markup(reply_markup=targets_inline_kb(page=page))


# ----- free text input handler -----
@dp.message()
async def inputs(m: Message):
    if not is_allowed(m.from_user.id):
        await deny(m)
        return

    st = STATE.get(m.from_user.id)

    if st == "WAIT_TEXT":
        d = load_data()
        d["text"] = m.text or ""
        save_data(d)
        STATE[m.from_user.id] = None
        await m.answer("✅ Текст сохранён.", reply_markup=main_menu_kb())
        return

    if st == "WAIT_TIME":
        hhmm = valid_hhmm(m.text)
        if not hhmm:
            await m.answer("❌ Неверный формат. Пример: 17:00", reply_markup=main_menu_kb())
            return
        d = load_data()
        d["send_time"] = hhmm
        save_data(d)
        STATE[m.from_user.id] = None
        await m.answer(f"✅ Время установлено: {hhmm}", reply_markup=main_menu_kb())
        return

    if st == "WAIT_CD":
        try:
            cd = float((m.text or "").replace(",", "."))
            if cd < 0.2:
                await m.answer("❌ Слишком маленький КД. Минимум 0.2", reply_markup=main_menu_kb())
                return
        except Exception:
            await m.answer("❌ Нужно число, например 1.2", reply_markup=main_menu_kb())
            return
        d = load_data()
        d["cooldown_sec"] = cd
        save_data(d)
        STATE[m.from_user.id] = None
        await m.answer(f"✅ КД установлен: {cd} сек", reply_markup=main_menu_kb())
        return

    if st == "WAIT_ADD_TARGET":
        peer = (m.text or "").strip()
        if not peer:
            await m.answer("❌ Пусто. Пришли @username или -100... или user_id", reply_markup=main_menu_kb())
            return
        d = load_data()
        d["targets"].append({"peer": peer, "enabled": True})
        save_data(d)
        STATE[m.from_user.id] = None
        await m.answer(f"✅ Добавил: {peer}", reply_markup=main_menu_kb())
        await m.answer("Список:", reply_markup=targets_inline_kb(page=0))
        return

    await m.answer("Напиши /start", reply_markup=main_menu_kb())


async def main():
    load_data()

    asyncio.create_task(sender_loop())

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

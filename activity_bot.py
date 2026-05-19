"""
Бот для отслеживания активности в группе.
Совместим с Python 3.14 + python-telegram-bot 21.x + apscheduler 3.x
"""

import json
import logging
import os
from datetime import datetime, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

BOT_TOKEN = os.environ["BOT_TOKEN"]
DATA_FILE  = "bot_data.json"

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ─── Данные ───────────────────────────────────────────────────────────────────

def load_data() -> dict:
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {
        "stats": {},
        "admins": [],
        "global": {
            "interval_days": 7,
            "next_send":     None,
            "paused":        False,
            "message":       "🏆 Самый активный участник — @{username}!\nСообщений за период: {count}",
            "sticker_id":    None,
            "excluded":      [],
        },
    }

def save_data(data: dict):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

data = load_data()

def is_admin(user_id: int) -> bool:
    return user_id in data["admins"]

def g() -> dict:
    return data["global"]

def fmt_next_send() -> str:
    ns = g()["next_send"]
    if not ns:
        return "не задано (используй /set_send_day)"
    dt = datetime.fromisoformat(ns)
    days = ["Пн","Вт","Ср","Чт","Пт","Сб","Вс"]
    return f"{days[dt.weekday()]} {dt.strftime('%d.%m.%Y в %H:%M')}"

def reset_stats():
    data["stats"] = {}
    save_data(data)

# ─── Планировщик ──────────────────────────────────────────────────────────────

scheduler: AsyncIOScheduler = None

def reschedule(application):
    if scheduler is None:
        return
    if scheduler.get_job("send_job"):
        scheduler.remove_job("send_job")
    ns = g()["next_send"]
    if not ns or g()["paused"]:
        return
    next_dt = datetime.fromisoformat(ns)
    now = datetime.now()
    days = g()["interval_days"]
    while next_dt < now:
        next_dt += timedelta(days=days)
    g()["next_send"] = next_dt.isoformat()
    save_data(data)
    scheduler.add_job(
        job_send_results,
        trigger="date",
        run_date=next_dt,
        id="send_job",
        args=[application],
    )
    logger.info(f"Следующая отправка: {next_dt}")

async def job_send_results(application):
    await do_send_results(application)
    days = g()["interval_days"]
    next_dt = datetime.fromisoformat(g()["next_send"]) + timedelta(days=days)
    g()["next_send"] = next_dt.isoformat()
    save_data(data)
    reschedule(application)

async def do_send_results(application):
    if not data["stats"]:
        logger.info("Статистика пуста.")
        return
    excluded = set(str(uid) for uid in g()["excluded"])
    for chat_id, users in data["stats"].items():
        filtered = {uid: info for uid, info in users.items() if uid not in excluded}
        if not filtered:
            continue
        winner_id = max(filtered, key=lambda uid: filtered[uid]["count"])
        winner = filtered[winner_id]
        text = g()["message"].format(username=winner["name"], count=winner["count"])
        try:
            if g()["sticker_id"]:
                await application.bot.send_sticker(chat_id=int(chat_id), sticker=g()["sticker_id"])
            await application.bot.send_message(chat_id=int(chat_id), text=text)
            logger.info(f"Отправлено в {chat_id}")
        except Exception as e:
            logger.error(f"Ошибка {chat_id}: {e}")
    reset_stats()

# ─── Счётчик сообщений ────────────────────────────────────────────────────────

async def track_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg or not msg.from_user:
        return
    if not (msg.text or msg.video or msg.video_note):
        return
    if g()["paused"]:
        return
    chat_id = str(msg.chat_id)
    user    = msg.from_user
    user_id = str(user.id)
    if user_id in [str(uid) for uid in g()["excluded"]]:
        return
    if chat_id not in data["stats"]:
        data["stats"][chat_id] = {}
    if user_id not in data["stats"][chat_id]:
        data["stats"][chat_id][user_id] = {"name": user.username or user.full_name, "count": 0}
    data["stats"][chat_id][user_id]["count"] += 1
    data["stats"][chat_id][user_id]["name"]   = user.username or user.full_name
    save_data(data)

# ─── Команды ──────────────────────────────────────────────────────────────────

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not data["admins"]:
        data["admins"].append(uid)
        save_data(data)
        await update.message.reply_text(
            "✅ Ты зарегистрирована как администратор бота!\n\n"
            "/help — все команды управления"
        )
    else:
        await update.message.reply_text("Бот настроен. /help — список команд.")

async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    await update.message.reply_text(
        "📋 Все команды:\n\n"
        "📊 Статистика\n"
        "/status — текущий топ активности\n"
        "/reset — обнулить счётчик\n\n"
        "⏱ Расписание\n"
        "/set_send_day [день] — выбрать день отправки\n"
        "  Пример: /set_send_day вс\n"
        "  Дни: пн вт ср чт пт сб вс\n"
        "/set_interval [дней] — интервал повторения\n"
        "  Пример: /set_interval 7\n"
        "/schedule — показать расписание\n\n"
        "⏸ Управление\n"
        "/pause — поставить на паузу\n"
        "/resume — возобновить\n"
        "/send_winner — отправить итоги прямо сейчас\n\n"
        "✏️ Сообщение\n"
        "/set_message [текст] — изменить шаблон\n"
        "  Переменные: {username} {count}\n"
        "/preview — предпросмотр сообщения\n"
        "/set_sticker — задать стикер (ответь на стикер)\n"
        "/remove_sticker — убрать стикер\n\n"
        "🚫 Исключения\n"
        "/exclude — исключить (перешли сообщение или /exclude ID)\n"
        "/include [ID] — вернуть в статистику\n"
        "/excluded — список исключённых\n\n"
        "ℹ️ Узнать ID: перешли мне сообщение человека из группы."
    )

async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    excluded = set(str(uid) for uid in g()["excluded"])
    if not data["stats"]:
        await update.message.reply_text("📊 Статистика пока пуста.")
        return
    text = "📊 Текущий топ:\n\n"
    for chat_id, users in data["stats"].items():
        filtered = {uid: info for uid, info in users.items() if uid not in excluded}
        if not filtered:
            continue
        text += f"Чат {chat_id}:\n"
        for i, (uid, info) in enumerate(
            sorted(filtered.items(), key=lambda x: x[1]["count"], reverse=True)[:10], 1
        ):
            text += f"  {i}. @{info['name']} — {info['count']} сообщ.\n"
        text += "\n"
    await update.message.reply_text(text)

async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    reset_stats()
    await update.message.reply_text("✅ Счётчик обнулён. Период начинается заново.")

async def cmd_set_send_day(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    day_map = {"пн":0,"вт":1,"ср":2,"чт":3,"пт":4,"сб":5,"вс":6}
    if not context.args or context.args[0].lower() not in day_map:
        await update.message.reply_text(
            "Укажи день: /set_send_day вс\n"
            "Варианты: пн вт ср чт пт сб вс"
        )
        return
    target = day_map[context.args[0].lower()]
    now = datetime.now()
    days_ahead = (target - now.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    next_dt = (now + timedelta(days=days_ahead)).replace(hour=20, minute=0, second=0, microsecond=0)
    g()["next_send"] = next_dt.isoformat()
    save_data(data)
    reschedule(context.application)
    await update.message.reply_text(
        f"✅ Следующая отправка: {fmt_next_send()}\n"
        f"Интервал: каждые {g()['interval_days']} дн."
    )

async def cmd_set_interval(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Укажи число дней: /set_interval 7")
        return
    days = int(context.args[0])
    if days < 1:
        await update.message.reply_text("Минимум 1 день.")
        return
    g()["interval_days"] = days
    save_data(data)
    reschedule(context.application)
    await update.message.reply_text(
        f"✅ Интервал: каждые {days} дн.\n"
        f"Следующая отправка: {fmt_next_send()}"
    )

async def cmd_schedule(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    status = "⏸ на паузе" if g()["paused"] else "▶️ активен"
    await update.message.reply_text(
        f"📅 Расписание:\n\n"
        f"Статус: {status}\n"
        f"Интервал: каждые {g()['interval_days']} дн.\n"
        f"Следующая отправка: {fmt_next_send()}"
    )

async def cmd_pause(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    g()["paused"] = True
    save_data(data)
    if scheduler and scheduler.get_job("send_job"):
        scheduler.remove_job("send_job")
    await update.message.reply_text("⏸ Бот на паузе. /resume — возобновить.")

async def cmd_resume(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    g()["paused"] = False
    save_data(data)
    reschedule(context.application)
    await update.message.reply_text(f"▶️ Бот возобновлён!\nСледующая отправка: {fmt_next_send()}")

async def cmd_send_winner(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    await update.message.reply_text("📤 Отправляю итоги...")
    await do_send_results(context.application)
    await update.message.reply_text("✅ Готово! Счётчик обнулён.")

async def cmd_set_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text(
            "Укажи текст:\n/set_message 🏆 @{username} — звезда! Сообщений: {count}\n\n"
            "Переменные: {username}, {count}"
        )
        return
    msg = " ".join(context.args)
    g()["message"] = msg
    save_data(data)
    preview = msg.format(username="ИмяПользователя", count=42)
    await update.message.reply_text(f"✅ Шаблон сохранён!\n\nПревью:\n{preview}")

async def cmd_preview(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    preview = g()["message"].format(username="ИмяПользователя", count=42)
    if g()["sticker_id"]:
        await update.message.reply_sticker(g()["sticker_id"])
    await update.message.reply_text(f"Так выглядит сообщение:\n\n{preview}")

async def cmd_set_sticker(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    replied = update.message.reply_to_message
    if not replied or not replied.sticker:
        await update.message.reply_text("Пришли стикер, затем ответь на него командой /set_sticker")
        return
    g()["sticker_id"] = replied.sticker.file_id
    save_data(data)
    await update.message.reply_text("✅ Стикер сохранён!")

async def cmd_remove_sticker(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    g()["sticker_id"] = None
    save_data(data)
    await update.message.reply_text("✅ Стикер убран.")

async def cmd_exclude(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if update.message.forward_origin:
        origin = update.message.forward_origin
        if hasattr(origin, "sender_user") and origin.sender_user:
            user_id = origin.sender_user.id
            name    = origin.sender_user.username or origin.sender_user.full_name
        else:
            await update.message.reply_text("Не удалось определить пользователя.")
            return
    elif context.args and context.args[0].isdigit():
        user_id = int(context.args[0])
        name    = str(user_id)
    else:
        await update.message.reply_text(
            "Как исключить:\n"
            "1. Перешли мне сообщение человека из группы → /exclude\n"
            "2. /exclude 123456789"
        )
        return
    if user_id not in g()["excluded"]:
        g()["excluded"].append(user_id)
        save_data(data)
    await update.message.reply_text(f"✅ {name} (id: {user_id}) исключён.")

async def cmd_include(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Укажи ID: /include 123456789")
        return
    user_id = int(context.args[0])
    if user_id in g()["excluded"]:
        g()["excluded"].remove(user_id)
        save_data(data)
        await update.message.reply_text(f"✅ Пользователь {user_id} возвращён.")
    else:
        await update.message.reply_text("Этот пользователь не был исключён.")

async def cmd_excluded(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    exc = g()["excluded"]
    if not exc:
        await update.message.reply_text("Список исключённых пуст.")
    else:
        await update.message.reply_text(
            "🚫 Исключённые:\n" + "\n".join(f"• id: {uid}" for uid in exc)
        )

async def forward_for_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    origin = update.message.forward_origin
    if origin and hasattr(origin, "sender_user") and origin.sender_user:
        user = origin.sender_user
        await update.message.reply_text(
            f"👤 {user.full_name}\n"
            f"@{user.username or '—'}\n"
            f"ID: {user.id}\n\n"
            f"Исключить: /exclude {user.id}"
        )

# ─── Запуск планировщика после старта приложения ──────────────────────────────

async def post_init(application: Application) -> None:
    global scheduler
    scheduler = AsyncIOScheduler(timezone="Europe/Moscow")
    scheduler.start()
    reschedule(application)
    logger.info("Планировщик запущен.")

# ─── Запуск ───────────────────────────────────────────────────────────────────

def main():
    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    private = filters.ChatType.PRIVATE

    application.add_handler(CommandHandler("start",          cmd_start,          filters=private))
    application.add_handler(CommandHandler("help",           cmd_help,           filters=private))
    application.add_handler(CommandHandler("status",         cmd_status,         filters=private))
    application.add_handler(CommandHandler("reset",          cmd_reset,          filters=private))
    application.add_handler(CommandHandler("set_send_day",   cmd_set_send_day,   filters=private))
    application.add_handler(CommandHandler("set_interval",   cmd_set_interval,   filters=private))
    application.add_handler(CommandHandler("schedule",       cmd_schedule,       filters=private))
    application.add_handler(CommandHandler("pause",          cmd_pause,          filters=private))
    application.add_handler(CommandHandler("resume",         cmd_resume,         filters=private))
    application.add_handler(CommandHandler("send_winner",    cmd_send_winner,    filters=private))
    application.add_handler(CommandHandler("set_message",    cmd_set_message,    filters=private))
    application.add_handler(CommandHandler("preview",        cmd_preview,        filters=private))
    application.add_handler(CommandHandler("set_sticker",    cmd_set_sticker,    filters=private))
    application.add_handler(CommandHandler("remove_sticker", cmd_remove_sticker, filters=private))
    application.add_handler(CommandHandler("exclude",        cmd_exclude,        filters=private))
    application.add_handler(CommandHandler("include",        cmd_include,        filters=private))
    application.add_handler(CommandHandler("excluded",       cmd_excluded,       filters=private))

    application.add_handler(MessageHandler(filters.FORWARDED & private, forward_for_id))
    application.add_handler(MessageHandler(
        (filters.TEXT | filters.VIDEO | filters.VIDEO_NOTE) & filters.ChatType.GROUPS,
        track_message,
    ))

    logger.info("Бот запущен. Ctrl+C для остановки.")
    application.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()

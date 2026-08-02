# ~/hermes/telegram_bot.py
import asyncio, subprocess, time
from telegram import Update
from telegram.ext import Application, MessageHandler, filters, ContextTypes
from hermes_agent import Hermes
from scheduler import tasks_db

YOUR_TELEGRAM_USER_ID = 6349962379  # from @userinfobot
BOT_TOKEN = subprocess.check_output(
    ["security", "find-generic-password", "-a", "hermes", "-s", "telegram_bot_token", "-w"]
).decode().strip()

hermes: Hermes | None = None

async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != YOUR_TELEGRAM_USER_ID:
        return  # personal assistant, not a public bot — ignore everyone else
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")
    reply = await hermes.run(update.message.text)
    await update.message.reply_text((reply or "(no response)")[:4000])

async def scheduler_loop(app: Application):
    """Checks for due reminders every 60s and pushes them proactively."""
    while True:
        now = int(time.time())
        for task in tasks_db.due_tasks(now):
            await app.bot.send_message(chat_id=YOUR_TELEGRAM_USER_ID,
                                        text=f"⏰ Reminder: {task['description']}")
            tasks_db.mark_sent(task["id"])
        await asyncio.sleep(60)

async def main():
    global hermes
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_message))
    async with Hermes() as h:
        hermes = h
        await app.initialize()
        await app.start()
        await app.updater.start_polling()
        asyncio.create_task(scheduler_loop(app))
        await asyncio.Event().wait()  # run forever

if __name__ == "__main__":
    asyncio.run(main())
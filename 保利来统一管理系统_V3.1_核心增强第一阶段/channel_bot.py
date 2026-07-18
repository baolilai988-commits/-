import logging
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, ContextTypes, filters
from config import CHANNEL_BOT_TOKEN
from database import init_db
from common import ensure_group, build_channels

logging.basicConfig(level=logging.INFO)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await context.bot.send_message(update.effective_chat.id, "通道机器人已启动。\n发送“通道”查看最新产品。")

async def text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg or not msg.text:
        return
    chat = update.effective_chat
    ensure_group(chat.id, chat.title or chat.full_name or "未命名", "channel")
    if msg.text.strip() == "通道":
        await context.bot.send_message(chat.id, build_channels(), parse_mode=ParseMode.HTML)

if __name__ == "__main__":
    init_db()
    if not CHANNEL_BOT_TOKEN:
        raise RuntimeError("请填写 CHANNEL_BOT_TOKEN")
    app = ApplicationBuilder().token(CHANNEL_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text))
    print("通道机器人独立运行中")
    app.run_polling(drop_pending_updates=True)
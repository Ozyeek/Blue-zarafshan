"""
bot.py — Telegram Eco Quiz Bot
-------------------------------
Run:  python bot.py
"""

import logging
from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
    KeyboardButton,
)
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ConversationHandler,
    ContextTypes,
    filters,
)
from telegram.constants import ParseMode

import database as db
from config import BOT_TOKEN, ADMIN_USER_ID

# ─────────────────────────── logging ─────────────────────────────────────────
logging.basicConfig(
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ─────────────────────────── conversation states ─────────────────────────────
WAITING_ANSWER = 1          # user is expected to type their answer
WAITING_QUESTION = 2        # admin is expected to type the new question

# ─────────────────────────── helpers ─────────────────────────────────────────

def _is_admin(user_id: int) -> bool:
    return user_id == ADMIN_USER_ID


def _main_menu_keyboard(user_id: int) -> ReplyKeyboardMarkup:
    """Persistent keyboard shown to all users."""
    buttons = [[KeyboardButton("📝 Answer Today's Question")],
               [KeyboardButton("🏆 Leaderboard"), KeyboardButton("📊 My Score")]]
    if _is_admin(user_id):
        buttons.append([KeyboardButton("⚙️ Admin Panel")])
    return ReplyKeyboardMarkup(buttons, resize_keyboard=True)


def _admin_panel_keyboard() -> ReplyKeyboardMarkup:
    buttons = [
        [KeyboardButton("📅 New Day / New Question")],
        [KeyboardButton("📋 Pending Answers"), KeyboardButton("📈 Day Stats")],
        [KeyboardButton("🔙 Back to Main Menu")],
    ]
    return ReplyKeyboardMarkup(buttons, resize_keyboard=True)


def _eval_keyboard(answer_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ TRUE  (+1)", callback_data=f"eval_true_{answer_id}"),
        InlineKeyboardButton("❌ FALSE  (0)", callback_data=f"eval_false_{answer_id}"),
    ]])


# ─────────────────────────── /start ──────────────────────────────────────────

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    db.upsert_user(user.id, user.username, user.first_name)

    greeting = (
        "🌿 *Welcome to the Eco Quiz Bot!*\n\n"
        "Answer daily eco questions and climb the leaderboard.\n"
        "You get *one answer per day* — make it count! 🌍"
    )
    await update.message.reply_text(
        greeting,
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=_main_menu_keyboard(user.id),
    )


# ─────────────────────────── Answer flow (ConversationHandler) ────────────────

async def ask_answer(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """User pressed 'Answer Today's Question'."""
    user = update.effective_user
    db.upsert_user(user.id, user.username, user.first_name)

    state = db.get_state()
    if state["current_day"] == 0 or not state["today_question"]:
        await update.message.reply_text(
            "⏳ No active question yet. Check back later!",
            reply_markup=_main_menu_keyboard(user.id),
        )
        return ConversationHandler.END

    if db.already_answered(user.id, state["current_day"]):
        await update.message.reply_text(
            "✋ You already answered today's question.\nCome back tomorrow!",
            reply_markup=_main_menu_keyboard(user.id),
        )
        return ConversationHandler.END

    context.user_data["answering_day"] = state["current_day"]
    context.user_data["answering_question"] = state["today_question"]

    await update.message.reply_text(
        f"📋 *Today's Question (Day {state['current_day']}):*\n\n"
        f"{state['today_question']}\n\n"
        "✍️ Type your answer below (or /cancel to go back):",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=ReplyKeyboardMarkup(
            [[KeyboardButton("/cancel")]],
            resize_keyboard=True,
            one_time_keyboard=True,
        ),
    )
    return WAITING_ANSWER


async def receive_answer(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """User typed their answer."""
    user = update.effective_user
    answer_text = update.message.text.strip()

    day = context.user_data.get("answering_day")
    question = context.user_data.get("answering_question")

    if not day or not question:
        await update.message.reply_text(
            "Something went wrong. Please try again.",
            reply_markup=_main_menu_keyboard(user.id),
        )
        return ConversationHandler.END

    # Re-check in case of race condition
    if db.already_answered(user.id, day):
        await update.message.reply_text(
            "✋ You already answered today's question.",
            reply_markup=_main_menu_keyboard(user.id),
        )
        return ConversationHandler.END

    answer_id = db.save_answer(user.id, day, question, answer_text)

    # Notify user
    await update.message.reply_text(
        "✅ *Answer submitted!*\nThe admin will review it soon. Stay tuned!",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=_main_menu_keyboard(user.id),
    )

    # Send to admin for evaluation
    username_display = f"@{user.username}" if user.username else f"(id: {user.id})"
    admin_msg = (
        f"📩 *New Answer — Day {day}*\n\n"
        f"👤 *User:* {user.first_name} {username_display}\n"
        f"❓ *Question:* {question}\n"
        f"💬 *Answer:* {answer_text}"
    )
    try:
        await context.bot.send_message(
            chat_id=ADMIN_USER_ID,
            text=admin_msg,
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=_eval_keyboard(answer_id),
        )
    except Exception as exc:
        logger.error("Could not message admin: %s", exc)

    context.user_data.clear()
    return ConversationHandler.END


async def cancel_answer(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    await update.message.reply_text(
        "Cancelled. Back to main menu.",
        reply_markup=_main_menu_keyboard(update.effective_user.id),
    )
    return ConversationHandler.END


# ─────────────────────────── Admin: New Day flow ──────────────────────────────

async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Access denied.")
        return
    await update.message.reply_text(
        "⚙️ *Admin Panel* — choose an action:",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=_admin_panel_keyboard(),
    )


async def start_new_day_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_admin(update.effective_user.id):
        return ConversationHandler.END
    state = db.get_state()
    await update.message.reply_text(
        f"📅 Current day: *{state['current_day']}*\n\n"
        "Type the question for the *new day*, then send it.\n"
        "Or /cancel to abort.",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=ReplyKeyboardMarkup(
            [[KeyboardButton("/cancel")]],
            resize_keyboard=True,
            one_time_keyboard=True,
        ),
    )
    return WAITING_QUESTION


async def receive_new_question(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_admin(update.effective_user.id):
        return ConversationHandler.END

    question = update.message.text.strip()
    new_day = db.advance_day(question)

    await update.message.reply_text(
        f"🚀 *Day {new_day} started!*\n\n"
        f"❓ Question:\n{question}",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=_admin_panel_keyboard(),
    )
    logger.info("Admin started Day %d: %s", new_day, question)
    return ConversationHandler.END


async def cancel_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text(
        "Cancelled.",
        reply_markup=_admin_panel_keyboard() if _is_admin(update.effective_user.id)
        else _main_menu_keyboard(update.effective_user.id),
    )
    return ConversationHandler.END


# ─────────────────────────── Inline button: TRUE / FALSE ─────────────────────

async def evaluate_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()

    if not _is_admin(query.from_user.id):
        await query.answer("⛔ You are not the admin.", show_alert=True)
        return

    data = query.data  # eval_true_<id>  or  eval_false_<id>
    parts = data.split("_")
    verdict_str = parts[1]          # "true" or "false"
    answer_id = int(parts[2])
    is_correct = verdict_str == "true"

    result = db.evaluate_answer(answer_id, is_correct)
    if result is None:
        await query.edit_message_reply_markup(reply_markup=None)
        await query.answer("Already evaluated or not found.", show_alert=True)
        return

    # Update admin message
    verdict_label = "✅ TRUE — +1 point" if is_correct else "❌ FALSE — 0 points"
    original_text = query.message.text or ""
    await query.edit_message_text(
        text=f"{original_text}\n\n*Verdict:* {verdict_label}",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=None,
    )

    # Notify the user
    score_line = f"Your total score: *{result['new_score']}* 🏅" if is_correct else ""
    user_msg = (
        f"📬 *Your answer was reviewed!*\n\n"
        f"Result: {verdict_label}\n"
        f"{score_line}"
    )
    try:
        await context.bot.send_message(
            chat_id=result["user_id"],
            text=user_msg,
            parse_mode=ParseMode.MARKDOWN,
        )
    except Exception as exc:
        logger.warning("Could not notify user %d: %s", result["user_id"], exc)


# ─────────────────────────── /newday command (admin shortcut) ─────────────────

async def cmd_newday(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Admin can also do /newday <question text> directly."""
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Access denied.")
        return

    question = " ".join(context.args).strip()
    if not question:
        await update.message.reply_text(
            "Usage: `/newday <question text>`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    new_day = db.advance_day(question)
    await update.message.reply_text(
        f"🚀 *Day {new_day} started!*\n\nQuestion:\n{question}",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=_admin_panel_keyboard(),
    )


# ─────────────────────────── Pending answers (admin) ─────────────────────────

async def pending_answers(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Access denied.")
        return

    rows = db.get_pending_answers()
    if not rows:
        await update.message.reply_text(
            "✅ No pending answers right now.",
            reply_markup=_admin_panel_keyboard(),
        )
        return

    for row in rows:
        username_display = f"@{row['username']}" if row["username"] else f"(id: {row['user_id']})"
        msg = (
            f"📩 *Pending — Day {row['day']}*\n\n"
            f"👤 {row['first_name']} {username_display}\n"
            f"❓ {row['question']}\n"
            f"💬 {row['answer_text']}"
        )
        await update.message.reply_text(
            msg,
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=_eval_keyboard(row["id"]),
        )


# ─────────────────────────── Day stats (admin) ───────────────────────────────

async def day_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Access denied.")
        return

    state = db.get_state()
    day = state["current_day"]
    if day == 0:
        await update.message.reply_text(
            "No day has started yet.",
            reply_markup=_admin_panel_keyboard(),
        )
        return

    stats = db.get_day_stats(day)
    await update.message.reply_text(
        f"📈 *Day {day} Stats*\n\n"
        f"📝 Total answers: {stats['total']}\n"
        f"✅ Correct (TRUE): {stats['correct']}\n"
        f"❌ Incorrect (FALSE): {stats['total'] - stats['correct']}",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=_admin_panel_keyboard(),
    )


# ─────────────────────────── Score & Leaderboard ─────────────────────────────

async def my_score(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    db.upsert_user(user.id, user.username, user.first_name)
    row = db.get_user(user.id)
    score = row["score"] if row else 0
    await update.message.reply_text(
        f"📊 *Your Score*\n\n"
        f"👤 {user.first_name}\n"
        f"⭐ Score: *{score}* point(s)",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=_main_menu_keyboard(user.id),
    )


async def leaderboard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    rows = db.get_leaderboard(10)
    if not rows:
        await update.message.reply_text(
            "🏆 No scores yet. Be the first!",
            reply_markup=_main_menu_keyboard(update.effective_user.id),
        )
        return

    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏆 *Leaderboard — Top 10*\n"]
    for i, row in enumerate(rows):
        medal = medals[i] if i < 3 else f"{i+1}."
        name = row["first_name"]
        if row["username"]:
            name += f" (@{row['username']})"
        lines.append(f"{medal} {name} — *{row['score']}* pt(s)")

    await update.message.reply_text(
        "\n".join(lines),
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=_main_menu_keyboard(update.effective_user.id),
    )


# ─────────────────────────── Back to main menu ───────────────────────────────

async def back_to_main(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "🏠 Back to main menu.",
        reply_markup=_main_menu_keyboard(update.effective_user.id),
    )


# ─────────────────────────── Unknown text fallback ───────────────────────────

async def unknown_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Use the buttons below to navigate. 👇",
        reply_markup=_main_menu_keyboard(update.effective_user.id),
    )


# ─────────────────────────── Main ────────────────────────────────────────────

def main() -> None:
    db.init_db()
    logger.info("Database initialised.")

    app = Application.builder().token(BOT_TOKEN).build()

    # ── User: answer conversation ──
    user_conv = ConversationHandler(
        entry_points=[
            MessageHandler(filters.Regex("^📝 Answer Today's Question$"), ask_answer)
        ],
        states={
            WAITING_ANSWER: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_answer)
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel_answer)],
        allow_reentry=True,
    )

    # ── Admin: new day conversation ──
    admin_conv = ConversationHandler(
        entry_points=[
            MessageHandler(filters.Regex("^📅 New Day / New Question$"), start_new_day_prompt)
        ],
        states={
            WAITING_QUESTION: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_new_question)
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel_admin)],
        allow_reentry=True,
    )

    # ── Register handlers ──
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("newday", cmd_newday))
    app.add_handler(CommandHandler("score", my_score))
    app.add_handler(CommandHandler("leaderboard", leaderboard))

    app.add_handler(user_conv)
    app.add_handler(admin_conv)

    app.add_handler(CallbackQueryHandler(evaluate_callback, pattern=r"^eval_(true|false)_\d+$"))

    app.add_handler(MessageHandler(filters.Regex("^⚙️ Admin Panel$"), admin_panel))
    app.add_handler(MessageHandler(filters.Regex("^📋 Pending Answers$"), pending_answers))
    app.add_handler(MessageHandler(filters.Regex("^📈 Day Stats$"), day_stats))
    app.add_handler(MessageHandler(filters.Regex("^🏆 Leaderboard$"), leaderboard))
    app.add_handler(MessageHandler(filters.Regex("^📊 My Score$"), my_score))
    app.add_handler(MessageHandler(filters.Regex("^🔙 Back to Main Menu$"), back_to_main))

    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, unknown_message))

    logger.info("Bot is starting... (Ctrl-C to stop)")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()

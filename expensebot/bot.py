"""Telegram layer only. Works in private chats only."""
import calendar
import hmac
import json
import logging
import os
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup as Markup, Update
from telegram.error import TelegramError
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          MessageHandler, filters)

from . import reports, service
from .backup import run_backup
from .money import fmt, to_paise
from .parsing import CATEGORIES, Expense, gemini, parse_image, parse_voice
from .storage import Store

IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger(__name__)

PRIVACY = (
    "The bot stores your Telegram ID, expenses and unread messages. "
    "The person running it can see this data. "
    "Your text messages, voice notes and payment screenshots are sent to Google's Gemini API. "
    "On the free tier they may be used to improve Google's products. "
    "Voice and image data is not stored by this bot after processing. "
    "Don't type account or card numbers. "
    "Data of deleted users (via /deleteme) is erased immediately and not included in backups made after deletion. "
    "Automatic backups are kept for 7 days then deleted. "
    "/deleteme erases all your data from the bot."
)
HELP = (
    "Tell me what you paid, e.g. 'paid 250 at Chai Point'.\n"
    "Commands:\n"
    "/summary – this month\n"
    "/report [pie|compare|merchants|YYYY-MM-DD YYYY-MM-DD] – charts & stats\n"
    "/export – CSV of all expenses\n"
    "/budget 25000 – set monthly budget\n"
    "/catbudget Food 5000 – per-category budget\n"
    "/edit <id> – edit an expense\n"
    "/delete <id> – delete an expense\n"
    "/recent – list recent expenses with IDs\n"
    "/recurring – manage recurring expenses\n"
    "/daily on|off – daily summary at 9 pm\n"
    "/monthend on|off – month-end summary\n"
    "/retry /privacy /deleteme confirm"
)

CONFIRM_TTL_HOURS = 24


def today() -> date:
    return datetime.now(IST).date()


def now_ist() -> datetime:
    return datetime.now(IST)


def keyboard(reply: service.Reply) -> Markup | None:
    rows = []
    for i, label in reply.expense_ids:
        if i < 0:
            # negative id = delete confirmation request (from natural-language delete intent)
            real_id = -i
            rows.append([Button("✅ Yes, delete", callback_data=f"del_confirm:{real_id}"),
                         Button("❌ Cancel", callback_data=f"del_cancel:{real_id}")])
        else:
            rows.append([Button(f"Category: {label}"[:40], callback_data=f"cat:{i}"),
                         Button("Undo", callback_data=f"undo:{i}")])
    return Markup(rows) if rows else None


def _confirm_keyboard(confirm_id: int, yes_label: str = "✅ Yes, save it") -> Markup:
    return Markup([[Button(yes_label, callback_data=f"confirm_yes:{confirm_id}"),
                    Button("❌ Cancel", callback_data=f"confirm_no:{confirm_id}")]])


def build(token: str, store: Store, llm, llm_image, invite_code: str,
          daily_limit: int = 25, max_users: int = 20,
          db_path: str = "expenses_multi.db") -> Application:
    app = Application.builder().token(token).concurrent_updates(True).build()
    private = filters.ChatType.PRIVATE
    in_flight: set[int] = set()
    bad_joins: dict[int, int] = {}

    def member(fn):
        async def wrapped(u: Update, c: ContextTypes.DEFAULT_TYPE) -> None:
            if store.is_member(u.effective_user.id):
                await fn(u, c, u.effective_user.id)
            else:
                await u.effective_message.reply_text("This bot is invite-only. Send /join CODE")
        return wrapped

    async def send(bot, user_id: int, reply: service.Reply) -> None:
        if reply.image:
            await bot.send_photo(user_id, reply.image,
                                 caption=reply.image_caption or "",
                                 reply_markup=keyboard(reply))
        else:
            await bot.send_message(user_id, reply.text, reply_markup=keyboard(reply))

    async def join(u: Update, c) -> None:
        uid, msg = u.effective_user.id, u.effective_message
        if not store.is_member(uid):
            code = c.args[0] if c.args else ""
            if bad_joins.get(uid, 0) >= 5:
                return
            if not hmac.compare_digest(code.encode(), invite_code.encode()):
                bad_joins[uid] = bad_joins.get(uid, 0) + 1
                await msg.reply_text("Send /join CODE with your invite code.")
                return
            if store.member_count() >= max_users:
                await msg.reply_text("The bot is full.")
                return
            store.join(uid)
        await msg.reply_text(f"{HELP}\n\n{PRIVACY}")

    async def privacy(u: Update, c) -> None:
        await u.effective_message.reply_text(PRIVACY)

    async def on_text(u: Update, c, uid: int) -> None:
        msg = u.effective_message
        sent = msg.date.astimezone(IST).date()
        in_flight.add(u.update_id)
        try:
            reply = await service.handle(store, llm, uid, u.update_id, msg.text, sent,
                                         today(), daily_limit)
        finally:
            in_flight.discard(u.update_id)
        if reply:
            await send(c.bot, uid, reply)

    async def on_voice(u: Update, c, uid: int) -> None:
        msg = u.effective_message
        if not store.take_call(uid, today(), daily_limit):
            await msg.reply_text("Daily model limit reached. Try again tomorrow.")
            return
        await msg.reply_text("Processing voice note…")
        try:
            voice_file = await msg.voice.get_file()
            audio_bytes = await voice_file.download_as_bytearray()
            # Transcribe via Gemini (audio/ogg)
            parsed = await __import__("asyncio").to_thread(
                parse_voice_bytes, bytes(audio_bytes), today(), llm_image)
        except Exception as e:
            log.warning("Voice parse failed: %s", type(e).__name__)
            await msg.reply_text("Could not process voice note.")
            return
        if not parsed or not parsed.expenses:
            clarify = parsed.clarify if parsed else "Could not extract an expense."
            await msg.reply_text(clarify)
            return
        # Store as pending confirmation
        expires = (now_ist() + timedelta(hours=CONFIRM_TTL_HOURS)).isoformat()
        for e in parsed.expenses:
            data = {"paise": e.paise, "merchant": e.merchant,
                    "category": e.category, "day": e.day.isoformat()}
            cid = store.add_pending_confirm(uid, "voice", data, expires)
            await msg.reply_text(
                f"Voice: {fmt(e.paise)} at {e.merchant} ({e.category}, {e.day:%d %b}) — save it?",
                reply_markup=_confirm_keyboard(cid))

    async def on_photo(u: Update, c, uid: int) -> None:
        msg = u.effective_message
        if not store.take_call(uid, today(), daily_limit):
            await msg.reply_text("Daily model limit reached.")
            return
        await msg.reply_text("Processing screenshot…")
        try:
            photo = msg.photo[-1]  # largest resolution
            photo_file = await photo.get_file()
            img_bytes = await photo_file.download_as_bytearray()
            parsed = await __import__("asyncio").to_thread(
                parse_image, bytes(img_bytes), "image/jpeg", today(), llm_image)
        except Exception as e:
            log.warning("Photo parse failed: %s", type(e).__name__)
            await msg.reply_text("Could not read the screenshot.")
            return
        if not parsed or not parsed.expenses:
            clarify = parsed.clarify if parsed else "Could not extract payment details."
            await msg.reply_text(clarify)
            return
        expires = (now_ist() + timedelta(hours=CONFIRM_TTL_HOURS)).isoformat()
        for e in parsed.expenses:
            data = {"paise": e.paise, "merchant": e.merchant,
                    "category": e.category, "day": e.day.isoformat()}
            cid = store.add_pending_confirm(uid, "photo", data, expires)
            await msg.reply_text(
                f"Screenshot: {fmt(e.paise)} at {e.merchant} ({e.category}, {e.day:%d %b}) — save it?",
                reply_markup=_confirm_keyboard(cid))

    async def help_(u: Update, c, uid: int) -> None:
        await u.effective_message.reply_text(HELP)

    async def budget_cmd(u: Update, c, uid: int) -> None:
        if c.args:
            try:
                store.set_budget(uid, to_paise(c.args[0]))
            except ValueError:
                await u.effective_message.reply_text("Usage: /budget 25000")
                return
        await u.effective_message.reply_text(reports.budget_line(store, uid, today()))

    async def catbudget_cmd(u: Update, c, uid: int) -> None:
        args = c.args or []
        if len(args) == 0:
            budgets = store.all_cat_budgets(uid)
            if not budgets:
                await u.effective_message.reply_text(
                    "No per-category budgets set.\nUsage: /catbudget Food 5000")
                return
            lines = [f"{cat}: {fmt(p)}" for cat, p in budgets]
            await u.effective_message.reply_text("Category budgets:\n" + "\n".join(lines))
            return
        if len(args) == 1 and args[0].lower() == "clear":
            await u.effective_message.reply_text(
                "Usage: /catbudget Food clear  or  /catbudget Food 5000")
            return
        if len(args) >= 2:
            cat_input, amount_or_clear = args[0], args[1]
            cat = next((c for c in CATEGORIES if c.lower() == cat_input.lower()), None)
            if not cat:
                await u.effective_message.reply_text(
                    f"Unknown category. Options: {', '.join(CATEGORIES)}")
                return
            if amount_or_clear.lower() == "clear":
                store.remove_cat_budget(uid, cat)
                await u.effective_message.reply_text(f"Removed budget for {cat}.")
                return
            try:
                store.set_cat_budget(uid, cat, to_paise(amount_or_clear))
                await u.effective_message.reply_text(
                    f"{cat} budget set to {fmt(to_paise(amount_or_clear))}.")
            except ValueError:
                await u.effective_message.reply_text("Usage: /catbudget Food 5000")
            return
        await u.effective_message.reply_text("Usage: /catbudget Food 5000")

    async def summary_cmd(u: Update, c, uid: int) -> None:
        rows = store.rows(uid, *reports.month_range(today()))
        await u.effective_message.reply_text(
            reports.summary(rows, f"{today():%B %Y}") + "\n\n" + reports.budget_line(store, uid, today()))

    async def report_cmd(u: Update, c, uid: int) -> None:
        args = c.args or []
        t = today()
        start, end = reports.month_range(t)

        if args and args[0].lower() == "pie":
            rows = store.rows(uid, start, end)
            if not rows:
                await u.effective_message.reply_text("No expenses this month.")
                return
            img = reports.pie_chart(rows, f"{t:%B %Y}")
            await u.effective_message.reply_photo(img,
                caption=f"Total: {fmt(sum(r[3] for r in rows))}")

        elif args and args[0].lower() == "compare":
            rows_this = store.rows(uid, start, end)
            prev_start, prev_end = reports.prev_month_range(t)
            rows_prev = store.rows(uid, prev_start, prev_end)
            if not rows_this and not rows_prev:
                await u.effective_message.reply_text("No data to compare.")
                return
            img = reports.comparison_chart(
                rows_this, rows_prev, f"{t:%B %Y}", f"{prev_end:%B %Y}")
            caption = reports.comparison_text(
                rows_this, rows_prev, f"{t:%B %Y}", f"{prev_end:%B %Y}")
            await u.effective_message.reply_photo(img, caption=caption[:1024])

        elif args and args[0].lower() == "merchants":
            rows = store.rows(uid, start, end)
            await u.effective_message.reply_text(
                reports.top_merchants_text(rows) or "No expenses this month.")

        elif len(args) == 2:
            try:
                custom_start = date.fromisoformat(args[0])
                custom_end = date.fromisoformat(args[1])
            except ValueError:
                await u.effective_message.reply_text(
                    "Usage: /report YYYY-MM-DD YYYY-MM-DD")
                return
            rows = store.rows(uid, custom_start, custom_end)
            title = f"{custom_start:%d %b %Y} to {custom_end:%d %b %Y}"
            if not rows:
                await u.effective_message.reply_text(f"No expenses for {title}.")
                return
            await u.effective_message.reply_photo(
                reports.chart(rows, title),
                caption=reports.summary(rows, title)[:1024])

        else:
            rows = store.rows(uid, start, end)
            if not rows:
                await u.effective_message.reply_text("No expenses this month.")
                return
            await u.effective_message.reply_photo(
                reports.chart(rows, f"{t:%B %Y}"),
                caption=f"Total: {fmt(sum(r[3] for r in rows))}\n\nTips: /report pie  /report compare  /report merchants  /report YYYY-MM-DD YYYY-MM-DD")

    async def export_cmd(u: Update, c, uid: int) -> None:
        rows = store.rows(uid, date(2000, 1, 1), today())
        await u.effective_message.reply_document(reports.to_csv(rows), filename="expenses.csv")

    async def retry_cmd(u: Update, c, uid: int) -> None:
        replies = await service.retry(store, llm, today(), daily_limit, in_flight, uid)
        for owner, reply in replies:
            await send(c.bot, owner, reply)
        if not replies:
            await u.effective_message.reply_text(
                f"Nothing retried. {len(store.pending(uid))} waiting.")

    async def deleteme_cmd(u: Update, c, uid: int) -> None:
        if c.args != ["confirm"]:
            await u.effective_message.reply_text("This erases all your data. Send /deleteme confirm")
            return
        store.delete_user(uid)
        await u.effective_message.reply_text("Your data has been erased from the bot.")

    async def recent_cmd(u: Update, c, uid: int) -> None:
        t = today()
        start, end = reports.month_range(t)
        rows = store.rows_with_id(uid, start, end)
        if not rows:
            await u.effective_message.reply_text("No expenses this month.")
            return
        lines = [f"ID {eid}: {fmt(p)} · {cat} · {merch} · {d}" for eid, d, merch, cat, p in rows[:20]]
        await u.effective_message.reply_text("\n".join(lines))

    async def edit_cmd(u: Update, c, uid: int) -> None:
        if not c.args:
            await u.effective_message.reply_text("Usage: /edit <expense_id>")
            return
        try:
            eid = int(c.args[0])
        except ValueError:
            await u.effective_message.reply_text("Usage: /edit <expense_id>")
            return
        row = store.expense_by_id(uid, eid)
        if not row:
            await u.effective_message.reply_text("Expense not found.")
            return
        _, paise, merchant, category, day = row
        buttons = [
            [Button("Amount", callback_data=f"edit_field:{eid}:amount"),
             Button("Merchant", callback_data=f"edit_field:{eid}:merchant")],
            [Button("Date", callback_data=f"edit_field:{eid}:date"),
             Button("Category", callback_data=f"edit_field:{eid}:category")],
        ]
        await u.effective_message.reply_text(
            f"Editing: {fmt(paise)} · {category} · {merchant} · {day}\nWhat to change?",
            reply_markup=Markup(buttons))

    async def delete_cmd(u: Update, c, uid: int) -> None:
        if not c.args:
            await u.effective_message.reply_text("Usage: /delete <expense_id>")
            return
        try:
            eid = int(c.args[0])
        except ValueError:
            await u.effective_message.reply_text("Usage: /delete <expense_id>")
            return
        row = store.expense_by_id(uid, eid)
        if not row:
            await u.effective_message.reply_text("Expense not found.")
            return
        _, paise, merchant, category, day = row
        buttons = [[Button("✅ Yes, delete", callback_data=f"del_confirm:{eid}"),
                    Button("❌ Cancel", callback_data=f"del_cancel:{eid}")]]
        await u.effective_message.reply_text(
            f"Delete {fmt(paise)} · {category} · {merchant} · {day}?",
            reply_markup=Markup(buttons))

    async def recurring_cmd(u: Update, c, uid: int) -> None:
        args = c.args or []
        if not args or args[0].lower() == "list":
            recs = store.list_recurring(uid)
            if not recs:
                await u.effective_message.reply_text(
                    "No recurring expenses.\n"
                    "Add one: /recurring add 15000 Rent Bills 1 Monthly Rent")
                return
            lines = []
            for rid, paise, merch, cat, dom, label in recs:
                lines.append(f"ID {rid}: {label} — {fmt(paise)} · {cat} · day {dom}")
            await u.effective_message.reply_text("\n".join(lines))

        elif args[0].lower() == "add":
            # /recurring add <amount> <merchant> <category> <day_of_month> <label...>
            if len(args) < 6:
                await u.effective_message.reply_text(
                    "Usage: /recurring add <amount> <merchant> <category> <day_of_month> <label>")
                return
            try:
                paise = to_paise(args[1])
                merchant = args[2]
                cat_input = args[3]
                cat = next((c2 for c2 in CATEGORIES if c2.lower() == cat_input.lower()), "Other")
                dom = int(args[4])
                if not 1 <= dom <= 31:
                    raise ValueError("day out of range")
                label = " ".join(args[5:])
            except (ValueError, IndexError):
                await u.effective_message.reply_text(
                    "Usage: /recurring add <amount> <merchant> <category> <day_of_month> <label>")
                return
            rid = store.add_recurring(uid, paise, merchant, cat, dom, label)
            await u.effective_message.reply_text(
                f"Added recurring #{rid}: {label} — {fmt(paise)} on day {dom}.")

        elif args[0].lower() == "remove":
            if len(args) < 2:
                await u.effective_message.reply_text("Usage: /recurring remove <id>")
                return
            try:
                rid = int(args[1])
            except ValueError:
                await u.effective_message.reply_text("Usage: /recurring remove <id>")
                return
            if store.remove_recurring(uid, rid):
                await u.effective_message.reply_text(f"Removed recurring #{rid}.")
            else:
                await u.effective_message.reply_text("Not found.")
        else:
            await u.effective_message.reply_text(
                "Usage: /recurring [list|add|remove]")

    async def daily_cmd(u: Update, c, uid: int) -> None:
        args = c.args or []
        if not args or args[0].lower() not in ("on", "off"):
            prefs = store.get_prefs(uid)
            status = "on" if prefs["daily_summary"] else "off"
            await u.effective_message.reply_text(
                f"Daily summary is {status}. Toggle: /daily on  or  /daily off")
            return
        val = args[0].lower() == "on"
        store.set_pref(uid, "daily_summary", val)
        await u.effective_message.reply_text(
            f"Daily summary turned {'on' if val else 'off'}.")

    async def monthend_cmd(u: Update, c, uid: int) -> None:
        args = c.args or []
        if not args or args[0].lower() not in ("on", "off"):
            prefs = store.get_prefs(uid)
            status = "on" if prefs["monthend_summary"] else "off"
            await u.effective_message.reply_text(
                f"Month-end summary is {status}. Toggle: /monthend on  or  /monthend off")
            return
        val = args[0].lower() == "on"
        store.set_pref(uid, "monthend_summary", val)
        await u.effective_message.reply_text(
            f"Month-end summary turned {'on' if val else 'off'}.")

    # --- Inline button handler ---

    # We need a small state machine for edit field → value input.
    # Store pending edits in memory (keyed by user_id).
    pending_edits: dict[int, dict] = {}  # uid -> {expense_id, field}

    async def on_button(u: Update, c) -> None:
        q = u.callback_query
        uid = q.from_user.id
        await q.answer()
        if not store.is_member(uid):
            return
        parts = q.data.split(":")
        action = parts[0]

        if action == "cat":
            expense_id = int(parts[1])
            buttons = [Button(n, callback_data=f"set:{expense_id}:{n}") for n in CATEGORIES]
            await c.bot.send_message(uid, "Pick a category",
                                     reply_markup=Markup([buttons[:3], buttons[3:]]))

        elif action == "set" and len(parts) >= 3 and parts[2] in CATEGORIES:
            expense_id = int(parts[1])
            ok = store.recategorise(uid, expense_id, parts[2])
            await q.edit_message_text(f"Moved to {parts[2]}. I'll remember it." if ok else "Not found.")

        elif action == "undo":
            expense_id = int(parts[1])
            ok = store.delete(uid, expense_id)
            await c.bot.send_message(uid, ("Removed.\n" if ok else "Not found.\n")
                                     + reports.budget_line(store, uid, today()))

        elif action == "edit_field":
            expense_id, field = int(parts[1]), parts[2]
            pending_edits[uid] = {"expense_id": expense_id, "field": field}
            if field == "category":
                buttons = [Button(n, callback_data=f"edit_set:{expense_id}:category:{n}")
                           for n in CATEGORIES]
                await c.bot.send_message(uid, "Pick new category:",
                                         reply_markup=Markup([buttons[:3], buttons[3:]]))
            else:
                prompts = {"amount": "Send new amount (e.g. 350):",
                           "merchant": "Send new merchant name:",
                           "date": "Send new date (YYYY-MM-DD):"}
                await c.bot.send_message(uid, prompts[field])

        elif action == "edit_set" and len(parts) >= 4:
            expense_id, field, value = int(parts[1]), parts[2], parts[3]
            pending_edits.pop(uid, None)
            _apply_edit(store, uid, expense_id, field, value, q, c)

        elif action == "del_confirm":
            expense_id = int(parts[1])
            ok = store.delete(uid, expense_id)
            await q.edit_message_text("Deleted." if ok else "Not found.")
            if ok:
                await c.bot.send_message(uid, reports.budget_line(store, uid, today()))

        elif action == "del_cancel":
            await q.edit_message_text("Cancelled.")

        elif action == "confirm_yes":
            confirm_id = int(parts[1])
            row = store.get_pending_confirm(confirm_id, uid)
            if not row:
                await q.edit_message_text("Expired or already handled.")
                return
            _, act, raw_data = row
            data = json.loads(raw_data)
            store.delete_pending_confirm(confirm_id)
            e = Expense(paise=data["paise"], merchant=data["merchant"],
                        category=data["category"], day=date.fromisoformat(data["day"]))
            # Use a synthetic update_id derived from confirm_id to avoid collisions
            fake_uid = -(confirm_id * 1000 + uid % 1000)
            saved = store.add(uid, fake_uid, [e])
            if saved:
                eid, exp = saved[0]
                alerts = service.check_budget_alerts(store, uid, today())
                text = (f"✅ Saved: {fmt(exp.paise)} · {exp.category} · {exp.merchant} · {exp.day:%d %b}\n"
                        + reports.budget_line(store, uid, today())
                        + ("\n" + "\n".join(alerts) if alerts else ""))
                await q.edit_message_text(text)
            else:
                await q.edit_message_text("Already saved.")

        elif action == "confirm_no":
            confirm_id = int(parts[1])
            store.delete_pending_confirm(confirm_id)
            await q.edit_message_text("Cancelled.")

        elif action == "rec_confirm":
            # recurring confirmation: rec_confirm:<rec_id>
            rec_id = int(parts[1])
            rec = store.get_recurring(uid, rec_id)
            if not rec:
                await q.edit_message_text("Recurring expense not found.")
                return
            _, paise, merchant, category, dom, label = rec
            e = Expense(paise=paise, merchant=merchant, category=category, day=today())
            fake_uid = -(rec_id * 10000 + uid % 10000)
            store.add(uid, fake_uid, [e])
            alerts = service.check_budget_alerts(store, uid, today())
            text = (f"✅ Logged recurring: {label} — {fmt(paise)}\n"
                    + reports.budget_line(store, uid, today())
                    + ("\n" + "\n".join(alerts) if alerts else ""))
            await q.edit_message_text(text)

        elif action == "rec_skip":
            await q.edit_message_text("Skipped.")

    # Edit value received as a text message
    async def on_text_with_edit(u: Update, c, uid: int) -> None:
        if uid in pending_edits:
            info = pending_edits.pop(uid)
            expense_id, field = info["expense_id"], info["field"]
            value_text = u.effective_message.text.strip()
            if field == "amount":
                try:
                    value = to_paise(value_text)
                except ValueError:
                    await u.effective_message.reply_text("Invalid amount.")
                    return
                ok = store.update_expense(uid, expense_id, "paise", value)
            elif field == "merchant":
                ok = store.update_expense(uid, expense_id, "merchant", value_text[:60])
            elif field == "date":
                try:
                    d = date.fromisoformat(value_text)
                    if d > today():
                        raise ValueError("future")
                    ok = store.update_expense(uid, expense_id, "day", d.isoformat())
                except ValueError:
                    await u.effective_message.reply_text("Invalid date. Use YYYY-MM-DD.")
                    return
            else:
                ok = False
            await u.effective_message.reply_text("Updated." if ok else "Not found.")
        else:
            await on_text(u, c, uid)

    # --- Scheduled jobs ---

    async def retry_job(c) -> None:
        for owner, reply in await service.retry(store, llm, today(), max(daily_limit - 5, 1), in_flight):
            try:
                await send(c.bot, owner, reply)
            except TelegramError as e:
                log.warning("could not notify: %s", type(e).__name__)

    async def recurring_job(c) -> None:
        """Check all recurring expenses and prompt users on the due date."""
        t = today()
        last_day = calendar.monthrange(t.year, t.month)[1]
        for rec_id, uid, paise, merchant, category, dom, label in store.all_recurring():
            # clamp to last day of month for short months
            effective_day = min(dom, last_day)
            if t.day != effective_day:
                continue
            if not store.is_member(uid):
                continue
            try:
                await c.bot.send_message(
                    uid,
                    f"Recurring due today: {label} — {fmt(paise)} ({category})\nLog it?",
                    reply_markup=Markup([[
                        Button("✅ Yes", callback_data=f"rec_confirm:{rec_id}"),
                        Button("❌ Skip", callback_data=f"rec_skip:{rec_id}"),
                    ]]))
            except TelegramError as e:
                log.warning("could not send recurring prompt: %s", type(e).__name__)

    async def daily_summary_job(c) -> None:
        t = today()
        for uid in store.users_with_pref("daily_summary"):
            try:
                rows = store.rows(uid, t, t)
                total = sum(r[3] for r in rows)
                if total == 0:
                    continue
                text = f"Daily summary for {t:%d %b}:\n{reports.summary(rows, '')}\n{reports.budget_line(store, uid, t)}"
                await c.bot.send_message(uid, text)
            except TelegramError as e:
                log.warning("daily summary failed: %s", type(e).__name__)

    async def monthend_summary_job(c) -> None:
        t = today()
        _, last = reports.month_range(t)
        if t != last:
            return
        for uid in store.users_with_pref("monthend_summary"):
            try:
                rows = store.rows(uid, *reports.month_range(t))
                text = (f"Month-end summary for {t:%B %Y}:\n"
                        + reports.summary(rows, "")
                        + "\n" + reports.budget_line(store, uid, t))
                await c.bot.send_message(uid, text)
            except TelegramError as e:
                log.warning("monthend summary failed: %s", type(e).__name__)

    async def backup_job(c) -> None:
        try:
            run_backup(db_path, today())
        except Exception as e:
            log.warning("backup failed: %s", type(e).__name__)

    async def expire_confirms_job(c) -> None:
        store.expire_pending_confirms(now_ist().isoformat())

    # --- Wire up handlers ---
    for name, fn in [("join", join), ("privacy", privacy)]:
        app.add_handler(CommandHandler(name, fn, filters=private))
    for name, fn in [
        ("start", help_), ("budget", budget_cmd), ("summary", summary_cmd),
        ("report", report_cmd), ("export", export_cmd), ("retry", retry_cmd),
        ("deleteme", deleteme_cmd), ("catbudget", catbudget_cmd),
        ("recent", recent_cmd), ("edit", edit_cmd), ("delete", delete_cmd),
        ("recurring", recurring_cmd), ("daily", daily_cmd), ("monthend", monthend_cmd),
    ]:
        app.add_handler(CommandHandler(name, member(fn), filters=private))

    app.add_handler(MessageHandler(
        private & filters.TEXT & ~filters.COMMAND & filters.UpdateType.MESSAGE,
        member(on_text_with_edit)))
    app.add_handler(MessageHandler(
        private & filters.VOICE & filters.UpdateType.MESSAGE, member(on_voice)))
    app.add_handler(MessageHandler(
        private & filters.PHOTO & filters.UpdateType.MESSAGE, member(on_photo)))
    app.add_handler(CallbackQueryHandler(on_button))

    jq = app.job_queue
    jq.run_repeating(retry_job, interval=900, first=30)
    jq.run_repeating(recurring_job, interval=3600, first=60)  # check every hour
    jq.run_repeating(expire_confirms_job, interval=3600, first=120)
    # Daily summary at 21:00 IST = 15:30 UTC
    jq.run_daily(daily_summary_job, time=__import__("datetime").time(15, 30, 0))
    # Month-end check at 20:00 IST = 14:30 UTC
    jq.run_daily(monthend_summary_job, time=__import__("datetime").time(14, 30, 0))
    # Backup at 03:00 IST = 21:30 UTC previous day
    jq.run_daily(backup_job, time=__import__("datetime").time(21, 30, 0))

    return app


def parse_voice_bytes(audio_bytes: bytes, today: date, llm_image) -> "Parsed | None":
    """Transcribe audio via Gemini and extract expenses."""
    from .parsing import parse_voice
    # Send audio as ogg/opus to Gemini for transcription + extraction
    prompt = (f"This is a voice note sent to an expense tracker. Today is {today}. "
              "Listen to it and extract any expenses mentioned. "
              "Reply with JSON: {\"expenses\":[{\"amount\":250,\"merchant\":\"Name\","
              "\"category\":\"Food\",\"date\":\"YYYY-MM-DD\"}]} "
              "or {\"clarify\":\"question\"}. "
              f"Categories: Food, Travel, Shopping, Bills, Fun, Other.")
    raw = llm_image(prompt, audio_bytes, "audio/ogg")
    import json
    from .parsing import _parse_json
    return _parse_json(raw, today)


def main() -> None:
    load_dotenv()
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    env = os.environ
    code = env["INVITE_CODE"]
    if len(code) < 8:
        raise SystemExit("INVITE_CODE must be at least 8 characters")
    text_llm, image_llm = gemini(env["GEMINI_API_KEY"], env["GEMINI_MODEL"])
    db_path = env.get("DB_PATH", "expenses_multi.db")
    app = build(env["TELEGRAM_TOKEN"], Store(db_path), text_llm, image_llm, code,
                int(env.get("DAILY_LIMIT", "25")), int(env.get("MAX_USERS", "20")),
                db_path=db_path)
    app.run_polling()


if __name__ == "__main__":
    main()

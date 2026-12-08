"""Messaging-independent logic. Model calls run in a thread so users don't block each other."""
import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from .money import fmt
from .parsing import CATEGORIES, Llm, Parsed, get_known_category, parse_fallback, parse_llm
from .reports import (budget_line, by_category, comparison_chart, comparison_text,
                      month_range, pie_chart, prev_month_range, summary, top_merchants_text,
                      chart)
from .storage import Store

log = logging.getLogger(__name__)
MAX_TEXT = 500
_ALERT_THRESHOLDS = (50, 80, 100)


@dataclass
class Reply:
    text: str
    expense_ids: list[tuple[int, str]] = field(default_factory=list)  # (id, label)
    image: bytes | None = None           # PNG bytes → bot sends photo
    image_caption: str | None = None


def check_budget_alerts(store: Store, user_id: int, today: date) -> list[str]:
    month = today.strftime("%Y-%m")
    start, end = month_range(today)
    rows = store.rows(user_id, start, end)
    total_spent = sum(r[3] for r in rows)
    budget = store.budget(user_id)
    messages = []

    for pct in _ALERT_THRESHOLDS:
        if total_spent >= budget * pct // 100 and not store.alert_sent(user_id, month, pct):
            store.mark_alert_sent(user_id, month, pct)
            if pct == 100:
                messages.append(f"🚨 You've hit your monthly budget of {fmt(budget)}!")
            else:
                messages.append(f"⚠️ {pct}% of your monthly budget ({fmt(budget)}) used.")

    by_cat: dict[str, int] = defaultdict(int)
    for _, _, cat, paise in rows:
        by_cat[cat] += paise
    for cat, cat_budget in store.all_cat_budgets(user_id):
        cat_spent = by_cat.get(cat, 0)
        for pct in _ALERT_THRESHOLDS:
            if cat_spent >= cat_budget * pct // 100 and not store.cat_alert_sent(user_id, month, cat, pct):
                store.mark_cat_alert_sent(user_id, month, cat, pct)
                if pct == 100:
                    messages.append(f"🚨 {cat} budget of {fmt(cat_budget)} reached!")
                else:
                    messages.append(f"⚠️ {cat}: {pct}% of {fmt(cat_budget)} budget used.")
    return messages


def _apply_intent(store: Store, user_id: int, intent, today: date) -> Reply:
    kind, data = intent.kind, intent.data

    if kind == "set_budget":
        store.set_budget(user_id, data["paise"])
        return Reply(f"Monthly budget set to {fmt(data['paise'])}.\n"
                     + budget_line(store, user_id, today))

    if kind == "set_cat_budget":
        store.set_cat_budget(user_id, data["category"], data["paise"])
        return Reply(f"{data['category']} budget set to {fmt(data['paise'])}.")

    if kind == "remove_cat_budget":
        ok = store.remove_cat_budget(user_id, data["category"])
        return Reply(f"Removed {data['category']} budget." if ok else f"No budget set for {data['category']}.")

    if kind == "list_cat_budgets":
        budgets = store.all_cat_budgets(user_id)
        if not budgets:
            return Reply("No per-category budgets set.\nExample: \"food budget 5000\"")
        lines = [f"{cat}: {fmt(p)}" for cat, p in budgets]
        return Reply("Category budgets:\n" + "\n".join(lines))

    if kind == "add_recurring":
        rid = store.add_recurring(user_id, data["paise"], data["merchant"],
                                  data["category"], data["day_of_month"], data["label"])
        return Reply(f"Added recurring #{rid}: {data['label']} — "
                     f"{fmt(data['paise'])} on day {data['day_of_month']}.")

    if kind == "list_recurring":
        recs = store.list_recurring(user_id)
        if not recs:
            return Reply("No recurring expenses.\nExample: \"remind me rent 15000 on the 1st\"")
        lines = [f"#{rid}: {label} — {fmt(p)} · {cat} · day {dom}"
                 for rid, p, _, cat, dom, label in recs]
        return Reply("\n".join(lines))

    if kind == "remove_recurring":
        ok = store.remove_recurring(user_id, data["id"])
        return Reply(f"Removed recurring #{data['id']}." if ok else "Not found.")

    if kind == "set_pref":
        store.set_pref(user_id, data["key"], data["value"])
        label = "Daily summary" if data["key"] == "daily_summary" else "Month-end summary"
        state = "on" if data["value"] else "off"
        return Reply(f"{label} turned {state}.")

    if kind == "recent":
        start, end = month_range(today)
        rows = store.rows_with_id(user_id, start, end)
        if not rows:
            return Reply("No expenses this month.")
        lines = [f"#{eid}: {fmt(p)} · {cat} · {merch} · {d}"
                 for eid, d, merch, cat, p in rows[:20]]
        return Reply("\n".join(lines))

    if kind == "edit_expense":
        eid, field_name, raw_val = data["id"], data["field"], data["value"]
        row = store.expense_by_id(user_id, eid)
        if not row:
            return Reply(f"Expense #{eid} not found.")
        if field_name == "amount":
            try:
                value = store.update_expense(user_id, eid, "paise", __import__("expensebot.money", fromlist=["to_paise"]).to_paise(raw_val)) and raw_val
            except ValueError:
                return Reply(f"Invalid amount: {raw_val}")
            from .money import to_paise as _tp
            try:
                p = _tp(raw_val)
            except ValueError:
                return Reply(f"Invalid amount: {raw_val}")
            store.update_expense(user_id, eid, "paise", p)
            return Reply(f"Updated amount to {fmt(p)}.")
        elif field_name == "merchant":
            store.update_expense(user_id, eid, "merchant", raw_val[:60])
            return Reply(f"Updated merchant to {raw_val}.")
        elif field_name == "date":
            try:
                d = date.fromisoformat(raw_val)
                if d > today:
                    return Reply("Date cannot be in the future.")
                store.update_expense(user_id, eid, "day", d.isoformat())
                return Reply(f"Updated date to {d:%d %b %Y}.")
            except ValueError:
                return Reply(f"Invalid date: {raw_val}. Use YYYY-MM-DD.")
        elif field_name == "category":
            cat = next((c for c in CATEGORIES if c.lower() == raw_val.lower()), None)
            if not cat:
                return Reply(f"Unknown category. Options: {', '.join(CATEGORIES)}")
            store.recategorise(user_id, eid, cat)
            return Reply(f"Moved to {cat}.")
        return Reply("Unknown field.")

    if kind == "delete_expense":
        eid = data["id"]
        row = store.expense_by_id(user_id, eid)
        if not row:
            return Reply(f"Expense #{eid} not found.")
        _, paise, merchant, category, day = row
        # Return with confirm buttons — bot.py handles these
        return Reply(
            f"Delete #{eid}: {fmt(paise)} · {category} · {merchant} · {day}?",
            expense_ids=[(-eid, f"del#{eid}")],  # negative id signals delete confirm
        )

    if kind == "report":
        rtype = data["type"]
        start, end = month_range(today)
        custom_start, custom_end = data.get("start"), data.get("end")
        if custom_start and custom_end:
            start, end = custom_start, custom_end
        rows_this = store.rows(user_id, start, end)
        label_this = f"{start:%d %b} – {end:%d %b %Y}"

        if rtype == "pie":
            if not rows_this:
                return Reply(f"No expenses for {label_this}.")
            img = pie_chart(rows_this, label_this)
            return Reply("", image=img,
                         image_caption=f"Total: {fmt(sum(r[3] for r in rows_this))}")

        if rtype == "compare":
            prev_start, prev_end = prev_month_range(today)
            rows_prev = store.rows(user_id, prev_start, prev_end)
            label_prev = f"{prev_start:%d %b} – {prev_end:%d %b %Y}"
            if not rows_this and not rows_prev:
                return Reply("No data to compare.")
            img = comparison_chart(rows_this, rows_prev, label_this, label_prev)
            caption = comparison_text(rows_this, rows_prev, label_this, label_prev)
            return Reply("", image=img, image_caption=caption[:1024])

        if rtype == "merchants":
            return Reply(top_merchants_text(rows_this) or f"No expenses for {label_this}.")

        # bar (default)
        if not rows_this:
            return Reply(f"No expenses for {label_this}.")
        img = chart(rows_this, label_this)
        return Reply("", image=img,
                     image_caption=summary(rows_this, label_this)[:1024])

    return Reply(f"I don't know how to handle '{kind}' yet.")


def _apply(store: Store, user_id: int, update_id: int, parsed: Parsed, today: date) -> Reply:
    if parsed.expenses:
        saved = store.add(user_id, update_id, parsed.expenses)
        lines = [f"✅ {fmt(e.paise)} · {e.category} · {e.merchant} · {e.day:%d %b}" for _, e in saved]
        alerts = check_budget_alerts(store, user_id, today)
        full_text = "\n".join(lines + [budget_line(store, user_id, today)] + alerts)
        return Reply(full_text, [(i, f"{fmt(e.paise)} {e.merchant}") for i, e in saved])

    store.mark_seen(update_id)
    store.unqueue(update_id)

    if parsed.intent:
        return _apply_intent(store, user_id, parsed.intent, today)

    if q := parsed.query:
        title = f"{q.category or 'All spending'}: {q.start:%d %b %Y} to {q.end:%d %b %Y}"
        return Reply(summary(store.rows(user_id, q.start, q.end, q.category), title))

    return Reply(f"{parsed.clarify}\nPlease send the full expense again in one message.")


def _is_transient(exc: Exception) -> bool:
    """True for server/network errors that may resolve on retry."""
    name = type(exc).__name__
    msg = str(exc).lower()
    return (name in ("ServerError", "ServiceUnavailable", "DeadlineExceeded",
                     "TimeoutError", "ConnectionError", "ConnectTimeout")
            or "500" in msg or "503" in msg or "timeout" in msg)


async def _ask(llm: Llm, text: str, day: date) -> Parsed | None:
    for attempt in range(2):
        try:
            return await asyncio.to_thread(parse_llm, text, day, llm)
        except Exception as e:
            if attempt == 0 and _is_transient(e):
                log.warning("LLM transient error (%s: %s), retrying once", type(e).__name__, e)
                await asyncio.sleep(3)
                continue
            if isinstance(e, (ValueError, KeyError)):
                log.warning("LLM returned unparseable JSON (%s): %s", type(e).__name__, e)
            else:
                log.warning("LLM call failed (%s): %s", type(e).__name__, e)
            return None
    return None


async def handle(store: Store, llm: Llm, user_id: int, update_id: int, text: str,
                 sent: date, today: date, limit: int) -> Reply | None:
    if not store.is_member(user_id) or store.seen(update_id):
        return None
    if len(text) > MAX_TEXT:
        return Reply(f"Please keep messages under {MAX_TEXT} characters.")

    # Skip the LLM when the fallback parser succeeds and we already know the merchant
    # (either user-learned override or global known-merchants dict).
    # Intents (budget, recurring, etc.) always go through the LLM.
    local = parse_fallback(text, sent)
    if local and local.expenses:
        merchant = local.expenses[0].merchant
        user_cat = store.learned(user_id, merchant)
        if user_cat:
            local.expenses[0].category = user_cat  # user override wins
            parsed = local
        elif get_known_category(merchant):
            # category already set by parse_fallback; skip LLM
            parsed = local
        else:
            parsed = None
    else:
        parsed = None

    if parsed is None:
        store.mark_seen(update_id)
        store.queue(user_id, update_id, text, sent)
        if store.take_call(user_id, today, limit):
            parsed = await _ask(llm, text, sent)
        parsed = parsed or local
        if not store.is_member(user_id):
            return None
        if parsed is None:
            return Reply("I couldn't read that right now (service issue or daily limit). "
                         "It is saved. Try /retry later.")

    return _apply(store, user_id, update_id, parsed, today)


async def retry(store: Store, llm: Llm, today: date, limit: int, in_flight: set[int],
                user_id: int | None = None) -> list[tuple[int, Reply]]:
    replies = []
    for update_id, owner, text, day in store.pending(user_id):
        if update_id in in_flight or not store.take_call(owner, today, limit):
            continue
        in_flight.add(update_id)
        try:
            parsed = await _ask(llm, text, day)
            if parsed and any(p[0] == update_id for p in store.pending(owner)):
                reply = _apply(store, owner, update_id, parsed, today)
                replies.append((owner, Reply(f"Retried: {text}\n{reply.text}", reply.expense_ids)))
        finally:
            in_flight.discard(update_id)
    return replies

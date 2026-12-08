import asyncio
import json
import threading
from datetime import date

import pytest

from expensebot import reports, service
from expensebot.bot import build
from expensebot.money import fmt, to_paise
from expensebot.parsing import parse_fallback
from expensebot.storage import Store

TODAY = date(2026, 12, 8)
A, B = 1, 2


def fake(payload):
    return lambda prompt: json.dumps(payload)


def down(prompt):
    raise RuntimeError("quota")


def expense(amount=250, merchant="Chai Point", day="2026-12-08"):
    return {"expenses": [{"amount": amount, "merchant": merchant, "category": "Food", "date": day}]}


def send(store, llm, user, update_id, text="x", limit=25):
    return asyncio.run(service.handle(store, llm, user, update_id, text, TODAY, TODAY, limit))


def retry(store, llm):
    return asyncio.run(service.retry(store, llm, TODAY, 25, set()))


@pytest.fixture
def store():
    s = Store(":memory:")
    s.join(A)
    s.join(B)
    return s


def test_money():
    assert to_paise("1,200.50") == 120050
    assert fmt(123456700) == "₹12,34,567"
    for bad in (0, -5, "x", "NaN", "inf", None):
        with pytest.raises(ValueError):
            to_paise(bad)


def test_users_are_isolated(store):
    mine = send(store, fake(expense()), A, 1).expense_ids[0][0]
    assert store.rows(B, TODAY, TODAY) == []
    assert not store.delete(B, mine) and not store.recategorise(B, mine, "Fun")
    store.set_budget(A, 100000)
    assert store.budget(B) == 2000000
    store.delete_user(A)
    assert store.rows(A, TODAY, TODAY) == [] and store.is_member(B)


def test_non_member_and_duplicate(store):
    assert send(store, fake(expense()), 99, 1) is None
    assert send(store, fake(expense()), A, 2)
    assert send(store, fake(expense()), A, 2) is None
    assert len(store.rows(A, TODAY, TODAY)) == 1


def test_learned_merchant_skips_model_per_user(store):
    first = send(store, fake(expense()), A, 1).expense_ids[0][0]
    store.recategorise(A, first, "Fun")
    send(store, down, A, 2, "paid 90 at Chai Point", limit=0)
    assert store.rows(A, TODAY, TODAY)[-1][2] == "Fun"
    assert store.learned(B, "Chai Point") is None


def test_daily_limit_and_retry(store):
    assert "saved" in send(store, down, A, 1, "1200 power and 300 food").text
    assert "saved" in send(store, fake(expense()), A, 2, "two things", limit=1).text
    assert len(store.pending(A)) == 2 and store.pending(B) == []
    assert retry(store, down) == [] and len(store.pending(A)) == 2
    assert {owner for owner, _ in retry(store, fake(expense()))} == {A}
    assert not store.pending() and len(store.rows(A, TODAY, TODAY)) == 2


def test_delete_during_model_call(store):
    release = threading.Event()

    def slow(prompt):
        release.wait(5)
        return json.dumps(expense())

    async def run():
        task = asyncio.create_task(service.handle(store, slow, A, 1, "x", TODAY, TODAY, 25))
        await asyncio.sleep(0)
        store.delete_user(A)
        release.set()
        return await task

    assert asyncio.run(run()) is None and store.rows(A, TODAY, TODAY) == []


def test_known_merchant_category():
    from expensebot.parsing import get_known_category
    assert get_known_category("Zomato") == "Food"
    assert get_known_category("UBER") == "Travel"
    assert get_known_category("Netflix") == "Bills"
    assert get_known_category("PVR Cinemas") == "Fun"
    assert get_known_category("random cafe") is None


def test_known_merchant_skips_llm_and_categorises(store):
    # "paid 150 at zomato" should categorise as Food without calling the LLM
    reply = send(store, down, A, 1, "paid 150 at zomato")
    assert reply is not None
    assert store.rows(A, TODAY, TODAY)[0][2] == "Food"


def test_known_merchant_in_fallback():
    from expensebot.parsing import parse_fallback
    p = parse_fallback("paid 250 at Swiggy", TODAY)
    assert p is not None
    assert p.expenses[0].category == "Food"


def test_known_merchant_user_override_wins(store):
    # User recategorises Zomato to Fun; that must beat the known dict
    eid = send(store, fake(expense(merchant="Zomato")), A, 1).expense_ids[0][0]
    store.recategorise(A, eid, "Fun")
    send(store, down, A, 2, "paid 90 at Zomato", limit=0)
    assert store.rows(A, TODAY, TODAY)[-1][2] == "Fun"


def test_llm_markdown_fence_stripped():
    from expensebot.parsing import _strip_fences
    wrapped = "```json\n{\"expenses\":[]}\n```"
    assert _strip_fences(wrapped) == '{"expenses":[]}'
    plain = '{"expenses":[]}'
    assert _strip_fences(plain) == plain


def test_fallback_refuses_when_unsure():
    for text in ("how much did I spend", "received 500 from Sam", "will pay 200 rent", "paid at cafe"):
        assert parse_fallback(text, TODAY) is None, text


def test_clarify_and_query(store):
    assert "How much?" in send(store, fake({"clarify": "How much?"}), A, 1).text
    assert not store.pending()
    send(store, fake(expense()), A, 2)
    q = {"query": {"start": "2026-12-01", "end": "2026-12-08", "category": "food"}}
    assert "Total: ₹250" in send(store, fake(q), A, 3).text
    assert "No expenses" in send(store, fake(q), B, 4).text


def test_month_boundaries_and_exports(store):
    assert reports.month_range(date(2028, 2, 10)) == (date(2028, 2, 1), date(2028, 2, 29))
    send(store, fake(expense(merchant="=1+1", day="2026-11-30")), A, 1)
    assert "Left: ₹20,000" in reports.budget_line(store, A, TODAY)
    rows = store.rows(A, date(2026, 11, 1), TODAY)
    assert b"'=1+1" in reports.to_csv(rows)
    assert reports.chart(rows, "t").startswith(b"\x89PNG")


def test_app_builds(store):
    assert build("1:test", store, down, down, "invite-code").handlers


# --- Natural language intents ---

def fake_intent(shape):
    """LLM that returns a non-expense intent shape."""
    import json as _json
    return lambda prompt: _json.dumps(shape)


def send_intent(store, shape, user=A, uid=99):
    return asyncio.run(service.handle(store, fake_intent(shape), user, uid, "x", TODAY, TODAY, 25))


def test_nl_set_budget(store):
    reply = send_intent(store, {"set_budget": 50000})
    assert "₹50,000" in reply.text
    assert store.budget(A) == 5_000_000  # 50000 rupees in paise


def test_nl_set_cat_budget(store):
    reply = send_intent(store, {"set_cat_budget": {"category": "Food", "amount": 3000}})
    assert "Food" in reply.text
    assert store.cat_budget(A, "Food") == 300000


def test_nl_remove_cat_budget(store):
    store.set_cat_budget(A, "Food", 10000)
    reply = send_intent(store, {"remove_cat_budget": {"category": "Food"}}, uid=100)
    assert "Removed" in reply.text
    assert store.cat_budget(A, "Food") is None


def test_nl_list_cat_budgets(store):
    store.set_cat_budget(A, "Travel", 20000)
    reply = send_intent(store, {"list_cat_budgets": True}, uid=101)
    assert "Travel" in reply.text


def test_nl_add_recurring(store):
    reply = send_intent(store, {
        "add_recurring": {"amount": 15000, "merchant": "Landlord",
                          "category": "Bills", "day": 1, "label": "Rent"}
    }, uid=102)
    assert "Rent" in reply.text
    recs = store.list_recurring(A)
    assert len(recs) == 1


def test_nl_list_recurring(store):
    store.add_recurring(A, 150000, "X", "Bills", 1, "Rent")
    reply = send_intent(store, {"list_recurring": True}, uid=103)
    assert "Rent" in reply.text


def test_nl_remove_recurring(store):
    rid = store.add_recurring(A, 150000, "X", "Bills", 1, "Rent")
    reply = send_intent(store, {"remove_recurring": rid}, uid=104)
    assert "Removed" in reply.text
    assert store.list_recurring(A) == []


def test_nl_set_pref(store):
    reply = send_intent(store, {"set_pref": {"key": "daily_summary", "on": True}}, uid=105)
    assert "on" in reply.text.lower()
    assert store.get_prefs(A)["daily_summary"] is True


def test_nl_recent(store):
    send(store, fake(expense()), A, 1)
    reply = send_intent(store, {"recent": True}, uid=106)
    assert "Chai Point" in reply.text


def test_nl_edit_amount(store):
    eid = send(store, fake(expense(amount=250)), A, 1).expense_ids[0][0]
    reply = send_intent(store, {"edit_expense": {"id": eid, "field": "amount", "value": "500"}},
                        uid=107)
    assert "500" in reply.text
    assert store.expense_by_id(A, eid)[1] == 50000


def test_nl_edit_merchant(store):
    eid = send(store, fake(expense()), A, 1).expense_ids[0][0]
    reply = send_intent(store, {"edit_expense": {"id": eid, "field": "merchant", "value": "Starbucks"}},
                        uid=108)
    assert "Starbucks" in reply.text


def test_nl_delete_expense(store):
    eid = send(store, fake(expense()), A, 1).expense_ids[0][0]
    reply = send_intent(store, {"delete_expense": eid}, uid=109)
    # Should get a confirmation prompt (negative id in expense_ids)
    assert reply.expense_ids and reply.expense_ids[0][0] == -eid


def test_nl_report_text(store):
    send(store, fake(expense()), A, 1)
    reply = send_intent(store, {"report": {"type": "merchants", "start": None, "end": None}},
                        uid=110)
    assert "Chai Point" in reply.text


def test_nl_report_pie(store):
    send(store, fake(expense()), A, 1)
    reply = send_intent(store, {"report": {"type": "pie", "start": None, "end": None}},
                        uid=111)
    assert reply.image and reply.image.startswith(b"\x89PNG")


def test_nl_report_compare(store):
    send(store, fake(expense()), A, 1)
    reply = send_intent(store, {"report": {"type": "compare", "start": None, "end": None}},
                        uid=112)
    assert reply.image and reply.image.startswith(b"\x89PNG")


# --- Feature 1: Budget alerts ---

def test_budget_alerts_overall(store):
    store.set_budget(A, 1000 * 100)  # ₹1000
    # spend 50%
    send(store, fake(expense(amount=500)), A, 1)
    alerts = service.check_budget_alerts(store, A, TODAY)
    # Already fired inside send, so check_budget_alerts returns empty now
    assert alerts == []
    # Verify alert was recorded
    month = TODAY.strftime("%Y-%m")
    assert store.alert_sent(A, month, 50)
    assert not store.alert_sent(A, month, 80)
    # B not affected
    assert not store.alert_sent(B, month, 50)


def test_budget_alerts_in_reply(store):
    store.set_budget(A, 500 * 100)  # ₹500
    reply = send(store, fake(expense(amount=500)), A, 1)
    assert "100%" in reply.text or "budget" in reply.text.lower()


def test_budget_alerts_once_per_month(store):
    store.set_budget(A, 500 * 100)
    send(store, fake(expense(amount=500)), A, 1)
    month = TODAY.strftime("%Y-%m")
    assert store.alert_sent(A, month, 100)
    # Fire again: no new alert
    store.mark_seen(2)
    alerts = service.check_budget_alerts(store, A, TODAY)
    assert alerts == []


# --- Feature 2: Edit & delete storage ---

def test_expense_edit(store):
    eid = send(store, fake(expense()), A, 1).expense_ids[0][0]
    assert store.update_expense(A, eid, "paise", 50000)
    row = store.expense_by_id(A, eid)
    assert row[1] == 50000
    # B cannot edit A's expense
    assert not store.update_expense(B, eid, "paise", 1)


def test_expense_by_id_isolation(store):
    eid = send(store, fake(expense()), A, 1).expense_ids[0][0]
    assert store.expense_by_id(A, eid) is not None
    assert store.expense_by_id(B, eid) is None


# --- Feature 3: Per-category budgets ---

def test_cat_budget(store):
    store.set_cat_budget(A, "Food", 20000)
    assert store.cat_budget(A, "Food") == 20000
    assert store.cat_budget(B, "Food") is None
    store.remove_cat_budget(A, "Food")
    assert store.cat_budget(A, "Food") is None


def test_cat_budget_alerts(store):
    store.set_cat_budget(A, "Food", 25000)  # ₹250
    send(store, fake(expense(amount=250)), A, 1)
    month = TODAY.strftime("%Y-%m")
    assert store.cat_alert_sent(A, month, "Food", 100)
    assert not store.cat_alert_sent(B, month, "Food", 100)


# --- Feature 4: Recurring expenses ---

def test_recurring_crud(store):
    rid = store.add_recurring(A, 150000, "Landlord", "Bills", 1, "Rent")
    recs = store.list_recurring(A)
    assert len(recs) == 1
    assert recs[0][0] == rid
    assert store.list_recurring(B) == []
    assert store.remove_recurring(A, rid)
    assert store.list_recurring(A) == []


def test_recurring_isolation(store):
    rid = store.add_recurring(A, 150000, "Landlord", "Bills", 1, "Rent")
    assert not store.remove_recurring(B, rid)
    assert store.get_recurring(B, rid) is None
    assert store.get_recurring(A, rid) is not None


# --- Feature 5: User preferences ---

def test_prefs(store):
    prefs = store.get_prefs(A)
    assert prefs == {"daily_summary": False, "monthend_summary": False}
    store.set_pref(A, "daily_summary", True)
    assert store.get_prefs(A)["daily_summary"] is True
    assert store.get_prefs(B)["daily_summary"] is False
    users = store.users_with_pref("daily_summary")
    assert A in users and B not in users


# --- Feature 6: Better reports ---

def test_prev_month_range():
    prev_start, prev_end = reports.prev_month_range(date(2026, 12, 8))
    assert prev_start == date(2026, 11, 1)
    assert prev_end == date(2026, 11, 30)
    prev_start2, _ = reports.prev_month_range(date(2026, 3, 1))
    assert prev_start2.month == 2


def test_pie_chart(store):
    send(store, fake(expense()), A, 1)
    rows = store.rows(A, date(2026, 12, 1), TODAY)
    png = reports.pie_chart(rows, "Test")
    assert png.startswith(b"\x89PNG")


def test_comparison_text(store):
    rows1 = [("2026-12-01", "A", "Food", 25000)]
    rows2 = [("2026-11-01", "A", "Food", 20000)]
    text = reports.comparison_text(rows1, rows2, "Dec", "Nov")
    assert "Dec" in text and "Nov" in text
    assert "+₹50" in text or "+₹" in text


def test_top_merchants(store):
    send(store, fake(expense(merchant="A")), A, 1)
    send(store, fake(expense(merchant="B", amount=500)), A, 2)
    rows = store.rows(A, date(2026, 12, 1), TODAY)
    text = reports.top_merchants_text(rows)
    assert "B" in text


# --- Feature 9: Backup ---

def test_backup(tmp_path):
    from expensebot.backup import run_backup, BACKUP_DIR
    import shutil
    db = tmp_path / "test.db"
    db.write_bytes(b"SQLite")
    orig_backup = __import__("expensebot.backup", fromlist=["BACKUP_DIR"]).BACKUP_DIR
    import expensebot.backup as bk
    bk.BACKUP_DIR = tmp_path / "backups"
    dest = run_backup(str(db), date(2026, 12, 8))
    assert dest.exists()
    bk.BACKUP_DIR = orig_backup  # restore


# --- Deleteme clears new tables ---

def test_deleteme_clears_all(store):
    store.set_cat_budget(A, "Food", 10000)
    store.add_recurring(A, 150000, "X", "Bills", 1, "X")
    store.set_pref(A, "daily_summary", True)
    month = TODAY.strftime("%Y-%m")
    store.mark_alert_sent(A, month, 50)
    store.delete_user(A)
    assert store.all_cat_budgets(A) == []
    assert store.list_recurring(A) == []
    assert not store.alert_sent(A, month, 50)
    assert store.get_prefs(A) == {"daily_summary": False, "monthend_summary": False}

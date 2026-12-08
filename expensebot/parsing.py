"""Turns text into validated expenses or a report filter. The LLM never does math or SQL."""
import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Callable

from .money import to_paise

CATEGORIES = ["Food", "Travel", "Shopping", "Bills", "Fun", "Other"]

# Keyword → category. Checked against the lowercase merchant name.
# The user's own learned mappings (store.learned) always take priority over these.
_KNOWN: dict[str, str] = {
    # Food & grocery delivery
    "zomato": "Food", "swiggy": "Food", "blinkit": "Food", "zepto": "Food",
    "dunzo": "Food", "bigbasket": "Food", "instamart": "Food", "jiomart": "Food",
    "grofers": "Food", "bbdaily": "Food",
    # Restaurants & cafes
    "dominos": "Food", "domino": "Food", "pizza hut": "Food", "pizzahut": "Food",
    "mcdonald": "Food", "mcdonalds": "Food", "kfc": "Food", "subway": "Food",
    "burger king": "Food", "burgerking": "Food", "wendy": "Food",
    "starbucks": "Food", "cafe coffee day": "Food", "ccd": "Food",
    "chai point": "Food", "chaayos": "Food", "third wave": "Food",
    "haldiram": "Food", "bikanervala": "Food", "amul": "Food", "mother dairy": "Food",
    "natural ice cream": "Food", "baskin robbins": "Food",
    # Travel
    "uber": "Travel", "ola": "Travel", "rapido": "Travel", "namma yatri": "Travel",
    "irctc": "Travel", "makemytrip": "Travel", "goibibo": "Travel",
    "yatra": "Travel", "redbus": "Travel", "abhibus": "Travel",
    "metro": "Travel", "dmrc": "Travel", "bmtc": "Travel", "best bus": "Travel",
    "indigo": "Travel", "air india": "Travel", "spicejet": "Travel",
    "vistara": "Travel", "akasa": "Travel", "go first": "Travel",
    "meru": "Travel", "zoom car": "Travel", "zoomcar": "Travel",
    # Shopping
    "amazon": "Shopping", "flipkart": "Shopping", "myntra": "Shopping",
    "ajio": "Shopping", "nykaa": "Shopping", "meesho": "Shopping",
    "dmart": "Shopping", "d-mart": "Shopping", "reliance smart": "Shopping",
    "big bazaar": "Shopping", "bigbazaar": "Shopping",
    "decathlon": "Shopping", "croma": "Shopping", "vijay sales": "Shopping",
    "ikea": "Shopping", "h&m": "Shopping", "zara": "Shopping",
    "shoppers stop": "Shopping", "lifestyle": "Shopping",
    "firstcry": "Shopping", "bewakoof": "Shopping",
    # Bills & utilities
    "airtel": "Bills", "jio": "Bills", "vi ": "Bills", "vodafone": "Bills",
    "bsnl": "Bills", "act fibernet": "Bills", "hathway": "Bills", "tikona": "Bills",
    "netflix": "Bills", "hotstar": "Bills", "disney": "Bills",
    "amazon prime": "Bills", "prime video": "Bills",
    "spotify": "Bills", "youtube premium": "Bills", "apple music": "Bills",
    "bescom": "Bills", "tata power": "Bills", "adani electricity": "Bills",
    "mahadiscom": "Bills", "tneb": "Bills", "cesc": "Bills",
    "lic": "Bills", "hdfc life": "Bills", "icici prudential": "Bills",
    "gpay electricity": "Bills", "phonepe recharge": "Bills",
    # Fun & entertainment
    "pvr": "Fun", "inox": "Fun", "cinepolis": "Fun",
    "bookmyshow": "Fun", "district": "Fun", "paytm insider": "Fun",
    "steam": "Fun", "playstation": "Fun", "xbox": "Fun", "nintendo": "Fun",
    "cult.fit": "Fun", "cure.fit": "Fun", "gold's gym": "Fun", "anytime fitness": "Fun",
    "lenskart": "Fun",
}


def get_known_category(merchant: str) -> str | None:
    """Return a category for a well-known merchant, or None."""
    lower = merchant.lower().strip()
    # exact match first
    if lower in _KNOWN:
        return _KNOWN[lower]
    # substring match (e.g. "Zomato - order" still matches "zomato")
    for key, cat in _KNOWN.items():
        if key in lower:
            return cat
    return None


@dataclass
class Expense:
    paise: int
    merchant: str
    category: str
    day: date


@dataclass
class Query:
    start: date
    end: date
    category: str | None = None


@dataclass
class Intent:
    """A non-expense, non-query action extracted from natural language."""
    kind: str          # see INTENT_KINDS
    data: dict         # validated payload


INTENT_KINDS = {
    "set_budget", "set_cat_budget", "remove_cat_budget", "list_cat_budgets",
    "add_recurring", "list_recurring", "remove_recurring",
    "set_pref", "recent",
    "edit_expense", "delete_expense",
    "report",
}


@dataclass
class Parsed:
    expenses: list[Expense] = field(default_factory=list)
    query: Query | None = None
    intent: Intent | None = None
    clarify: str | None = None


PROMPT = """You parse messages for an expense tracker. Today is {today} ({weekday}).
Reply with JSON only. Pick the ONE shape that matches:

expenses paid now → {{"expenses":[{{"amount":250,"merchant":"Chai Point","category":"Food","date":"YYYY-MM-DD"}}]}}
query past spending → {{"query":{{"start":"YYYY-MM-DD","end":"YYYY-MM-DD","category":null}}}}
set monthly budget → {{"set_budget":25000}}
set category budget → {{"set_cat_budget":{{"category":"Food","amount":5000}}}}
remove category budget → {{"remove_cat_budget":{{"category":"Food"}}}}
list category budgets → {{"list_cat_budgets":true}}
add recurring → {{"add_recurring":{{"amount":15000,"merchant":"Landlord","category":"Bills","day":1,"label":"Rent"}}}}
list recurring → {{"list_recurring":true}}
remove recurring by id → {{"remove_recurring":42}}
toggle pref (daily_summary or monthend_summary) → {{"set_pref":{{"key":"daily_summary","on":true}}}}
show recent expenses → {{"recent":true}}
edit expense field (amount|merchant|date|category) → {{"edit_expense":{{"id":42,"field":"amount","value":"350"}}}}
delete expense by id → {{"delete_expense":42}}
show report (bar|pie|compare|merchants, optional start/end) → {{"report":{{"type":"pie","start":null,"end":null}}}}
unclear → {{"clarify":"short question"}}

Categories: {categories}. "expenses" = already paid, never invented amounts.
Message: {text}"""

VOICE_PROMPT = """Extract expenses from this voice transcript. Today is {today} ({weekday}).
Reply JSON: {{"expenses":[{{"amount":250,"merchant":"Name","category":"Food","date":"YYYY-MM-DD"}}]}} or {{"clarify":"question"}}.
Categories: {categories}. Only clearly stated amounts.
Transcript: {text}"""

IMAGE_PROMPT = """Extract payment details from this UPI screenshot or receipt. Today is {today}.
Reply JSON: {{"expenses":[{{"amount":250,"merchant":"Name","category":"Food","date":"YYYY-MM-DD"}}]}} or {{"clarify":"question"}}.
Categories: {categories}. Never guess amounts. Date must not be future."""

Llm = Callable[[str], str]
LlmWithImage = Callable[[str, bytes, str], str]


def _category(value: object) -> str:
    return next((c for c in CATEGORIES if c.lower() == str(value).lower()), "Other")


def _strip_fences(raw: str) -> str:
    """Remove markdown code fences Gemini sometimes wraps around JSON."""
    raw = raw.strip()
    if raw.startswith("```"):
        lines = raw.splitlines()
        # drop the opening fence line and trailing ``` if present
        start = 1
        end = len(lines) - 1 if lines[-1].strip() == "```" else len(lines)
        raw = "\n".join(lines[start:end]).strip()
    return raw


def _parse_json(raw: str, today: date) -> Parsed:
    data = json.loads(_strip_fences(raw))

    if "clarify" in data:
        return Parsed(clarify=str(data["clarify"]))

    if "query" in data:
        q = data["query"]
        category = _category(q["category"]) if q.get("category") else None
        return Parsed(query=Query(date.fromisoformat(q["start"]),
                                  date.fromisoformat(q["end"]), category))

    if "expenses" in data:
        expenses = []
        for e in data["expenses"]:
            day = date.fromisoformat(e.get("date") or today.isoformat())
            if day > today:
                raise ValueError("future date")
            merchant = str(e.get("merchant") or "Unknown")[:60]
            # prefer known-dict category over LLM's guess when LLM says "Other"
            llm_cat = _category(e.get("category"))
            category = llm_cat if llm_cat != "Other" else (get_known_category(merchant) or llm_cat)
            expenses.append(Expense(to_paise(e["amount"]), merchant, category, day))
        if not expenses:
            raise ValueError("nothing parsed")
        return Parsed(expenses=expenses)

    # --- Intent shapes ---

    if "set_budget" in data:
        return Parsed(intent=Intent("set_budget", {"paise": to_paise(data["set_budget"])}))

    if "set_cat_budget" in data:
        d = data["set_cat_budget"]
        cat = _category(d["category"])
        return Parsed(intent=Intent("set_cat_budget",
                                    {"category": cat, "paise": to_paise(d["amount"])}))

    if "remove_cat_budget" in data:
        return Parsed(intent=Intent("remove_cat_budget",
                                    {"category": _category(data["remove_cat_budget"]["category"])}))

    if "list_cat_budgets" in data:
        return Parsed(intent=Intent("list_cat_budgets", {}))

    if "add_recurring" in data:
        d = data["add_recurring"]
        dom = int(d["day"])
        if not 1 <= dom <= 31:
            raise ValueError("day out of range")
        return Parsed(intent=Intent("add_recurring", {
            "paise": to_paise(d["amount"]),
            "merchant": str(d.get("merchant") or "Unknown")[:60],
            "category": _category(d.get("category")),
            "day_of_month": dom,
            "label": str(d.get("label") or d.get("merchant") or "Recurring")[:80],
        }))

    if "list_recurring" in data:
        return Parsed(intent=Intent("list_recurring", {}))

    if "remove_recurring" in data:
        return Parsed(intent=Intent("remove_recurring", {"id": int(data["remove_recurring"])}))

    if "set_pref" in data:
        d = data["set_pref"]
        key = str(d["key"])
        if key not in ("daily_summary", "monthend_summary"):
            raise ValueError(f"unknown pref key: {key}")
        return Parsed(intent=Intent("set_pref", {"key": key, "value": bool(d["on"])}))

    if "recent" in data:
        return Parsed(intent=Intent("recent", {}))

    if "edit_expense" in data:
        d = data["edit_expense"]
        field_name = str(d["field"])
        if field_name not in ("amount", "merchant", "date", "category"):
            raise ValueError(f"unknown field: {field_name}")
        return Parsed(intent=Intent("edit_expense", {
            "id": int(d["id"]), "field": field_name, "value": str(d["value"]),
        }))

    if "delete_expense" in data:
        return Parsed(intent=Intent("delete_expense", {"id": int(data["delete_expense"])}))

    if "report" in data:
        d = data["report"]
        rtype = str(d.get("type") or "bar").lower()
        if rtype not in ("bar", "pie", "compare", "merchants"):
            rtype = "bar"
        start = date.fromisoformat(d["start"]) if d.get("start") else None
        end = date.fromisoformat(d["end"]) if d.get("end") else None
        return Parsed(intent=Intent("report", {"type": rtype, "start": start, "end": end}))

    raise ValueError(f"unrecognised shape: {list(data.keys())}")


def parse_llm(text: str, today: date, llm: Llm) -> Parsed:
    raw = llm(PROMPT.format(today=today, weekday=today.strftime("%A"),
                            categories=", ".join(CATEGORIES), text=json.dumps(text)))
    return _parse_json(raw, today)


def parse_voice(text: str, today: date, llm: Llm) -> Parsed:
    raw = llm(VOICE_PROMPT.format(today=today, weekday=today.strftime("%A"),
                                   categories=", ".join(CATEGORIES), text=json.dumps(text)))
    return _parse_json(raw, today)


def parse_image(image_bytes: bytes, mime_type: str, today: date, llm_image: LlmWithImage) -> Parsed:
    raw = llm_image(IMAGE_PROMPT.format(today=today, categories=", ".join(CATEGORIES)),
                    image_bytes, mime_type)
    return _parse_json(raw, today)


SIMPLE = re.compile(
    r"^(?:(?:i\s+)?(?:paid|spent)\s+)?(?:₹|rs\.?\s*)?(?P<amt>\d[\d,]*(?:\.\d{1,2})?)"
    r"\s+(?:(?:at|on|for|to)\s+)?(?P<what>[a-z][a-z &'.-]*?)(?:\s+(?P<when>today|yesterday))?$|"
    r"^(?P<what2>[a-z][a-z &'.-]*?)\s+(?:₹|rs\.?\s*)?(?P<amt2>\d[\d,]*(?:\.\d{1,2})?)"
    r"(?:\s+(?P<when2>today|yesterday))?$", re.I)


def parse_fallback(text: str, today: date) -> Parsed | None:
    """Offline parser for one simple expense. Returns None when unsure."""
    m = SIMPLE.match(text.strip())
    if not m:
        return None
    amount = m["amt"] or m["amt2"]
    what = (m["what"] or m["what2"]).strip()
    when = (m["when"] or m["when2"] or "").lower()
    if re.search(r"\b(and|budget|how|will|owe|received|got|refund|yesterday|last)\b", what, re.I):
        return None
    day = today - timedelta(days=1) if when == "yesterday" else today
    try:
        merchant = what[:60]
        category = get_known_category(merchant) or "Other"
        return Parsed(expenses=[Expense(to_paise(amount), merchant, category, day)])
    except ValueError:
        return None


def gemini(api_key: str, model: str) -> tuple[Llm, LlmWithImage]:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=30_000))
    config = types.GenerateContentConfig(response_mime_type="application/json", temperature=0)

    def call(prompt: str) -> str:
        return client.models.generate_content(model=model, contents=prompt, config=config).text

    def call_image(prompt: str, image_bytes: bytes, mime_type: str) -> str:
        part = types.Part.from_bytes(data=image_bytes, mime_type=mime_type)
        return client.models.generate_content(
            model=model, contents=[prompt, part], config=config).text

    return call, call_image

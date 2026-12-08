import calendar
import csv
import io
from collections import defaultdict
from datetime import date

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from .money import fmt
from .storage import Store


def month_range(day: date) -> tuple[date, date]:
    return day.replace(day=1), day.replace(day=calendar.monthrange(day.year, day.month)[1])


def prev_month_range(day: date) -> tuple[date, date]:
    first = day.replace(day=1)
    prev_last = first - __import__("datetime").timedelta(days=1)
    return month_range(prev_last)


def by_category(rows: list[tuple]) -> list[tuple[str, int]]:
    totals: dict[str, int] = defaultdict(int)
    for _, _, category, paise in rows:
        totals[category] += paise
    return sorted(totals.items(), key=lambda kv: -kv[1])


def by_merchant(rows: list[tuple]) -> list[tuple[str, int]]:
    totals: dict[str, int] = defaultdict(int)
    for _, merchant, _, paise in rows:
        totals[merchant] += paise
    return sorted(totals.items(), key=lambda kv: -kv[1])


def budget_line(store: Store, user_id: int, today: date) -> str:
    start, end = month_range(today)
    spent = sum(r[3] for r in store.rows(user_id, start, end))
    left = store.budget(user_id) - spent
    text = f"Spent this month: {fmt(spent)} of {fmt(store.budget(user_id))}\n"
    if left < 0:
        return text + f"⚠️ Over budget by {fmt(-left)}"
    per_day = left // ((end - today).days + 1) // 100 * 100
    return text + f"Left: {fmt(left)} (about {fmt(per_day)}/day)"


def summary(rows: list[tuple], title: str) -> str:
    if not rows:
        return f"{title}\nNo expenses."
    lines = [f"{c}: {fmt(p)}" for c, p in by_category(rows)]
    return "\n".join([title, *lines, f"Total: {fmt(sum(r[3] for r in rows))}"])


def chart(rows: list[tuple], title: str) -> bytes:
    names, values = zip(*by_category(rows))
    fig, ax = plt.subplots(figsize=(7, 4))
    bars = ax.bar(names, [v / 100 for v in values])
    ax.bar_label(bars, fmt="%.0f")
    ax.set_title(title)
    ax.set_ylabel("Rupees")
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


def pie_chart(rows: list[tuple], title: str) -> bytes:
    cats = by_category(rows)
    if not cats:
        return b""
    names, values = zip(*cats)
    fig, ax = plt.subplots(figsize=(7, 5))
    wedges, texts, autotexts = ax.pie(
        values, labels=names, autopct="%1.0f%%", startangle=140)
    ax.set_title(title)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


def comparison_chart(rows_this: list[tuple], rows_prev: list[tuple],
                     title_this: str, title_prev: str) -> bytes:
    cats_this = dict(by_category(rows_this))
    cats_prev = dict(by_category(rows_prev))
    all_cats = sorted(set(cats_this) | set(cats_prev))
    x = range(len(all_cats))
    this_vals = [cats_this.get(c, 0) / 100 for c in all_cats]
    prev_vals = [cats_prev.get(c, 0) / 100 for c in all_cats]
    fig, ax = plt.subplots(figsize=(9, 5))
    width = 0.35
    b1 = ax.bar([i - width / 2 for i in x], prev_vals, width, label=title_prev, alpha=0.7)
    b2 = ax.bar([i + width / 2 for i in x], this_vals, width, label=title_this, alpha=0.9)
    ax.bar_label(b1, fmt="%.0f", fontsize=7)
    ax.bar_label(b2, fmt="%.0f", fontsize=7)
    ax.set_xticks(list(x))
    ax.set_xticklabels(all_cats)
    ax.set_ylabel("Rupees")
    ax.set_title(f"{title_prev} vs {title_this}")
    ax.legend()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


def top_merchants_text(rows: list[tuple], n: int = 5) -> str:
    bm = by_merchant(rows)[:n]
    if not bm:
        return "No data."
    lines = [f"{i+1}. {m}: {fmt(p)}" for i, (m, p) in enumerate(bm)]
    return "Top merchants:\n" + "\n".join(lines)


def comparison_text(rows_this: list[tuple], rows_prev: list[tuple],
                    title_this: str, title_prev: str) -> str:
    total_this = sum(r[3] for r in rows_this)
    total_prev = sum(r[3] for r in rows_prev)
    diff = total_this - total_prev
    sign = "+" if diff >= 0 else ""
    lines = [f"{title_this} vs {title_prev}",
             f"This: {fmt(total_this)}  |  Prev: {fmt(total_prev)}  |  Change: {sign}{fmt(diff)}"]
    cats_this = dict(by_category(rows_this))
    cats_prev = dict(by_category(rows_prev))
    for cat in sorted(set(cats_this) | set(cats_prev)):
        a, b = cats_this.get(cat, 0), cats_prev.get(cat, 0)
        d = a - b
        s = "+" if d >= 0 else ""
        lines.append(f"  {cat}: {fmt(a)} ({s}{fmt(d)})")
    return "\n".join(lines)


def to_csv(rows: list[tuple]) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["date", "merchant", "category", "amount_inr"])
    for day, merchant, category, paise in rows:
        if merchant.startswith(("=", "+", "-", "@")):
            merchant = "'" + merchant
        writer.writerow([day, merchant, category, f"{paise // 100}.{paise % 100:02d}"])
    return out.getvalue().encode("utf-8-sig")

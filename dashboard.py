"""Streamlit dashboard. Run: streamlit run dashboard.py
Reads USER_ID and DB_PATH from .env. Bound to localhost only."""
import os
import sqlite3
from datetime import date, datetime

import streamlit as st
from dotenv import load_dotenv

load_dotenv()

USER_ID = int(os.environ.get("DASHBOARD_USER_ID", "0"))
DB_PATH = os.environ.get("DB_PATH", "expenses_multi.db")

if USER_ID == 0:
    st.error("Set DASHBOARD_USER_ID in .env to your Telegram user ID.")
    st.stop()

st.set_page_config(page_title="Expense Dashboard", layout="wide")
st.title("Expense Dashboard")


@st.cache_data(ttl=30)
def load_expenses(db_path: str, user_id: int):
    db = sqlite3.connect(db_path)
    rows = db.execute(
        "SELECT id,day,merchant,category,paise FROM expenses "
        "WHERE user_id=? ORDER BY day DESC,id DESC", (user_id,)).fetchall()
    db.close()
    return rows


@st.cache_data(ttl=30)
def load_budget(db_path: str, user_id: int):
    db = sqlite3.connect(db_path)
    row = db.execute("SELECT budget FROM users WHERE user_id=?", (user_id,)).fetchone()
    db.close()
    return row[0] if row else 2_000_000


@st.cache_data(ttl=30)
def load_cat_budgets(db_path: str, user_id: int):
    db = sqlite3.connect(db_path)
    rows = db.execute(
        "SELECT category,paise FROM cat_budgets WHERE user_id=?", (user_id,)).fetchall()
    db.close()
    return dict(rows)


def fmt(paise: int) -> str:
    rupees = paise // 100
    p = paise % 100
    s = str(rupees)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while head:
            groups.insert(0, head[-2:])
            head = head[:-2]
        s = ",".join(groups + [tail])
    return f"₹{s}" + (f".{p:02d}" if p else "")


rows = load_expenses(DB_PATH, USER_ID)
budget = load_budget(DB_PATH, USER_ID)
cat_budgets = load_cat_budgets(DB_PATH, USER_ID)

if not rows:
    st.info("No expenses found.")
    st.stop()

import pandas as pd

df = pd.DataFrame(rows, columns=["id", "date", "merchant", "category", "paise"])
df["date"] = pd.to_datetime(df["date"])
df["rupees"] = df["paise"] / 100

# --- Filters ---
st.sidebar.header("Filter")
months = sorted(df["date"].dt.to_period("M").unique().astype(str), reverse=True)
selected_month = st.sidebar.selectbox("Month", ["All"] + months)
categories = ["All"] + sorted(df["category"].unique())
selected_cat = st.sidebar.selectbox("Category", categories)

filtered = df.copy()
if selected_month != "All":
    filtered = filtered[df["date"].dt.to_period("M").astype(str) == selected_month]
if selected_cat != "All":
    filtered = filtered[filtered["category"] == selected_cat]

# --- Summary row ---
total_spent = int(filtered["paise"].sum())
col1, col2, col3 = st.columns(3)
col1.metric("Total Spent", fmt(total_spent))
col2.metric("Monthly Budget", fmt(budget))
remaining = budget - total_spent
col3.metric("Remaining", fmt(remaining), delta=fmt(remaining), delta_color="normal")

st.divider()

# --- Charts ---
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import io

left_col, right_col = st.columns(2)

with left_col:
    st.subheader("By Category")
    cat_totals = filtered.groupby("category")["rupees"].sum().sort_values(ascending=False)
    fig, ax = plt.subplots(figsize=(5, 3))
    ax.bar(cat_totals.index, cat_totals.values)
    ax.set_ylabel("Rupees")
    ax.tick_params(axis="x", rotation=30)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    st.image(buf.getvalue())

with right_col:
    st.subheader("Pie Chart")
    if not cat_totals.empty:
        fig2, ax2 = plt.subplots(figsize=(5, 3))
        ax2.pie(cat_totals.values, labels=cat_totals.index, autopct="%1.0f%%", startangle=140)
        buf2 = io.BytesIO()
        fig2.savefig(buf2, format="png", bbox_inches="tight")
        plt.close(fig2)
        st.image(buf2.getvalue())

# --- Daily trend ---
st.subheader("Daily Spending")
daily = filtered.groupby("date")["rupees"].sum().reset_index()
fig3, ax3 = plt.subplots(figsize=(10, 3))
ax3.bar(daily["date"], daily["rupees"])
ax3.set_ylabel("Rupees")
buf3 = io.BytesIO()
fig3.savefig(buf3, format="png", bbox_inches="tight")
plt.close(fig3)
st.image(buf3.getvalue())

# --- Category budgets ---
if cat_budgets:
    st.subheader("Category Budgets")
    cb_data = []
    cat_spent = filtered.groupby("category")["paise"].sum().to_dict()
    for cat, cb in cat_budgets.items():
        spent = cat_spent.get(cat, 0)
        pct = spent * 100 // cb if cb else 0
        cb_data.append({"Category": cat, "Budget": fmt(cb), "Spent": fmt(spent), "Used%": pct})
    st.table(pd.DataFrame(cb_data))

# --- Expense table ---
st.subheader("Expenses")
display = filtered[["date", "merchant", "category", "rupees"]].copy()
display["date"] = display["date"].dt.strftime("%Y-%m-%d")
display["rupees"] = display["rupees"].map(lambda x: f"₹{x:,.2f}")
display.columns = ["Date", "Merchant", "Category", "Amount"]
st.dataframe(display, use_container_width=True)

# --- Top merchants ---
st.subheader("Top Merchants")
top = filtered.groupby("merchant")["rupees"].sum().sort_values(ascending=False).head(10)
st.bar_chart(top)

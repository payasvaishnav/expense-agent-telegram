# Expense Bot

A personal finance bot for Telegram. Just talk to it naturally — no commands needed.

---

## Quick start

```bash
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # Mac / Linux
pip install -r requirements.txt
```

Copy `.env.example` to `.env` and fill in four values:

| Key | Where to get it |
|-----|----------------|
| `TELEGRAM_TOKEN` | Message @BotFather → /newbot |
| `INVITE_CODE` | Make up any password (8+ characters) |
| `GEMINI_API_KEY` | [Google AI Studio](https://aistudio.google.com) → Get API key |
| `GEMINI_MODEL` | `gemini-2.0-flash-lite` (free tier) |

Then run:

```bash
python -m pytest          # should all pass
python -m expensebot.bot
```

Send `/join YOUR_CODE` to your bot in Telegram to get started.

---

## How to talk to it

Just type naturally. A few examples:

**Logging expenses**
```
paid 250 at Zomato
spent 1200 on groceries at Dmart yesterday
Uber 180
coffee 60
```

**Checking spending**
```
how much did I spend this week?
show my food expenses this month
what did I spend on travel in November?
```

**Budget**
```
set my budget to 30000
food budget 5000
what's my budget?
show my category budgets
remove food budget
```

**Reports & charts**
```
show me a pie chart
compare with last month
top merchants
report for last week
```

**Recurring expenses** (rent, subscriptions, etc.)
```
remind me rent 15000 on the 1st every month
show my recurring expenses
remove recurring 2
```

**Editing**
```
show recent expenses      ← gives you IDs
change expense 42 amount to 500
change expense 42 merchant to Swiggy
delete expense 42
```

**Summaries**
```
turn on daily summaries
turn off daily summaries
turn on month-end summary
```

**Voice notes**  
Just send a voice message: *"paid two fifty at Zomato"* — the bot extracts the expense and asks you to confirm before saving.

**UPI screenshots**  
Send a payment screenshot. The bot reads the amount, merchant and date, then asks to confirm. The image is never stored.

---

## Auto-categorisation

The bot knows common Indian merchants automatically:

| Category | Examples |
|----------|---------|
| Food | Zomato, Swiggy, Blinkit, Zepto, Domino's, McDonald's, Chai Point |
| Travel | Uber, Ola, Rapido, IRCTC, Indigo, Metro |
| Shopping | Amazon, Flipkart, Myntra, DMart, Decathlon, Croma |
| Bills | Airtel, Jio, Netflix, Hotstar, LIC, Spotify |
| Fun | PVR, INOX, BookMyShow, Cult.fit |

If it categorises something wrong, just tell it: *"move that to Shopping"* (via the Category button) and it will remember for next time.

---

## Privacy

- Your messages and voice notes are sent to Google's Gemini API. On the free tier they may be used to improve Google's products.
- **Images and voice are never stored** by this bot after processing.
- The database is backed up daily (`backups/` folder, last 7 days kept).
- `/deleteme confirm` erases everything immediately — your data won't appear in future backups.

---

## Streamlit dashboard (optional)

Add `DASHBOARD_USER_ID=<your Telegram user ID>` to `.env`, install extras, and run:

```bash
pip install streamlit pandas
streamlit run dashboard.py
```

Opens at `http://localhost:8501` — visible only to you.

---

## Notes

- Data lives in `expenses_multi.db`. Back it up — the bot owner can read all users' data.
- Run only one copy of the bot at a time.
- Windows may need `pip install tzdata`.
- A changed `INVITE_CODE` blocks new joins but doesn't remove existing members.

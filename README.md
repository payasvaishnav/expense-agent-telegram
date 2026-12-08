# Expense Agent for Telegram

Track your spending by texting your bot. No forms, no spreadsheets.

## What it does

Just send a message:

```
paid 250 at Zomato
Uber 180 yesterday
coffee 60
```

It logs the expense, categorises it, and tells you your remaining budget.

## Examples

Log an expense — type it however you like:
```
paid 1200 at DMart
Swiggy 320
spent 450 on groceries
```

Check spending:
```
how much did I spend this week?
show my food expenses this month
```

Budget:
```
set my budget to 30000
food budget 5000
```

Reports:
```
pie chart
compare with last month
top merchants
```

Recurring (rent, subscriptions):
```
remind me rent 15000 on the 1st every month
show my recurring expenses
```

Edit or delete:
```
show recent expenses
change expense 42 amount to 500
delete expense 42
```

Voice: send a voice message describing what you paid, confirm, done.

Screenshots: forward a UPI payment screenshot, it reads the details and saves after confirmation.

## Auto-categorisation

Knows common Indian merchants automatically:

| Category | Examples |
|----------|---------|
| Food | Zomato, Swiggy, Blinkit, Zepto, Domino's, Chai Point, BigBasket |
| Travel | Uber, Ola, Rapido, IRCTC, Indigo, Metro |
| Shopping | Amazon, Flipkart, Myntra, DMart, Decathlon, Croma |
| Bills | Airtel, Jio, Netflix, Hotstar, Spotify, LIC |
| Fun | PVR, INOX, BookMyShow, Cult.fit |

Tap Category on any expense to correct it — it remembers for next time.

## Alerts

Budget alerts at 50%, 80% and 100% — once per month. Per-category alerts too. Optional daily and month-end summaries.

## Multi-user

One bot, multiple people. Each person's data is fully isolated. Invite others with a shared code.

## Dashboard

Optional local web dashboard (Streamlit) showing trends, charts and top merchants. Visible only to you.

## Privacy

Voice notes and screenshots are never stored after processing. Database is backed up daily, last 7 kept. `/deleteme confirm` erases everything immediately.

## Setup

1. Create a bot via [@BotFather](https://t.me/BotFather) and copy the token.
2. Get a free API key from [Google AI Studio](https://aistudio.google.com).
3. Copy `.env.example` to `.env` and fill in `TELEGRAM_TOKEN`, `INVITE_CODE`, `GEMINI_API_KEY`, `GEMINI_MODEL`.
4. `pip install -r requirements.txt` then `python -m expensebot.bot`.
5. Send `/join YOUR_CODE` to your bot.

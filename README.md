# 💸 Expense Agent for Telegram

Track every rupee without lifting a finger. Just tell your Telegram bot what you spent — it handles the rest.

---

## What it does

Send a message. That's it.

```
paid 250 at Zomato
Uber 180 yesterday
coffee 60 at Starbucks
```

The agent logs the expense, picks the right category automatically, and tells you how much of your budget is left — all in one reply.

---

## It understands you

No forms. No buttons. No commands to memorise. Talk to it the way you'd text a friend.

**Track spending**
> "paid 1200 at DMart"
> "spent 450 on groceries"
> "Swiggy 320"

**Check your spending**
> "how much did I spend this week?"
> "show my food expenses this month"
> "what did I spend on travel in November?"

**Set a budget**
> "set my budget to 30000"
> "food budget 5000"
> "what's my budget?"

**Get reports**
> "show me a pie chart"
> "compare with last month"
> "who are my top merchants?"

**Recurring expenses** — rent, Netflix, gym
> "remind me rent 15000 on the 1st every month"
> "show my recurring expenses"

**Edit or delete**
> "show recent expenses"
> "change expense 42 amount to 500"
> "delete expense 42"

**Voice notes**
Just record a voice message: *"paid two fifty at Zomato"* — it extracts the expense and asks you to confirm.

**UPI screenshots**
Forward a payment screenshot — it reads the amount, merchant and date, then saves it after your confirmation.

---

## Smart auto-categorisation

The agent knows hundreds of Indian merchants out of the box:

| Category | Recognised automatically |
|----------|--------------------------|
| 🍔 Food | Zomato, Swiggy, Blinkit, Zepto, Domino's, McDonald's, Chai Point, BigBasket… |
| 🚗 Travel | Uber, Ola, Rapido, IRCTC, Indigo, Metro, MakeMyTrip… |
| 🛍️ Shopping | Amazon, Flipkart, Myntra, DMart, Decathlon, Croma, Nykaa… |
| 📱 Bills | Airtel, Jio, Netflix, Hotstar, Spotify, LIC, Bescom… |
| 🎉 Fun | PVR, INOX, BookMyShow, Cult.fit… |

Got it wrong? Tap **Category** on any expense to fix it — the agent remembers your preference forever.

---

## Alerts & summaries

- 🔔 Budget alerts at **50%, 80% and 100%** — once per month, not every message
- 📊 **Daily summary** at 9 pm (opt in)
- 📅 **Month-end summary** when the month closes (opt in)
- Per-category budget alerts too — overspending on Food? You'll know.

---

## Multi-user

One bot, many people. Each user's data is completely isolated — your expenses, budgets and settings are yours alone. Invite friends or family with a shared code.

---

## Dashboard

An optional local web dashboard shows your spending trends, category breakdown, top merchants and daily chart — all in a browser, visible only to you.

---

## Privacy

- Voice notes and screenshots are processed and immediately discarded — never stored.
- The database is backed up daily; backups are kept for 7 days then deleted.
- Send `/deleteme confirm` at any time to erase all your data permanently.

---

## Setup

1. Create a bot with [@BotFather](https://t.me/BotFather) and copy the token.
2. Get a free Gemini API key from [Google AI Studio](https://aistudio.google.com).
3. Copy `.env.example` → `.env` and fill in `TELEGRAM_TOKEN`, `INVITE_CODE`, `GEMINI_API_KEY`, `GEMINI_MODEL`.
4. `pip install -r requirements.txt` then `python -m expensebot.bot`.
5. Send `/join YOUR_CODE` to your bot and start talking.

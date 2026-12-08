# Expense bot

## Setup
1. In Telegram, message @BotFather, send /newbot, copy the token.
2. Choose a long INVITE_CODE. Each person, including you, sends `/join CODE` to the bot.
3. Create a Gemini API key in Google AI Studio.
4. Copy `.env.example` to `.env` and fill it in. Never commit it.
5. Run:

       python -m venv .venv
       source .venv/bin/activate      # Windows: .venv\Scripts\activate
       pip install -r requirements.txt
       python -m pytest
       python -m expensebot.bot

## Use
Type "paid 250 at Chai Point" or "how much on food last week?".

### Commands
| Command | Description |
|---------|-------------|
| `/summary` | This month's breakdown by category |
| `/report` | Bar chart for the month |
| `/report pie` | Pie chart |
| `/report compare` | This month vs last month |
| `/report merchants` | Top merchants |
| `/report YYYY-MM-DD YYYY-MM-DD` | Custom date range |
| `/export` | Download CSV of all expenses |
| `/budget 25000` | Set monthly budget |
| `/catbudget Food 5000` | Set per-category budget (`clear` to remove) |
| `/recent` | List recent expenses with IDs |
| `/edit <id>` | Edit amount, merchant, date or category |
| `/delete <id>` | Delete an expense (asks for confirmation) |
| `/recurring` | List recurring expenses |
| `/recurring add <amount> <merchant> <category> <day> <label>` | Add recurring |
| `/recurring remove <id>` | Remove recurring |
| `/daily on\|off` | Daily summary at 9 pm IST |
| `/monthend on\|off` | Month-end summary |
| `/retry` | Retry unprocessed messages |
| `/privacy` | Privacy notice |
| `/deleteme confirm` | Erase all your data |

### Voice notes
Send a voice message describing what you paid. The bot extracts the expense and asks for confirmation before saving. Voice data is not stored.

### UPI screenshots
Send a payment screenshot. The bot reads the amount, merchant and date, then asks for confirmation before saving. Images are not stored.

## Streamlit dashboard (optional)
Add `DASHBOARD_USER_ID=<your Telegram user ID>` to `.env`, then:

    pip install streamlit pandas
    streamlit run dashboard.py

The dashboard is bound to localhost (port 8501) and shows only your own data.

## Notes
- Multi-user data lives in `expenses_multi.db` (or `DB_PATH` in `.env`).
- The database is backed up daily to `backups/YYYY-MM-DD.db`; the last 7 copies are kept.
- Run only one copy of the bot. Back up the database; you can read everyone's data, so protect it.
- A changed INVITE_CODE blocks new joins but does not remove existing members.
- The bot replies only while it is running. Telegram keeps unread updates for up to 24 hours.
- Free-tier prompts may be used to improve Google's models. Do not type account numbers.
- Windows may need `pip install tzdata`.

## Privacy
Your text messages, voice notes and payment screenshots are sent to Google's Gemini API. On the free tier they may be used to improve Google's products. Voice and image data is not stored by this bot after processing. Backups are retained for 7 days. `/deleteme confirm` erases all your data immediately; it will not appear in future backups.

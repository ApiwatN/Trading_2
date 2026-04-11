import MetaTrader5 as mt5
from datetime import datetime, timedelta

mt5.initialize()
# Get history deals for the last 30 days
from_date = datetime.now() - timedelta(days=30)
deals = mt5.history_deals_get(from_date, datetime.now())

if deals:
    ai_deals = [d for d in deals if getattr(d, 'magic', 0) in [99999, 99901, 99902, 99903] and d.profit != 0]
    wins = len([d for d in ai_deals if d.profit > 0])
    total = len(ai_deals)
    win_rate = (wins / total * 100) if total > 0 else 0.0
    print(f"Total AI Trades: {total}, Wins: {wins}, WR: {win_rate:.2f}%")
else:
    print("No deals")

mt5.shutdown()

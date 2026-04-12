import sys
sys.stdout.reconfigure(encoding='utf-8')
import os
import json
import time
import requests
from datetime import datetime, timedelta
import MetaTrader5 as mt5

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, "port", "telegram.json")

TELEGRAM_TOKEN = "8032766212:AAG2u1jWgi4NBERFrX82Ps6QWVf-YHkp4sw"
TELEGRAM_API_URL = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}"

# Magic numbers ที่บอทของเราใช้
AI_MAGICS = [99999, 99901, 99902, 99903]

def get_chat_id():
    """ดึงหรือค้นหา Chat ID อัตโนมัติจากไฟล์ หรือจากข้อความ /start ล่าสุด"""
    # 1. เช็คในไฟล์คอนฟิกก่อน
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r") as f:
                data = json.load(f)
                if "chat_id" in data:
                    return data["chat_id"]
        except:
            pass
            
    # 2. ถ้าไม่มีในไฟล์ ให้ขโมยมาจาก Updates
    try:
        req = requests.get(f"{TELEGRAM_API_URL}/getUpdates", timeout=10)
        updates = req.json()
        if updates.get("ok") and updates.get("result"):
            for update in reversed(updates["result"]): # เอาข้อความล่าสุด
                if "message" in update and "chat" in update["message"]:
                    chat_id = update["message"]["chat"]["id"]
                    # เซฟเก็บไว้ใช้ทีหลัง
                    os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
                    with open(CONFIG_FILE, "w") as f:
                        json.dump({"chat_id": chat_id}, f)
                    print(f"✅ [Telegram] ค้นพบ Chat ID อัตโนมัติ: {chat_id}")
                    return chat_id
    except Exception as e:
        print(f"❌ [Telegram] ค้นหา Chat ID ล้มเหลว: {e}")
        
    return None

def send_message(text):
    """ส่งข้อความไปยัง Telegram"""
    chat_id = get_chat_id()
    if not chat_id:
        print("⚠️ [Telegram] ส่งข้อความไม่ได้ เพราะหา Chat ID ไม่เจอ (ลืมพิมพ์ /start รึเปล่า?)")
        return False
        
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML"
    }
    try:
        resp = requests.post(f"{TELEGRAM_API_URL}/sendMessage", json=payload, timeout=10)
        return resp.status_code == 200
    except:
        return False

def get_win_rate():
    """คำนวณ Win Rate จากประวัติ 30 วันย้อนหลัง"""
    from_date = datetime.now() - timedelta(days=30)
    to_date = datetime.now() + timedelta(days=1)
    
    # ดึงประวัติ MT5
    try:
        deals = mt5.history_deals_get(from_date, to_date)
        if not deals: return 0.0, 0, 0
        
        # กรองเฉพาะ Deals ที่ AI ของเราเป็นคนเปิด/ปิด และกำไร/ขาดทุนชัดเจน
        ai_deals = [d for d in deals if getattr(d, 'magic', 0) in AI_MAGICS and d.profit != 0]
        total_trades = len(ai_deals)
        
        if total_trades == 0: return 0.0, 0, 0
        
        wins = len([d for d in ai_deals if d.profit > 0])
        win_rate = (wins / total_trades) * 100
        return win_rate, wins, total_trades
    except Exception as e:
        print(f"❌ Error calculating Win Rate: {e}")
        return 0.0, 0, 0

def send_new_order_alert(symbol, direction, entry_price, lot_size, details=None):
    """ยิงแจ้งเตือนเมื่อเปิดออเดอร์ใหม่ พร้อมรายละเอียดแบบ SMC Hybrid AI"""
    win_rate, wins, total = get_win_rate()
    if details is None: details = {}
    
    icon = "🟢" if direction.upper() == "BUY" else "🔴"
    
    msg = f"🎯 <b>[NEW ORDER PLACED]</b>\n"
    msg += f"────────────────\n"
    msg += f"<b>{icon} Pair:</b> {symbol}\n"
    msg += f"<b>📈 Action:</b> {direction.upper()} (Lot: {lot_size})\n"
    msg += f"<b>📌 Entry:</b> {entry_price:.5f}\n"
    msg += f"────────────────\n"
    msg += f"📌 <b>Trade Style:</b> {details.get('style', 'N/A')}\n"
    msg += f"🧭 <b>Trend Control:</b> {details.get('trend', 'N/A')}\n"
    msg += f"📰 <b>News Bias:</b> {details.get('news_trend', 'N/A')}\n"
    msg += f"🎯 <b>Zone TF:</b> {details.get('zone_tf', 'N/A')}\n"
    msg += f"🗝️ <b>Key Level Type:</b> {details.get('key_level', 'N/A')}\n"
    msg += f"⏱️ <b>Entry TF:</b> {details.get('entry_tf', 'N/A')}\n"
    msg += f"⚡ <b>Entry Trigger:</b> {details.get('trigger', 'N/A')}\n"
    msg += f"💰 <b>Risk/Structure:</b> SL placement @ {details.get('risk', 'N/A')}\n"
    msg += f"────────────────\n"
    msg += f"📊 <b>Win Rate ปัจจุบัน:</b> {win_rate:.1f}% ({wins}/{total} ไม้)\n"
    
    send_message(msg)

def send_close_order_alert(ticket, symbol, profit_money=None):
    """ยิงแจ้งเตือนเมื่อออเดอร์ถูกปิด"""
    win_rate, wins, total = get_win_rate()
    
    icon = "🟩" if profit_money is not None and profit_money >= 0 else "🟥"
    
    msg = f"🏁 <b>[ORDER CLOSED]</b>\n"
    msg += f"────────────────\n"
    msg += f"<b>🎟 Ticket:</b> #{ticket}\n"
    msg += f"<b>📌 Pair:</b> {symbol}\n"
    if profit_money is not None:
        msg += f"<b>{icon} P&L:</b> ${profit_money:,.2f}\n"
    msg += f"────────────────\n"
    msg += f"📊 <b>Win Rate ปัจจุบัน:</b> {win_rate:.1f}% ({wins}/{total} ไม้)\n"
    
    send_message(msg)

def send_hourly_summary():
    """ยิงสรุปพอร์ตและสถานการณ์รายชั่วโมง"""
    win_rate, wins, total = get_win_rate()
    
    acc = mt5.account_info()
    if not acc: return
    
    balance = acc.balance
    equity = acc.equity
    drawdown = ((balance - equity) / balance * 100) if equity < balance else 0.0
    
    positions = mt5.positions_get()
    ai_positions = [p for p in positions if getattr(p, 'magic', 0) in AI_MAGICS] if positions else []
    active_count = len(ai_positions)
    
    total_profit = sum(p.profit for p in ai_positions)
    profit_icon = "🟩" if total_profit >= 0 else "🟥"
    
    msg = f"⏱️ <b>[HOURLY BOT STATUS]</b> - {datetime.now().strftime('%H:00')}\n"
    msg += f"────────────────\n"
    msg += f"💰 <b>Balance:</b> ${balance:,.2f}\n"
    msg += f"⚖️ <b>Equity:</b> ${equity:,.2f}\n"
    if drawdown > 0:
        msg += f"📉 <b>Drawdown:</b> -{drawdown:.2f}%\n"
    msg += f"────────────────\n"
    msg += f"📊 <b>Win Rate รวม:</b> {win_rate:.1f}% ({total} ไม้)\n"
    msg += f"📂 <b>ออเดอร์ที่ถืออยู่:</b> {active_count} ไม้\n"
    
    if active_count > 0:
        msg += f"{profit_icon} <b>Unrealized P&L:</b> ${total_profit:,.2f}\n"
        
    send_message(msg)

if __name__ == "__main__":
    # Test script run
    if mt5.initialize():
        print("Test Send Message...")
        send_message("👋 ทดสอบเชื่อมต่อ Telegram แจ้งเตือนของระบบ AI Trading")
        mt5.shutdown()

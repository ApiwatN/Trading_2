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

def draw_chart_snapshot(symbol, direction, entry_price, sl_price, tp_price, details, tf_code=None):
    """
    วาดกราฟแท่งเทียน + EMA + SL/TP + Fibo + Key Level Zone แล้วบันทึกเป็น PNG
    Returns: path ของไฟล์รูปภาพ หรือ None ถ้าล้มเหลว
    """
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        import numpy as np
        import os, time

        if tf_code is None:
            tf_code = mt5.TIMEFRAME_M15

        rates = mt5.copy_rates_from_pos(symbol, tf_code, 0, 60)
        if rates is None or len(rates) < 10:
            return None

        # ── Theme ──
        BG      = '#0d1117'; PANEL = '#161b22'; GRD = '#21262d'
        GREEN   = '#00d26a'; RED   = '#ff4757'; AMBER = '#ffa502'
        PURPLE  = '#7b5ea7'; BLUE  = '#58a6ff'; TXT   = '#e6edf3'
        EMA20C  = '#ffd700'; EMA50C = '#00b4d8'; FIBOC = '#b388ff'

        closes = [r['close'] for r in rates]
        ema20v = []
        ema50v = []
        k20 = 2 / (20 + 1); k50 = 2 / (50 + 1)
        e20 = closes[0]; e50 = closes[0]
        for c in closes:
            e20 = c * k20 + e20 * (1 - k20)
            e50 = c * k50 + e50 * (1 - k50)
            ema20v.append(e20); ema50v.append(e50)

        fig = plt.figure(figsize=(14, 9), facecolor=BG)
        gs  = fig.add_gridspec(1, 2, width_ratios=[2.2, 1], wspace=0.04)
        ax  = fig.add_subplot(gs[0])
        ai  = fig.add_subplot(gs[1])
        ax.set_facecolor(PANEL); ai.set_facecolor(BG); ai.axis('off')

        # Candlestick
        for i, r in enumerate(rates):
            col = GREEN if r['close'] >= r['open'] else RED
            ax.plot([i, i], [r['low'], r['high']], color=col, lw=0.8, alpha=0.85)
            body_bot = min(r['open'], r['close'])
            body_h   = max(abs(r['close'] - r['open']), entry_price * 0.000015)
            ax.add_patch(plt.Rectangle((i - 0.35, body_bot), 0.70, body_h, color=col, alpha=0.85))

        n = len(rates)
        xs = range(n)
        ax.plot(xs, ema20v, color=EMA20C, lw=1.4, label='EMA 20', zorder=3)
        ax.plot(xs, ema50v, color=EMA50C, lw=1.4, label='EMA 50', zorder=3)

        # SL / TP
        ax.axhline(sl_price, color=RED,   ls='--', lw=1.0, alpha=0.85, label=f'SL  {sl_price:.5f}')
        ax.axhline(tp_price, color=GREEN, ls='--', lw=1.0, alpha=0.85, label=f'TP  {tp_price:.5f}')
        ax.axhspan(sl_price, entry_price, alpha=0.07, color=RED)
        ax.axhspan(entry_price, tp_price, alpha=0.07, color=GREEN)

        # Entry arrow
        arrow_dy = abs(tp_price - sl_price) * 0.3
        ax.annotate('', xy=(n - 1, entry_price + arrow_dy * 0.35),
                    xytext=(n - 1, entry_price + arrow_dy),
                    arrowprops=dict(arrowstyle='->', color=AMBER, lw=2.2))
        ax.text(n - 0.5, entry_price + arrow_dy * 0.35,
                f'  {direction}\n  {entry_price:.5f}', color=AMBER, fontsize=7.5, fontweight='bold', va='bottom')

        # Fibo line
        fibo_level = details.get('fibo_level', 'N/A')
        if fibo_level and fibo_level != 'N/A':
            try:
                highs = [r['high'] for r in rates]; lows = [r['low'] for r in rates]
                sh = max(highs); sl_swing = min(lows)
                fibo_price = sh - (sh - sl_swing) * float(fibo_level)
                ax.axhline(fibo_price, color=FIBOC, ls=':', lw=1.0, alpha=0.85, label=f'Fibo {fibo_level}  {fibo_price:.5f}')
            except: pass

        # Key Level zone
        kl = details.get('key_level', '')
        if kl:
            kl_center = details.get('ema20', entry_price) or entry_price
            kl_h = kl_center + abs(tp_price - sl_price) * 0.10
            kl_l = kl_center - abs(tp_price - sl_price) * 0.05
            ax.axhspan(kl_l, kl_h, alpha=0.10, color=PURPLE)
            ax.text(1, kl_l, f'Key Level ({kl})', color=PURPLE, fontsize=6.0, alpha=0.85)

        # Axes styling
        ax.set_facecolor(PANEL)
        ax.grid(True, color=GRD, lw=0.5, alpha=0.6)
        ax.set_xlim(-1, n + 2)
        spread = max(abs(tp_price - sl_price) * 1.5, entry_price * 0.0005)
        ax.set_ylim(min(sl_price, entry_price) - spread, max(tp_price, entry_price) + spread)
        ax.tick_params(colors=TXT, labelsize=7)
        for sp in ax.spines.values(): sp.set_color(GRD)
        ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda x, _: f'{x:.5f}'))
        ax.set_xticklabels([])

        legend = ax.legend(loc='upper left', fontsize=6.5, framealpha=0.25,
                           labelcolor=TXT, facecolor=PANEL, edgecolor=GRD)
        tf_names = {mt5.TIMEFRAME_M1:'M1', mt5.TIMEFRAME_M5:'M5', mt5.TIMEFRAME_M15:'M15',
                    mt5.TIMEFRAME_M30:'M30', mt5.TIMEFRAME_H1:'H1', mt5.TIMEFRAME_H4:'H4'}
        tf_str = tf_names.get(tf_code, 'M15')
        grade  = details.get('trade_grade', '')
        ax.set_title(f'{symbol}  {tf_str}  —  {grade}', color=TXT, fontsize=10, fontweight='bold', pad=8)

        # Info Panel (English only — no Thai font)
        ema20_v  = details.get('ema20', 0) or 0
        ema50_v  = details.get('ema50', 0) or 0
        rsi_v    = details.get('rsi', 0)   or 0
        atr_v    = details.get('atr', 0)   or 0
        vol_r    = details.get('vol_ratio', 1.0)
        conf     = details.get('confidence', 50)
        news_b   = details.get('news_trend', 'N/A')
        allow    = details.get('trade_allowance', 'N/A')
        kl_type  = details.get('key_level', 'S/R Zone')
        trigger  = details.get('trigger', 'N/A')
        reason   = details.get('reason', 'N/A')
        trend_d  = details.get('trend', 'N/A')

        sym_info = mt5.symbol_info(symbol)
        pt = sym_info.point if sym_info else 0.00001
        sl_pips = abs(entry_price - sl_price) / pt / 10
        tp_pips = abs(entry_price - tp_price) / pt / 10
        rr      = tp_pips / sl_pips if sl_pips > 0 else 0

        from datetime import datetime as _dt
        lines = [
            (f"[NEW ORDER]  {symbol}", None, 8, True),
            (f"{direction}  (Grade: {grade})", GREEN if direction == 'BUY' else RED, 8, True),
            ("", None, 4, False),
            ("-- ENTRY --", GRD, 5.8, False),
            (f"Entry      : {entry_price:.5f}", TXT, 6.2, False),
            (f"SL         : {sl_price:.5f}  ({sl_pips:.1f} pips)", RED, 6.2, False),
            (f"TP         : {tp_price:.5f}  ({tp_pips:.1f} pips)", GREEN, 6.2, False),
            (f"R:R        : 1:{rr:.1f}", AMBER, 6.2, False),
            ("", None, 3, False),
            ("-- TRADE GRADE --", GRD, 5.8, False),
            (f"Grade      : {grade}", AMBER, 6.2, False),
            (f"Confidence : {conf}%", AMBER, 6.2, False),
            (f"Reason     : {reason}", TXT, 5.8, False),
            ("", None, 3, False),
            ("-- KEY LEVEL --", GRD, 5.8, False),
            (f"Type       : {kl_type}", PURPLE, 6.2, False),
            (f"Trend      : {trend_d}", TXT, 6.2, False),
            ("", None, 3, False),
            ("-- INDICATORS --", GRD, 5.8, False),
            (f"EMA 20     : {ema20_v:.5f}", EMA20C, 6.2, False),
            (f"EMA 50     : {ema50_v:.5f}", EMA50C, 6.2, False),
            (f"RSI 14     : {rsi_v:.1f}", TXT, 6.2, False),
            (f"ATR 14     : {atr_v:.6f}", TXT, 6.2, False),
            (f"Volume     : {vol_r:.2f}x avg", TXT, 6.2, False),
            ("", None, 3, False),
            ("-- FIBONACCI --", GRD, 5.8, False),
            (f"Fibo Level : {fibo_level}", FIBOC, 6.2, False),
            ("", None, 3, False),
            ("-- NEWS --", GRD, 5.8, False),
            (f"Bias       : {news_b}", GREEN if 'ON' in str(news_b) else RED, 6.2, False),
            (f"Allowance  : {allow}", TXT, 6.2, False),
            ("", None, 3, False),
            (f"Trigger    : {trigger}", TXT, 5.8, False),
            (f"Time       : {_dt.now().strftime('%Y-%m-%d %H:%M')}", '#6e7681', 5.8, False),
        ]

        y = 0.99
        for text, color, size, bold in lines:
            if color == GRD:
                ai.text(0.0, y, text, transform=ai.transAxes, va='top', fontsize=size, color='#444c56', fontfamily='monospace')
            elif color is None and not text:
                y -= size / 400
                continue
            else:
                ai.text(0.0, y, text, transform=ai.transAxes, va='top', fontsize=size,
                        color=color or TXT, fontweight='bold' if bold else 'normal', fontfamily='monospace')
            y -= (size + 1) / 130

        # Save
        cache_dir = os.path.join(BASE_DIR, "dashboard_cache")
        os.makedirs(cache_dir, exist_ok=True)
        out = os.path.join(cache_dir, f"order_chart_{symbol}_{int(time.time())}.png")
        plt.savefig(out, dpi=120, bbox_inches='tight', facecolor=BG)
        plt.close()
        return out
    except Exception as e:
        print(f"[Chart] Draw failed: {e}")
        return None

def send_new_order_alert(symbol, direction, entry_price, lot_size, details=None):
    """ยิงแจ้งเตือนเมื่อเปิดออเดอร์ใหม่ พร้อมรูปกราฟและรายละเอียดเชิงลึก"""
    win_rate, wins, total = get_win_rate()
    if details is None: details = {}

    sl_price   = details.get("sl_price")
    tp_price   = details.get("tp_price")
    risk_money = details.get("risk_money", 0)
    grade      = details.get("trade_grade", "SMC")
    conf       = details.get("confidence", 50)
    reason     = details.get("reason", "N/A")
    icon       = "🟢" if direction.upper() == "BUY" else "🔴"

    # เพิ่ม entry/SL/TP กลับเข้า details เพื่อส่งให้ draw_chart_snapshot
    details["sl_price"] = sl_price
    details["tp_price"] = tp_price

    # ── วาดกราฟ ──
    chart_path = None
    if sl_price and tp_price:
        try:
            tf_map_str = {"M5": mt5.TIMEFRAME_M5, "M15": mt5.TIMEFRAME_M15,
                          "M30": mt5.TIMEFRAME_M30, "H1": mt5.TIMEFRAME_H1, "H4": mt5.TIMEFRAME_H4}
            entry_tf   = details.get("entry_tf", "M15")
            tf_code    = tf_map_str.get(entry_tf, mt5.TIMEFRAME_M15)
            chart_path = draw_chart_snapshot(symbol, direction.upper(), entry_price, sl_price, tp_price, details, tf_code)
        except Exception as _e:
            print(f"[Chart] Skipped: {_e}")

    # ── สร้าง Caption ──
    sym_info = mt5.symbol_info(symbol)
    pt = sym_info.point if sym_info else 0.00001
    caption = f"🎯 <b>[NEW ORDER]</b> {symbol}\n"
    caption += "────────────────\n"
    caption += f"<b>{icon} {direction.upper()}</b>  Lot: {lot_size}  |  Grade: <b>{grade}</b>  |  Conf: <b>{conf}%</b>\n"
    caption += f"📌 <b>Entry:</b> {entry_price:.5f}\n"
    if sl_price and tp_price:
        sl_pips = abs(entry_price - sl_price) / pt / 10
        tp_pips = abs(entry_price - tp_price) / pt / 10
        rr = tp_pips / sl_pips if sl_pips > 0 else 0
        caption += f"🛑 <b>SL:</b> {sl_price:.5f}  ({sl_pips:.1f} pips  | -${risk_money:.2f})\n"
        caption += f"🎯 <b>TP:</b> {tp_price:.5f}  ({tp_pips:.1f} pips  | R:R 1:{rr:.1f})\n"
    caption += "────────────────\n"
    caption += f"⚡ <b>Trigger:</b> {details.get('trigger', 'N/A')}\n"
    caption += f"🧠 <b>Reason:</b> {reason}\n"
    caption += f"🗺 <b>Key Level:</b> {details.get('key_level', 'N/A')}\n"
    caption += f"📰 <b>News:</b> {details.get('news_trend', 'N/A')}  ({details.get('trade_allowance', 'N/A')})\n"
    caption += f"📏 <b>Fibo:</b> {details.get('fibo_level', 'N/A')}\n"
    caption += f"📊 <b>EMA20:</b> {details.get('ema20', 0):.5f}  |  <b>EMA50:</b> {details.get('ema50', 0):.5f}\n"
    caption += f"   <b>RSI:</b> {details.get('rsi', 0):.1f}  |  <b>Vol:</b> {details.get('vol_ratio', 1.0):.2f}x avg\n"
    caption += "────────────────\n"
    caption += f"📊 <b>Win Rate:</b> {win_rate:.1f}% ({wins}/{total} trades)\n"

    # ── ส่ง Photo หรือ Text ──
    chat_id = get_chat_id()
    if not chat_id:
        return False

    if chart_path and os.path.exists(chart_path):
        try:
            with open(chart_path, 'rb') as img:
                resp = requests.post(
                    f"{TELEGRAM_API_URL}/sendPhoto",
                    data={"chat_id": chat_id, "caption": caption[:1024], "parse_mode": "HTML"},
                    files={"photo": img},
                    timeout=20
                )
            os.remove(chart_path)  # ลบภาพขยะหลังส่ง
            return resp.status_code == 200
        except Exception as _e:
            print(f"[Telegram] Photo send failed: {_e}")

    # Fallback: ส่งข้อความธรรมดาถ้าวาดกราฟไม่สำเร็จ
    return send_message(caption)

def send_close_order_alert(ticket, symbol, profit_money=None, close_reason="Hit TP/SL", hold_duration="N/A"):
    """ยิงแจ้งเตือนเมื่อออเดอร์ถูกปิดแบบสมบูรณ์"""
    win_rate, wins, total = get_win_rate()
    
    icon = "🟩" if profit_money is not None and profit_money > 0 else ("🟥" if profit_money is not None and profit_money < 0 else "⬜")
    
    msg = f"🏁 <b>[ORDER CLOSED]</b> {symbol}\n"
    msg += f"────────────────\n"
    msg += f"<b>🎟 Ticket:</b> #{ticket}\n"
    if profit_money is not None:
        msg += f"<b>{icon} P&L:</b> ${profit_money:,.2f}\n"
    msg += f"🛑 <b>Reason:</b> {close_reason}\n"
    msg += f"⏱️ <b>Hold Duration:</b> {hold_duration}\n"
    msg += f"────────────────\n"
    msg += f"📊 <b>Win Rate:</b> {win_rate:.1f}% ({wins}/{total} ไม้)\n"
    
    send_message(msg)

def send_partial_close_alert(ticket, symbol, profit_money, step_name):
    """แจ้งเตือนเมื่อมีการตัดแบ่งกำไร Partial Close 50% หรือขยับ SL บังหน้าทุน"""
    msg = f"💰 <b>[PARTIAL PROFIT]</b> {symbol}\n"
    msg += f"────────────────\n"
    msg += f"<b>🎟 Ticket:</b> #{ticket}\n"
    msg += f"<b>🟩 P&L (+):</b> +${profit_money:,.2f}\n"
    msg += f"<b>🛡️ Action:</b> {step_name}\n"
    msg += f"────────────────\n"
    send_message(msg)

def send_error_alert(title, error_message):
    """แจ้งเตือนเหตุฉุกเฉิน (Max Daily Loss, Halt)"""
    msg = f"🚨 <b>[{title}]</b>\n"
    msg += f"────────────────\n"
    msg += f"⚠️ {error_message}\n"
    msg += f"────────────────\n"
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

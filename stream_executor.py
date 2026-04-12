import sys
sys.stdout.reconfigure(encoding='utf-8')
import os
import json
import time
from datetime import datetime
import MetaTrader5 as mt5

try:
    from notifier import (
        send_new_order_alert, send_close_order_alert,
        send_partial_close_alert, send_error_alert as _notifier_error_alert
    )
except ImportError:
    send_new_order_alert = None
    send_close_order_alert = None
    send_partial_close_alert = None
    _notifier_error_alert = None

try:
    from bot_utils import (
        log_info, log_error,
        safe_read_json, atomic_write_json,
        is_global_halt, send_error_alert
    )
except ImportError:
    # Fallback ถ้ารัน standalone
    def log_info(m): print(m)
    def log_error(m, **kw): print(f"[ERR] {m}")
    def safe_read_json(p): 
        import json; return json.load(open(p)) if os.path.exists(p) else None
    def atomic_write_json(p, d, **kw):
        import json
        with open(p+".tmp","w") as f: json.dump(d,f)
        os.replace(p+".tmp", p)
    def is_global_halt(): return False
    def send_error_alert(m): print(f"[ALERT] {m}")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ==========================================
# ค่า MAX SPREAD Config (Phase 2) — หน่วยเป็น Price (ไม่ใช่ Pips)
# ==========================================
MAX_SPREAD_CONFIG = {
    "EURUSD.sml": 0.00025,  # 2.5 pips
    "GBPUSD.sml": 0.00030,  # 3.0 pips
    "USDJPY.sml": 0.030,    # 3.0 pips (JPY scale)
    "USDCAD":     0.00030,
    "USDCHF":     0.00030,
    "AUDUSD.sml": 0.00025,
    "NZDUSD":     0.00030,
    "XAUUSD.sml": 0.60,     # 60 cents
    "US30":       5.0,      # 5 points
}

# ==========================================
# 💰 MONEY MANAGEMENT CONFIG
# ==========================================

# 1. Risk % ตาม Style
STYLE_RISK_CONFIG = {
    "sniper":      1.0,   # High-freq → risk standard
    "short_term":  1.5,   # Standard
    "medium_term": 2.0,   # Setup ใหญ่ เข้าน้อย → risk มากขึ้น
    "long_term":   2.0,   # SL ใหญ่ Lot เล็กอยู่แล้วโดย Lot Calc
}

# 2. Partial Close % ตาม Style (Dynamic Harvest)
STYLE_PARTIAL_CLOSE = {
    "sniper":      0.25,  # ออกแค่ 25% ตอน 1:1 → เก็บ Lot ไว้วิ่งต่อผ่าน TP2/TP3
    "short_term":  0.50,  # ออก 50% ตอน 1:1 → Standard
    "medium_term": 0.50,  # ออก 50% ตอน 1:1
    "long_term":   0.33,  # ออกแค่ 33% ตอน 1:1 → เหลือ Lot เยอะยาวนาน
}

# 3. Max Daily Loss = 10x ความเสี่ยงเพดที่สูงสุดในบรรดา Style (คำนวณอัตโนมัติจาก Config ด้านบน)
MAX_DAILY_LOSS_PERCENT = max(STYLE_RISK_CONFIG.values()) * 10  # 2.0% * 10 = 20%

# 4. Correlation Groups (ไม่อนุญาตเปิดพร้อมกันใน Group เดียวกัน)
CORRELATION_GROUPS = [
    ["EURUSD.sml", "GBPUSD.sml", "AUDUSD.sml", "NZDUSD"],   # USD Weakness basket
    ["USDCAD", "USDCHF", "USDJPY.sml"],                       # USD Strength basket
    ["XAUUSD.sml"],                                            # Safe-haven เดี่ยว
]
MAX_CORRELATED_POSITIONS = 2  # เปิดพร้อมกันได้สูงสุด 2 คู่ใน Group เดียว

# 5. Order Cooldown Guard (ป้องกันยิง Order ซ้ำรัวๆ ใน Symbol+Style เดียวกัน)
ORDER_COOLDOWN_SECONDS = {
    "sniper":      60,    # 1 นาที (รอ 1 แท่ง M1)
    "short_term":  300,   # 5 นาที (รอ 1 แท่ง M5)
    "medium_term": 900,   # 15 นาที (รอ 1 แท่ง M15)
    "long_term":   3600,  # 1 ชั่วโมง (รอ 1 แท่ง H1)
}
_last_order_time: dict = {}  # key: "{symbol}_{style}" → unix timestamp

# ==========================================
# 🛡️ DAILY LOSS GUARD
# ==========================================
_daily_loss_cache = {"date": None, "start_balance": None}

def is_daily_loss_exceeded() -> bool:
    """
    เช็คว่าการขาดทุนสะสมในวันนี้เกิน MAX_DAILY_LOSS_PERCENT % ของ Balance ตอนเช้าหรือไม่
    Logic: ใช้ Closed P&L ของวันนี้จาก mt5.history_deals_get()
    Returns: True = หุ้นไม่ได้อีกวันนี้
    """
    acc = mt5.account_info()
    if not acc:
        return False

    today = datetime.now().date()

    # เซ็ต Balance ตอนเช้าใหม่ถ้าวันใหม่
    if _daily_loss_cache["date"] != today:
        _daily_loss_cache["date"] = today
        _daily_loss_cache["start_balance"] = acc.balance
        log_info(f"🌅 New trading day: Start Balance = {acc.balance:.2f}")

    start_balance = _daily_loss_cache["start_balance"]
    if not start_balance:
        return False

    # ดึง Closed P&L ของวันนี้
    from datetime import datetime as dt
    import time as _t
    today_start = dt.combine(today, dt.min.time()).timestamp()
    deals = mt5.history_deals_get(int(today_start), int(_t.time()))
    todays_pnl = sum(d.profit for d in deals if d.profit != 0) if deals else 0.0

    max_loss = start_balance * (MAX_DAILY_LOSS_PERCENT / 100.0)
    if todays_pnl < 0 and abs(todays_pnl) >= max_loss:
        log_error(f"🚫 [DAILY LOSS] Today P&L: {todays_pnl:.2f} | Limit: -{max_loss:.2f} | TRADING HALTED")
        send_error_alert(f"🚫 Daily Loss Limit {MAX_DAILY_LOSS_PERCENT}% hit! Bot halted for today.")
        return True

    return False


def get_correlated_position_count(symbol: str, direction: str) -> int:
    """
    นับจำนวน Position ที่เปิดอยู่ใน Correlation Group เดียวกับ symbol และทิศทางเดียวกัน
    direction: 'BUY' หรือ 'SELL'
    Returns: จำนวน Position ที่ Correlated
    """
    # หา Group ที่ symbol นี้สังกัด
    my_group = None
    for group in CORRELATION_GROUPS:
        if symbol in group:
            my_group = group
            break
    if my_group is None:
        return 0  # ไม่อยู่ใน Group ไหน = ไม่มีการ Correlate

    positions = mt5.positions_get()
    if not positions:
        return 0

    count = 0
    for p in positions:
        if p.symbol not in my_group:
            continue
        pos_dir = "BUY" if p.type == mt5.ORDER_TYPE_BUY else "SELL"
        if pos_dir == direction:
            count += 1
    return count


# ==========================================
# 1. 📐 MATHEMATICAL PA ENGINE & VOLUME EXAMINER
# ==========================================
def get_average_volume(rates, lookback=10):
    if len(rates) < lookback + 1: return 1.0
    vol_sum = sum(r['tick_volume'] for r in rates[-(lookback+1):-1])
    return (vol_sum / lookback) if lookback > 0 and vol_sum > 0 else 1.0

def is_volume_surge(rates, index=-2, multiplier=1.2):
    if len(rates) < 11: return False, 1.0
    avg_vol = get_average_volume(rates, 10)
    current_vol = rates[index]['tick_volume']
    ratio = current_vol / avg_vol
    return ratio >= multiplier, ratio

def is_volume_climax(rates, c1, index=-2, multiplier=2.5):
    is_surge, ratio = is_volume_surge(rates, index, multiplier)
    if not is_surge: return False, ratio
    
    _o, _h, _l, _c = c1['open'], c1['high'], c1['low'], c1['close']
    rng = _h - _l
    if rng == 0: return False, ratio
    body = abs(_c - _o)
    if (body / rng) <= 0.30:
        return True, ratio
    return False, ratio

# --- 1 แท่ง (Pinbar / Marubozu) ---
def math_is_bullish_pinbar(candle):
    _o, _h, _l, _c = candle['open'], candle['high'], candle['low'], candle['close']
    rng = _h - _l
    if rng == 0: return False
    lower_wick = (_o - _l) if _c > _o else (_c - _l)
    return (lower_wick / rng) >= 0.60

def math_is_bearish_pinbar(candle):
    _o, _h, _l, _c = candle['open'], candle['high'], candle['low'], candle['close']
    rng = _h - _l
    if rng == 0: return False
    upper_wick = (_h - _c) if _c > _o else (_h - _o)
    return (upper_wick / rng) >= 0.60

def math_is_bullish_marubozu(candle):
    _o, _h, _l, _c = candle['open'], candle['high'], candle['low'], candle['close']
    if _c <= _o: return False
    rng = _h - _l
    if rng == 0: return False
    body = _c - _o
    return (body / rng) >= 0.85 # เนื้อเทียนกิน 85% ของแท่ง (แทบไม่มีไส้)

def math_is_bearish_marubozu(candle):
    _o, _h, _l, _c = candle['open'], candle['high'], candle['low'], candle['close']
    if _c >= _o: return False
    rng = _h - _l
    if rng == 0: return False
    body = _o - _c
    return (body / rng) >= 0.85

# --- 2 แท่ง (Engulfing / Tweezer / Harami) ---
def math_is_bullish_engulfing(prev, curr):
    if prev['close'] <= prev['open']: # แท่งแรกแดง
        if curr['close'] > curr['open']: # แท่งสองเขียว
            if curr['close'] > prev['high'] and curr['open'] <= prev['close']: return True
    return False

def math_is_bearish_engulfing(prev, curr):
    if prev['close'] >= prev['open']: # แท่งแรกเขียว
        if curr['open'] < curr['close']: # แท่งสองแดง
            if curr['close'] < prev['low'] and curr['open'] >= prev['close']: return True
    return False

def math_is_tweezer_bottom(prev, curr):
    # ปฏิเสธราคาที่จุดต่ำสุดเท่ากันเป๊ะๆ (Tweezer Bottom)
    diff = abs(prev['low'] - curr['low'])
    if diff <= (prev['close'] * 0.0002): # ห่างกันไม่เกินเศษเสี้ยวปิ๊บ
        if curr['close'] > curr['open']: return True # แท่งสองดีดกลับเขียว
    return False

def math_is_tweezer_top(prev, curr):
    diff = abs(prev['high'] - curr['high'])
    if diff <= (prev['close'] * 0.0002): 
        if curr['close'] < curr['open']: return True 
    return False

def math_is_bullish_harami(prev, curr):
    # คนท้องหน้าซื้อ: แท่งแรกแดงยาว แท่งสองเขียวและซ่อนอยู่ในเนื้อแท่งแรกมิดชิด
    if prev['close'] < prev['open'] and curr['close'] > curr['open']:
        if curr['close'] < prev['open'] and curr['open'] > prev['close']:
            return True
    return False

def math_is_bearish_harami(prev, curr):
    if prev['close'] > prev['open'] and curr['close'] < curr['open']:
        if curr['close'] > prev['open'] and curr['open'] < prev['close']:
            return True
    return False

# --- 3 แท่ง (Morning/Evening Star / Three Soldiers/Crows) ---
def math_is_morning_star(c1, c2, c3):
    if c1['close'] < c1['open'] and c3['close'] > c3['open']: # แดง -> โดจิ -> เขียว
        if c2['low'] <= c1['low'] and c2['low'] <= c3['low']: # แท่งตรงกลางกดต่ำสุด
            midpoint_c1 = (c1['open'] + c1['close']) / 2
            if c3['close'] > midpoint_c1: return True # แท่ง 3 ดันกลับเกินครึ่งของแท่ง 1
    return False

def math_is_evening_star(c1, c2, c3):
    if c1['close'] > c1['open'] and c3['close'] < c3['open']: # เขียว -> โดจิ -> แดง
        if c2['high'] >= c1['high'] and c2['high'] >= c3['high']: # แท่งตรงกลางทำยอดดอยสูงสุด
            midpoint_c1 = (c1['open'] + c1['close']) / 2
            if c3['close'] < midpoint_c1: return True # แท่ง 3 ทุบเลยครึ่งนึงของแท่ง 1
    return False

# ==========================================
# 2. 🛡️ RISK MANAGEMENT & UTILITIES
# ==========================================
def get_latest_atr(symbol, tf_name):
    """อ่านค่า ATR_14 ล่าสุดจากไฟล์ indicator CSV"""
    try:
        tf_map = {mt5.TIMEFRAME_M5: "M5", mt5.TIMEFRAME_M15: "M15", mt5.TIMEFRAME_H1: "H1", mt5.TIMEFRAME_H4: "H4"}
        tf_str = tf_map.get(tf_name, "M15")
        ind_file = os.path.join(BASE_DIR, "indicator", f"{symbol}_{tf_str}_indicator.csv")
        if not os.path.exists(ind_file): return None
        import pandas as pd
        df = pd.read_csv(ind_file)
        if 'ATR_14' in df.columns and not df['ATR_14'].empty:
            return float(df['ATR_14'].dropna().iloc[-1])
    except: pass
    return None

# Magic Numbers → ใช้แยกสายงานระยะ
# sniper=99900, short_term=99901, medium_term=99902, long_term=99903
TERM_MAGIC = {"sniper": 99900, "short_term": 99901, "medium_term": 99902, "long_term": 99903}
ALL_MAGICS  = set(TERM_MAGIC.values())

def has_open_position_for_term(symbol, term_name):
    """ตรวจว่าระยะนั้นๆ ของ Symbol นี้มี Position เปิดอยู่แล้วหรือเปล่า (Magic-based)"""
    magic = TERM_MAGIC.get(term_name)
    positions = mt5.positions_get(symbol=symbol)
    if not positions: return False
    return any(p.magic == magic for p in positions)

def get_swing_low(rates, lookback=10):
    """Ranging: หาจุดต่ำสุดย้อนหลัง N แท่ง → ใช้ในคู่ที่กำลัง Sideway"""
    lows = [r['low'] for r in rates[-lookback:]]
    return min(lows)

def get_swing_high(rates, lookback=10):
    """Ranging: หาจุดสูงสุดย้อนหลัง N แท่ง → ใช้ในคู่ที่กำลัง Sideway"""
    highs = [r['high'] for r in rates[-lookback:]]
    return max(highs)

def get_local_swing_low(rates, lookback=5):
    """
    Trending: หา Higher Low ล่าสุด (N แท่งสั้นๆ) → ใช้ในคู่ที่เป็น Trend
    เลือกแท่งที่เป็น Local Low (แท่งที่ Low ต่ำกว่าแท่งผ้ายวล้อมทั้ง  2 ฝั่ง)
    """
    recent = rates[-lookback:]
    for i in range(len(recent) - 2, 0, -1):  # สแกนจากหลังไปหน้า
        if recent[i]['low'] < recent[i-1]['low'] and recent[i]['low'] < recent[i+1]['low']:
            return recent[i]['low']  # เจอ Local Low แบบ Higher Low
    return min(r['low'] for r in recent)  # fallback ถ้าไม่เจอ Pattern

def get_local_swing_high(rates, lookback=5):
    """
    Trending: หา Lower High ล่าสุด (N แท่งสั้นๆ) → ใช้ในคู่ที่เป็น Trend
    """
    recent = rates[-lookback:]
    for i in range(len(recent) - 2, 0, -1):
        if recent[i]['high'] > recent[i-1]['high'] and recent[i]['high'] > recent[i+1]['high']:
            return recent[i]['high']
    return max(r['high'] for r in recent)

def get_market_context(symbol, tf_code):
    """
    อ่าน EMA_20, EMA_50 และ ADX_14 จาก indicator CSV
    คืนค่า: ('UPTREND'|'DOWNTREND'|'RANGING', is_strong_trend:bool)
    """
    try:
        import pandas as pd
        tf_map = {
            mt5.TIMEFRAME_M5: "M5", mt5.TIMEFRAME_M15: "M15", 
            mt5.TIMEFRAME_M30: "M30", mt5.TIMEFRAME_H1: "H1", 
            mt5.TIMEFRAME_H4: "H4", mt5.TIMEFRAME_D1: "D1"
        }
        tf_str = tf_map.get(tf_code, "M15")
        ind_file = os.path.join(BASE_DIR, "indicator", f"{symbol}_{tf_str}_indicator.csv")
        if not os.path.exists(ind_file): return 'RANGING', False
        
        df = pd.read_csv(ind_file).dropna()
        if df.empty: return 'RANGING', False
        
        last = df.iloc[-1]
        ema20  = last.get('EMA_20', None)
        ema50  = last.get('EMA_50', None)
        # ADX มักถูกเก็บเป็นชื่อต่างๆ เช่น ADX_14
        adx_cols = [c for c in df.columns if 'ADX' in c.upper()]
        adx = float(last[adx_cols[0]]) if adx_cols else None
        
        if ema20 is None or ema50 is None: return 'RANGING', False, None, None
        
        is_strong = (adx is not None and adx > 30)  # ADX > 30 = Strong Trend
        
        if float(ema20) > float(ema50):
            return 'UPTREND', is_strong, float(ema20), float(ema50)
        elif float(ema20) < float(ema50):
            return 'DOWNTREND', is_strong, float(ema20), float(ema50)
        else:
            return 'RANGING', False, float(ema20), float(ema50)
    except:
        return 'RANGING', False, None, None

def calculate_dynamic_lot(symbol, sl_price, entry_price, risk_percent=1.0):
    acc = mt5.account_info()
    if not acc: return 0.01
    equity = acc.equity
    risk_money = equity * (risk_percent / 100.0)
    
    sym_info = mt5.symbol_info(symbol)
    if not sym_info: return 0.01
    
    point_size = sym_info.point
    tick_value = sym_info.trade_tick_value
    
    distance_points = abs(entry_price - sl_price) / point_size
    if distance_points <= 0 or tick_value <= 0: return sym_info.volume_min
    
    raw_lot = risk_money / (distance_points * tick_value)
    lot_size = round(raw_lot, 2)
    if lot_size < sym_info.volume_min: lot_size = sym_info.volume_min
    if lot_size > sym_info.volume_max: lot_size = sym_info.volume_max
    return lot_size

def execute_market_order(symbol, order_type, sl_price, tp1_price, risk_percent=1.0, strategy="", magic=99999, details=None):
    # ── GUARD 1: Global Halt (Watchdog) ──
    if is_global_halt():
        log_error(f"⛔ [HALT] Order blocked for {symbol}: Global Halt is active (MT5 data stale)")
        return None

    tick = mt5.symbol_info_tick(symbol)
    if not tick:
        return None

    # ── GUARD 2: Dynamic Spread Filter ──
    current_spread = tick.ask - tick.bid
    max_allowed = MAX_SPREAD_CONFIG.get(symbol, 0.00035)
    if current_spread > max_allowed:
        log_info(f"⛔ [SPREAD] Trade skipped [{symbol}]: spread={current_spread:.5f} > max={max_allowed:.5f}")
        return None

    # ── GUARD 3: Order Cooldown (ป้องกันยิงซ้ำรัวๆ) ──
    style_key = (details or {}).get("style", "short_term").lower()
    cooldown_key = f"{symbol}_{style_key}"
    cooldown_secs = ORDER_COOLDOWN_SECONDS.get(style_key, 300)
    last_time = _last_order_time.get(cooldown_key, 0)
    elapsed = time.time() - last_time
    if elapsed < cooldown_secs:
        remaining = int(cooldown_secs - elapsed)
        log_info(f"⏳ [COOLDOWN] {symbol} {style_key.upper()} blocked — wait {remaining}s more (cooldown={cooldown_secs}s)")
        return None

    entry_price = tick.ask if order_type == mt5.ORDER_TYPE_BUY else tick.bid
    lot_size = calculate_dynamic_lot(symbol, sl_price, entry_price, risk_percent)
    
    # ── GUARD 3: Spread-Adjusted SL (ป้องกัน SL โดนกินทันทีตอน Spread กว้าง) ──
    if order_type == mt5.ORDER_TYPE_BUY:
        adj_sl = round(sl_price - current_spread, 5)
    else:
        adj_sl = round(sl_price + current_spread, 5)
    
    request = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": symbol,
        "volume": lot_size,
        "type": order_type,
        "price": entry_price,
        "sl": adj_sl,
        "tp": tp1_price,
        "deviation": 10,
        "magic": magic,
        "comment": f"AI_{strategy[:20]}",
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": mt5.ORDER_FILLING_FOK,
    }
    result = mt5.order_send(request)
    if result.retcode != mt5.TRADE_RETCODE_DONE:
        request["type_filling"] = mt5.ORDER_FILLING_IOC
        result = mt5.order_send(request)
    if result.retcode != mt5.TRADE_RETCODE_DONE:
        request["type_filling"] = mt5.ORDER_FILLING_RETURN
        result = mt5.order_send(request)
        
    if result.retcode != mt5.TRADE_RETCODE_DONE:
        log_error(f"Order Failed [{symbol}]: {result.comment}")
    else:
        direction = "BUY" if order_type == mt5.ORDER_TYPE_BUY else "SELL"
        print(f"\U0001f3af EXEC_HIT! {direction} {symbol} ({strategy}) | Lot:{lot_size} | Entry:{entry_price:.5f} | SL:{adj_sl:.5f}")
        
        ticket = result.order
        if details is None: details = {}
        
        # แนบข้อมูลสำหรับ Telegram และ Trade Journal
        details["sl_price"] = adj_sl
        details["tp_price"] = tp1_price
        acc = mt5.account_info()
        details["risk_money"] = acc.equity * (risk_percent / 100.0) if acc else 0
        
        phase_tracker[f"{ticket}_meta"] = details
        save_phase_state(phase_tracker)
        
        # ✅ บันทึกเวลาล่าสุดเพื่อ Cooldown Guard (ป้องกันยิงซ้ำรัวๆ)
        _last_order_time[cooldown_key] = time.time()

        # ยิงแจ้งเตือนเข้า Telegram
        if send_new_order_alert:
            # ใช้ thread ยิงเพื่อไม่ให้ถ่วงกระบวนการเทรด
            import threading
            threading.Thread(target=send_new_order_alert, args=(symbol, direction, entry_price, lot_size, details), daemon=True).start()
            
    return result

# ==========================================
# 3. 📈 TRADE MANAGER (SL Trailing + Partial TP)
# ==========================================
# เก็บสถานะว่าแต่ละ ticket ผ่าน Phase 1 ไปแล้วหรือยัง และเซพรันข้ามรอบได้
PHASE_STATE_FILE = os.path.join(BASE_DIR, "dashboard_cache", "phase_state.json")

def load_phase_state():
    if os.path.exists(PHASE_STATE_FILE):
        try:
            with open(PHASE_STATE_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
                new_dict = {}
                for k, v in data.items():
                    if str(k).endswith("_risk"):
                        new_dict[k] = v
                    else:
                        try:
                            new_dict[int(k)] = v
                        except ValueError:
                            new_dict[k] = v
                return new_dict
        except:
            pass
    return {}

def save_phase_state(state):
    try:
        os.makedirs(os.path.dirname(PHASE_STATE_FILE), exist_ok=True)
        with open(PHASE_STATE_FILE + ".tmp", 'w', encoding='utf-8') as f:
            json.dump(state, f)
        os.replace(PHASE_STATE_FILE + ".tmp", PHASE_STATE_FILE)
    except:
        pass

phase_tracker = load_phase_state()  # { ticket_id: "phase_0" | "phase_1" }

def manage_open_positions():
    positions = mt5.positions_get()
    if not positions: return
    
    for pos in positions:
        if pos.magic not in ALL_MAGICS: continue  # ดูแลแค่ออเดอร์ที่ระบบเราสร้าง (99901-99903)
        
        ticket = pos.ticket
        symbol = pos.symbol
        is_buy = pos.type == mt5.ORDER_TYPE_BUY
        entry_price = pos.price_open
        current_sl = pos.sl
        initial_risk = abs(entry_price - current_sl) if ticket not in phase_tracker else phase_tracker.get(f"{ticket}_risk", abs(entry_price - current_sl))
        
        tick = mt5.symbol_info_tick(symbol)
        if not tick: continue
        current_price = tick.bid if is_buy else tick.ask
        
        # อ่าน ATR เพื่อคำนวณขอบเขต Trailing
        tf_map = {"M5": mt5.TIMEFRAME_M5, "M15": mt5.TIMEFRAME_M15, "H1": mt5.TIMEFRAME_H1, "H4": mt5.TIMEFRAME_H4}
        # เดา TF จากชื่อ Comment
        atr = None
        for tf_str, tf_code in tf_map.items():
            atr = get_latest_atr(symbol, tf_code)
            if atr: break
        if not atr: atr = initial_risk  # fallback ใช้ initial risk แทน
        
        current_phase = phase_tracker.get(ticket, "phase_0")
        
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # PHASE 1: ราคาวิ่งถึง 1:1 R/R → Dynamic Partial Close + Break-Even
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        if current_phase == "phase_0":
            profit_pips = (current_price - entry_price) if is_buy else (entry_price - current_price)
            
            if profit_pips >= initial_risk:  # ถึง 1:1 แล้ว
                # ดึง Style จาก Metadata เพื่อเลือก % Dynamic
                meta = phase_tracker.get(f"{ticket}_meta", {})
                pos_style = meta.get("style", "short_term").lower()
                close_ratio = STYLE_PARTIAL_CLOSE.get(pos_style, 0.50)

                # 1. Dynamic Partial Close ตาม Style
                close_vol = round(pos.volume * close_ratio, 2)
                sym_info = mt5.symbol_info(symbol)
                if close_vol >= sym_info.volume_min:
                    close_request = {
                        "action": mt5.TRADE_ACTION_DEAL,
                        "symbol": symbol,
                        "volume": close_vol,
                        "type": mt5.ORDER_TYPE_SELL if is_buy else mt5.ORDER_TYPE_BUY,
                        "position": ticket,
                        "price": current_price,
                        "deviation": 10,
                        "magic": 99999,
                        "comment": "AI_PartialTP1",
                        "type_time": mt5.ORDER_TIME_GTC,
                        "type_filling": mt5.ORDER_FILLING_FOK,
                    }
                    close_res = mt5.order_send(close_request)
                    if close_res.retcode != mt5.TRADE_RETCODE_DONE:
                        close_request["type_filling"] = mt5.ORDER_FILLING_IOC
                        close_res = mt5.order_send(close_request)
                    if close_res.retcode != mt5.TRADE_RETCODE_DONE:
                        close_request["type_filling"] = mt5.ORDER_FILLING_RETURN
                        close_res = mt5.order_send(close_request)
                    
                    if close_res.retcode == mt5.TRADE_RETCODE_DONE:
                        # 📲 Telegram: แจ้งเตือน Partial Close
                        partial_profit = close_vol * abs(current_price - entry_price) * (1 if is_buy else -1)
                        step_desc = f"✂️ ตัดกำไร {int(close_ratio*100)}% เข้ากระเป๋าแล้ว! → ย่ายไม้เหลือเข้า Trailing Stop (Break-Even)"
                        if send_partial_close_alert:
                            import threading
                            threading.Thread(target=send_partial_close_alert, args=(ticket, symbol, partial_profit, step_desc), daemon=True).start()

                # 2. ขยัป SL → Break-Even (Entry Price)
                be_sl = entry_price
                modify_request = {
                    "action": mt5.TRADE_ACTION_SLTP,
                    "position": ticket,
                    "sl": be_sl,
                    "tp": 0.0,  # ยกเลิก TP1 Hard Stop ให้ Trailing จัดการต่อ
                }
                mt5.order_send(modify_request)
                
                # บันทึก Phase + ค่า risk เดิมไว้ใช้คำนวณ Trailing ต่อ
                phase_tracker[ticket] = "phase_1"
                phase_tracker[f"{ticket}_risk"] = initial_risk
                save_phase_state(phase_tracker)
                log_info(f"✂️ Phase 1 | {symbol} #{ticket} | Style={pos_style.upper()} | Partial Close {int(close_ratio*100)}% + SL → Break-Even")
        
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # PHASE 2: ATR-Based Trailing Stop (ขยับตาม ATR)
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        elif current_phase == "phase_1":
            rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M15, 0, 10)
            if not rates or len(rates) < 10: continue
            
            if is_buy:
                swing_low = get_local_swing_low(rates, lookback=5)
                trail_sl = round(swing_low - (0.2 * atr), 5)  # BUY → SL ตามก้น Swing Low ต่ำกว่านิดหน่อย
                if trail_sl > current_sl and trail_sl < current_price:  # Trailing เพิ่มขึ้นเท่านั้น
                    modify_request = {
                        "action": mt5.TRADE_ACTION_SLTP,
                        "position": ticket,
                        "sl": trail_sl,
                        "tp": 0.0,
                    }
                    mt5.order_send(modify_request)
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] 📈 Trail SL UP | {symbol} #{ticket} → SL: {current_sl:.5f} ➜ {trail_sl:.5f}")
            else:
                swing_high = get_local_swing_high(rates, lookback=5)
                trail_sl = round(swing_high + (0.2 * atr), 5)  # SELL → SL ตามยอด Swing High สูงกว่านิดหน่อย
                if trail_sl < current_sl and trail_sl > current_price:  # Trailing ลดลงเท่านั้น
                    modify_request = {
                        "action": mt5.TRADE_ACTION_SLTP,
                        "position": ticket,
                        "sl": trail_sl,
                        "tp": 0.0,
                    }
                    mt5.order_send(modify_request)
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] 📉 Trail SL DOWN | {symbol} #{ticket} → SL: {current_sl:.5f} ➜ {trail_sl:.5f}")
        
        # ล้าง Phase Tracker ถ้าออเดอร์ถูกปิดไปแล้ว (ป้องกัน Memory Leak)
    active_tickets = {p.ticket for p in mt5.positions_get()} if mt5.positions_get() else set()
    stale_keys = [k for k in phase_tracker if isinstance(k, int) and k not in active_tickets]
    changed = False
    for k in stale_keys:
        phase_tracker.pop(k, None)
        phase_tracker.pop(f"{k}_risk", None)
        phase_tracker.pop(f"{k}_meta", None)
        changed = True
    if changed:
        save_phase_state(phase_tracker)

# ==========================================
# 4. 🎯 MASTER STREAMING LOOP (Sniper Engine)
# ==========================================
last_warning_mins = 0

def is_trading_hours(symbol):
    tick = mt5.symbol_info_tick(symbol)
    if not tick: return False
    server_time = datetime.fromtimestamp(tick.time)
    # Friday 21:00 to Monday 01:00 MT5 Time is Weekend Off
    if server_time.weekday() == 4 and server_time.hour >= 21: return False
    if server_time.weekday() == 5: return False
    if server_time.weekday() == 6: return False
    if server_time.weekday() == 0 and server_time.hour < 1: return False
    return True

def log_trade_journal(ticket, symbol, profit_money, term_name, meta=None, open_time=None):
    """บันทึก Trade Journal พร้อมรายละเอียดครบ เพื่อใช้ในการปรับปรุงกลยุทธ์"""
    journal_file = os.path.join(BASE_DIR, "port", "trade_journal.json")
    if meta is None: meta = {}
    try:
        data = []
        if os.path.exists(journal_file):
            with open(journal_file, "r") as f:
                data = json.load(f)

        close_time = datetime.now()
        # คำนวณ hold duration
        hold_duration_str = "N/A"
        if open_time:
            try:
                open_dt = datetime.fromtimestamp(open_time)
                delta = close_time - open_dt
                total_mins = int(delta.total_seconds() // 60)
                h, m = divmod(total_mins, 60)
                hold_duration_str = f"{h}ชม. {m}นาที" if h > 0 else f"{m} นาที"
            except: pass

        # ตัดสินใจว่าไม้นี้ชน TP, SL, หรือ Trailing
        if profit_money > 0:
            close_reason = "Hit TP / Trailing Stop (Win)"
        elif profit_money < 0:
            close_reason = "Hit Stop Loss (Loss)"
        else:
            close_reason = "Break Even"

        entry = {
            "ticket":           ticket,
            "symbol":           symbol,
            "profit":           profit_money,
            "style":            term_name,
            "strategy":         meta.get("strategy", "SMC_AI"),
            "trigger":          meta.get("trigger", "N/A"),
            "reason":           meta.get("reason", "N/A"),
            "key_level":        meta.get("key_level", "N/A"),
            "news_context":     meta.get("news_trend", "N/A"),
            "sl_price":         meta.get("sl_price", "N/A"),
            "tp_price":         meta.get("tp_price", "N/A"),
            "risk_money":       meta.get("risk_money", "N/A"),
            "close_reason":     close_reason,
            "hold_duration":    hold_duration_str,
            "time_closed":      close_time.strftime("%Y-%m-%d %H:%M:%S")
        }
        data.append(entry)
        os.makedirs(os.path.dirname(journal_file), exist_ok=True)
        with open(journal_file, "w") as f:
            json.dump(data[-1000:], f, indent=2, ensure_ascii=False)
    except Exception as e:
        log_error(f"Journal write error: {e}")

def get_zones():
    global last_warning_mins
    zone_file = os.path.join(BASE_DIR, "brain", "trading_zones.json")
    if not os.path.exists(zone_file): return None
    try:
        # Zone Staleness Check
        file_age_mins = int((time.time() - os.path.getmtime(zone_file)) / 60)
        if file_age_mins > 35 and file_age_mins != last_warning_mins:
            print(f"\u26a0\ufe0f Zone data is {file_age_mins} min old. Gemini may be down. (Still using last known zones)")
            last_warning_mins = file_age_mins
        with open(zone_file, "r", encoding="utf-8") as f:
            return json.load(f)
    except: return None

_pullback_last_candle_time = {}

def check_fibo_confluence(rates, current_price, trend_dir, lookback=50):
    if len(rates) < lookback:
        return False
    recent_rates = rates[-lookback:]
    highs = [r['high'] for r in recent_rates]
    lows = [r['low'] for r in recent_rates]
    swing_high = max(highs)
    swing_low = min(lows)
    rng = swing_high - swing_low
    if rng <= 0: return False
    
    if trend_dir == 'UPTREND':
        ratio = (swing_high - current_price) / rng
    else:
        ratio = (current_price - swing_low) / rng
        
    fibo_levels = [0.236, 0.382, 0.500, 0.618, 0.786]
    for fib in fibo_levels:
        if abs(ratio - fib) <= 0.05:
            return True
    return False

def check_ema_pullback_all_symbols(blueprint=None):
    """
    Parallel Strategy 2: EMA Pullback
    ยิงออเดอร์อิสระโดยไม่ต้องรอเขตโซน SMC เสมอไป แต่อิงน้ำหนัก (Confluence) ร่วมด้วย
    """
    if blueprint is None: blueprint = {}
    zones = blueprint.get("zones", {})

    pullback_config = {
        "sniper":      {"trend_tf": mt5.TIMEFRAME_M30, "entry_tf": mt5.TIMEFRAME_M5},
        "short_term":  {"trend_tf": mt5.TIMEFRAME_H1,  "entry_tf": mt5.TIMEFRAME_M15},
        "medium_term": {"trend_tf": mt5.TIMEFRAME_H4,  "entry_tf": mt5.TIMEFRAME_H1},
        "long_term":   {"trend_tf": mt5.TIMEFRAME_D1,  "entry_tf": mt5.TIMEFRAME_H4},
    }
    
    symbols = ["EURUSD.sml", "GBPUSD.sml", "USDJPY.sml", "USDCAD", "USDCHF", "AUDUSD.sml", "NZDUSD", "XAUUSD.sml", "US30"]
    
    for symbol in symbols:
        if not mt5.symbol_select(symbol, True): continue
        if not is_trading_hours(symbol): continue
        tick = mt5.symbol_info_tick(symbol)
        if not tick: continue
        
        for style_name, conf in pullback_config.items():
            cache_key = f"{symbol}_{style_name}_pullback"
            
            # 1. Guards
            if has_open_position_for_term(symbol, style_name): continue
            
            # 2. Check Trend Context (ADX > 30 = is_strong)
            trend_dir, is_strong, ema20, ema50 = get_market_context(symbol, conf["trend_tf"])
            if not is_strong or ema20 is None or ema50 is None: continue
            
            # 3. ตรวจสอบแท่งเทียนใน Entry Timeframe
            rates = mt5.copy_rates_from_pos(symbol, conf["entry_tf"], 0, 50)
            if rates is None or len(rates) < 5: continue
            
            curr_candle_time = rates[-1]['time']
            if _pullback_last_candle_time.get(cache_key) == curr_candle_time:
                continue
                
            c1, c2, c3 = rates[-2], rates[-3], rates[-4]  # c1 = แท่งล่าสุดที่พึ่งปิด
            atr = get_latest_atr(symbol, conf["entry_tf"]) or 0.0010
            
            # ระยะความแม่นยำในการแตะเส้น EMA (Tolerance = 30% ของ ATR)
            tolerance = atr * 0.3
            
            # Factor A: Key Level Confluence
            has_keylevel = False
            plan = zones.get(symbol, {}).get(style_name, {})
            support = plan.get("support", [])
            resistance = plan.get("resistance", [])
            sup_low = min(support) if support else 0
            sup_high = max(support) if support else 0
            res_low = min(resistance) if resistance else 0
            res_high = max(resistance) if resistance else 0
            
            if trend_dir == 'UPTREND' and support:
                if c1['low'] <= (sup_high + atr) and c1['close'] >= (sup_low - atr):
                    has_keylevel = True
            elif trend_dir == 'DOWNTREND' and resistance:
                if c1['high'] >= (res_low - atr) and c1['close'] <= (res_high + atr):
                    has_keylevel = True

            # Factor B: Fibo Confluence
            has_fibo = check_fibo_confluence(rates, c1['close'], trend_dir, lookback=50)
            
            # Factor C: Momentum Surge
            avg_vol = get_average_volume(rates, 10)
            c1_vol = c1['tick_volume']
            is_vol_surge = (c1_vol >= avg_vol * 1.2) if avg_vol > 0 else False
            c1_body = abs(c1['open'] - c1['close'])
            is_impulsive = (c1_body >= atr * 0.8)
            has_momentum = is_vol_surge or is_impulsive

            # ตรวจสอบการย่อตัวเข้าหาเส้น EMA
            if trend_dir == 'UPTREND':
                # ย่อลงมาแตะหรือต่ำกว่า EMA20 แต่ไม่ควรหลุด EMA50 ไกลเกินไป
                if c1['low'] <= (ema20 + tolerance) and c1['close'] > ema50:
                    pa_hit = False
                    if math_is_bullish_pinbar(c1): pa_hit = "BullPinbar"
                    elif math_is_bullish_engulfing(c2, c1): pa_hit = "BullEngulfing"
                    
                    if pa_hit:
                        _pullback_last_candle_time[cache_key] = curr_candle_time
                        
                        is_type_a = has_momentum and (has_keylevel or has_fibo)
                        
                        if is_type_a:
                            sl = round(c1['low'] - (atr * 0.2), 5)
                            if sl >= tick.ask: sl = tick.ask - (atr * 0.5)
                            trade_type = "TYPE A [TIGHT SL]"
                        else:
                            sl = ema50 - (atr * 0.5)
                            if sl >= tick.ask: sl = tick.ask - (atr * 1.0)
                            trade_type = "TYPE B [STD SL]"
                        
                        tp = tick.ask + abs(tick.ask - sl) * 1.5
                        risk = STYLE_RISK_CONFIG.get(style_name, 1.0)
                        magic = TERM_MAGIC.get(style_name, 99901)
                        # Confidence Score (EMA Pullback)
                        pb_score = 50  # base: PA + EMA touch
                        if has_momentum: pb_score += 15
                        if has_keylevel: pb_score += 20
                        if has_fibo:     pb_score += 15
                        pb_score = min(pb_score, 100)
                        
                        # Fibo ratio display
                        fibo_hit_str = "N/A"
                        try:
                            _rc50 = rates[-50:]
                            _h50 = max(r['high'] for r in _rc50)
                            _l50 = min(r['low'] for r in _rc50)
                            _rng = _h50 - _l50
                            if _rng > 0:
                                _ratio = (_h50 - c1['close']) / _rng
                                for _f in [0.236, 0.382, 0.500, 0.618, 0.786]:
                                    if abs(_ratio - _f) <= 0.05:
                                        fibo_hit_str = f"{_f:.3f}"
                                        break
                        except: pass

                        reason_parts = [trade_type]
                        if has_momentum: reason_parts.append("Momentum Surge")
                        if has_keylevel: reason_parts.append("KeyLevel")
                        if has_fibo: reason_parts.append("Fibo")
                        full_reason = " + ".join(reason_parts)
                        
                        details = {
                            "style": style_name,
                            "trigger": f"EMA_Pullback_{pa_hit}",
                            "reason": full_reason,
                            "trade_grade": trade_type,
                            "confidence": pb_score,
                            "ema20": round(ema20, 5),
                            "ema50": round(ema50, 5),
                            "rsi": 0,
                            "atr": round(atr, 6),
                            "vol_ratio": round(c1['tick_volume'] / (avg_vol or 1), 2),
                            "fibo_level": fibo_hit_str,
                            "key_level": "EMA Pullback Zone" if not has_keylevel else plan.get("key_level_type", "AI Zone"),
                            "news_trend": "N/A",
                            "trade_allowance": "N/A",
                            "trend": trend_dir,
                            "zone_tf": "UPTREND",
                            "entry_tf": "EMA20",
                        }
                        
                        print(f"🌟 [EMA Pullback {trade_type}] {symbol} {style_name} | {pa_hit} @ UPTREND EMA20")
                        execute_market_order(symbol, mt5.ORDER_TYPE_BUY, sl, tp, risk, "EMA_Pullback", magic, details)
                        
            elif trend_dir == 'DOWNTREND':
                # เด้งขึ้นมาแตะหรือสูงกว่า EMA20
                if c1['high'] >= (ema20 - tolerance) and c1['close'] < ema50:
                    pa_hit = False
                    if math_is_bearish_pinbar(c1): pa_hit = "BearPinbar"
                    elif math_is_bearish_engulfing(c2, c1): pa_hit = "BearEngulfing"
                    
                    if pa_hit:
                        _pullback_last_candle_time[cache_key] = curr_candle_time
                        
                        is_type_a = has_momentum and (has_keylevel or has_fibo)
                        
                        if is_type_a:
                            sl = round(c1['high'] + (atr * 0.2), 5)
                            if sl <= tick.bid: sl = tick.bid + (atr * 0.5)
                            trade_type = "TYPE A [TIGHT SL]"
                        else:
                            sl = ema50 + (atr * 0.5)
                            if sl <= tick.bid: sl = tick.bid + (atr * 1.0)
                            trade_type = "TYPE B [STD SL]"
                        
                        tp = tick.bid - abs(tick.bid - sl) * 1.5
                        risk = STYLE_RISK_CONFIG.get(style_name, 1.0)
                        magic = TERM_MAGIC.get(style_name, 99901)
                        # Confidence Score (EMA Pullback)
                        pb_score = 50  # base: PA + EMA touch
                        if has_momentum: pb_score += 15
                        if has_keylevel: pb_score += 20
                        if has_fibo:     pb_score += 15
                        pb_score = min(pb_score, 100)
                        
                        # Fibo ratio display
                        fibo_hit_str = "N/A"
                        try:
                            _rc50 = rates[-50:]
                            _h50 = max(r['high'] for r in _rc50)
                            _l50 = min(r['low'] for r in _rc50)
                            _rng = _h50 - _l50
                            if _rng > 0:
                                _ratio = (c1['close'] - _l50) / _rng
                                for _f in [0.236, 0.382, 0.500, 0.618, 0.786]:
                                    if abs(_ratio - _f) <= 0.05:
                                        fibo_hit_str = f"{_f:.3f}"
                                        break
                        except: pass

                        reason_parts = [trade_type]
                        if has_momentum: reason_parts.append("Momentum")
                        if has_keylevel: reason_parts.append("KeyLevel")
                        if has_fibo: reason_parts.append("Fibo")
                        full_reason = " + ".join(reason_parts)
                        
                        details = {
                            "style": style_name,
                            "trigger": f"EMA_Pullback_{pa_hit}",
                            "reason": full_reason,
                            "trade_grade": trade_type,
                            "confidence": pb_score,
                            "ema20": round(ema20, 5),
                            "ema50": round(ema50, 5),
                            "rsi": 0,
                            "atr": round(atr, 6),
                            "vol_ratio": round(c1['tick_volume'] / (avg_vol or 1), 2),
                            "fibo_level": fibo_hit_str,
                            "key_level": "EMA Pullback Zone" if not has_keylevel else plan.get("key_level_type", "AI Zone"),
                            "news_trend": "N/A",
                            "trade_allowance": "N/A",
                            "trend": trend_dir,
                            "zone_tf": "DOWNTREND",
                            "entry_tf": "EMA20",
                        }
                        
                        print(f"🌟 [EMA Pullback {trade_type}] {symbol} {style_name} | {pa_hit} @ DOWNTREND EMA20")
                        execute_market_order(symbol, mt5.ORDER_TYPE_SELL, sl, tp, risk, "EMA_Pullback", magic, details)

def main():
    print("\U0001f52b AI Sniper Engine (stream_executor.py) Online...")
    if not mt5.initialize():
        print("\u274c Failed to connect MT5")
        return
        
    last_candle_open_time = {}
    known_tickets = set()
    absorption_state = {} # format: { symbol_term: { direction: "BUY/SELL", time: timestamp } }
    term_dict = ["sniper", "short_term", "medium_term", "long_term"]
    tf_map_str = {"M1": mt5.TIMEFRAME_M1, "M5": mt5.TIMEFRAME_M5, "M15": mt5.TIMEFRAME_M15, "M30": mt5.TIMEFRAME_M30, "H1": mt5.TIMEFRAME_H1, "H4": mt5.TIMEFRAME_H4}
    
    while True:
        # ── A. บริหาร Position ที่เปิดอยู่ก่อนเสมอ (Trade Manager) ──
        manage_open_positions()
        
        current_active_tickets = {p.ticket for p in mt5.positions_get() if p.magic in ALL_MAGICS} if mt5.positions_get() else set()
        if known_tickets:
            closed_tickets = known_tickets - current_active_tickets
            for tic in closed_tickets:
                deals = mt5.history_deals_get(position=tic)
                if deals:
                    profit = sum(d.profit for d in deals)
                    sym = deals[0].symbol
                    magic = deals[0].magic
                    open_time = deals[0].time  # เวลาเปิดไม้ (Unix Timestamp)
                    term_name = next((k for k, v in TERM_MAGIC.items() if v == magic), "Unknown")
                    meta = phase_tracker.get(f"{tic}_meta", {})

                    # คำนวณ Hold Duration
                    close_time = datetime.now()
                    hold_duration_str = "N/A"
                    try:
                        open_dt = datetime.fromtimestamp(open_time)
                        delta = close_time - open_dt
                        total_mins = int(delta.total_seconds() // 60)
                        h, m = divmod(total_mins, 60)
                        hold_duration_str = f"{h}ชม. {m}นาที" if h > 0 else f"{m} นาที"
                    except: pass

                    # ตัดสินใจเหตุผลการปิด
                    if profit > 0:
                        close_reason = "Hit TP / Trailing Stop (Win)"
                    elif profit < 0:
                        close_reason = "Hit Stop Loss (Loss)"
                    else:
                        close_reason = "Break Even"

                    log_trade_journal(tic, sym, profit, term_name, meta, open_time)

                    if send_close_order_alert:
                        import threading
                        threading.Thread(
                            target=send_close_order_alert,
                            args=(tic, sym, profit, close_reason, hold_duration_str),
                            daemon=True
                        ).start()
        known_tickets = current_active_tickets
        
        blueprint = get_zones()
        if not blueprint:
            time.sleep(2)
            continue
            
        # ── B. เช็ค Global Halt (Watchdog: MT5 Data Stale) ──
        if is_global_halt():
            log_info("⏸️ [MAIN LOOP] Global Halt active — skipping entry scan")
            if _notifier_error_alert:
                import threading
                threading.Thread(target=_notifier_error_alert, args=("SYSTEM HALT", "⏸️ ข้อมูล MT5 ไม่ฝัก — บอทหยุดการเทรดชั่วคราว!"), daemon=True).start()
            time.sleep(5)
            continue

        # ── B2. เช็ค Daily Loss Limit ──
        if is_daily_loss_exceeded():
            log_info("🚫 [DAILY LOSS] Limit exceeded — No new entries today")
            if _notifier_error_alert:
                import threading
                threading.Thread(target=_notifier_error_alert, args=("DAILY LOSS LIMIT", "🚫 ขาดทุนทะลุเพดานวันนี้—บอทหยุดเทรดจนเสร็จวัน!"), daemon=True).start()
            time.sleep(60)  # ตรวจซ้ำทุกนาที
            continue

        # ── C. Parallel Engine (EMA Pullback) ──
        # ทำงานอิสระโดยไม่สนใจว่าจะมี Zone จาก AI หรือไม่
        try:
            check_ema_pullback_all_symbols(blueprint)
        except Exception as e:
            log_error(f"EMA Pullback check error: {e}", exc_info=True)

        # ── D. เช็คปุ่ม News Emergency (AI-driven FREEZE) ──
        news_env = blueprint.get("news_environment", {})
        if news_env.get("fundamental_bias") == "RISK_OFF" and "FREEZE" in news_env.get("trade_allowance", ""):
            log_info(f"🚨 NEWS FREEZE! New entries halted.")
            time.sleep(5)
            continue

        # ── D. Pre-News Blackout (±15 min around High-Impact news) ──
        try:
            from news_brain import check_news_blackout_window
            cal_file = os.path.join(BASE_DIR, "news", "ForexFactory.md")
            if os.path.exists(cal_file):
                with open(cal_file, "r", encoding="utf-8") as _f:
                    cal_text = _f.read()
                if check_news_blackout_window(cal_text, minutes_before=15, minutes_after=15):
                    time.sleep(30)
                    continue
        except Exception as _e:
            log_error(f"Blackout check failed: {_e}")
            
        zones = blueprint.get("zones", {})
        
        for symbol, plans in zones.items():
            if not mt5.symbol_select(symbol, True): continue
            tick = mt5.symbol_info_tick(symbol)
            if not tick: continue
            
            if not is_trading_hours(symbol): continue
            
            # ── C. Duplicate Guard: เช็ค Term-level ไม่ใช่ Symbol-level ──
            # (ย้าย Guard เข้ามาอยู่ IN loop เพื่อให้แต่ละ Term วิ่งอิสระ)
            
            for term_name in term_dict:
                plan = plans.get(term_name)
                if not plan: continue
                
                trigger_tf_str = plan.get("trigger_tf", "M5")
                base_tf_str = plan.get("base_tf", "M15")
                trigger_tf = tf_map_str.get(trigger_tf_str, mt5.TIMEFRAME_M5)
                base_tf = tf_map_str.get(base_tf_str, mt5.TIMEFRAME_M15)
                
                # Term-level Guard: ถ้า Term นี้เปิด Position อยู่แล้ว → ข้ามเฉพาะ Term นี้
                term_magic = TERM_MAGIC[term_name]
                if has_open_position_for_term(symbol, term_name):
                    continue
                
                # ดึงแท่งเทียน 14 แท่ง (10 สำหรับ Swing + 4 สำหรับ PA)
                rates = mt5.copy_rates_from_pos(symbol, trigger_tf, 0, 14)
                if rates is None or len(rates) < 14: continue
                
                curr_candle_time = rates[-1]['time']
                cache_key = f"{symbol}_{term_name}"
                
                if cache_key not in last_candle_open_time:
                    last_candle_open_time[cache_key] = curr_candle_time
                    continue
                    
                if curr_candle_time == last_candle_open_time[cache_key]:
                    continue
                    
                last_candle_open_time[cache_key] = curr_candle_time
                c3, c2, c1 = rates[-4], rates[-3], rates[-2]  # c1 = just closed, c2/c3 = older
                
                sup_zone = plan.get("support", [0, 0])
                res_zone = plan.get("resistance", [0, 0])
                if not sup_zone or not res_zone: continue
                
                sup_high, sup_low = max(sup_zone), min(sup_zone)
                res_high, res_low = max(res_zone), min(res_zone)
                pa_triggers = plan.get("pa_trigger", [])
                
                # ── D. Context-Aware SL ──
                atr      = get_latest_atr(symbol, base_tf)
                context, is_strong, _e20, _e50 = get_market_context(symbol, base_tf)

                # ── Snapshot: Indicator values for Telegram ──
                try:
                    import pandas as _pd_ind
                    tf_map_ind = {mt5.TIMEFRAME_M5: "M5", mt5.TIMEFRAME_M15: "M15", mt5.TIMEFRAME_H1: "H1", mt5.TIMEFRAME_H4: "H4"}
                    ind_str = tf_map_ind.get(base_tf, "M15")
                    ind_file_snap = os.path.join(BASE_DIR, "indicator", f"{symbol}_{ind_str}_indicator.csv")
                    _df_snap = _pd_ind.read_csv(ind_file_snap).dropna().iloc[-1] if os.path.exists(ind_file_snap) else None
                    snap_ema20 = float(_df_snap.get('EMA_20', 0)) if _df_snap is not None else 0
                    snap_ema50 = float(_df_snap.get('EMA_50', 0)) if _df_snap is not None else 0
                    snap_rsi   = float(_df_snap.get('RSI_14', 0)) if _df_snap is not None else 0
                    snap_atr   = float(atr) if atr else 0
                except:
                    snap_ema20 = snap_ema50 = snap_rsi = snap_atr = 0
                
                # ── Confidence Score (SMC) ──
                conf_score = 50  # base: PA + Zone
                if has_vol_conf: conf_score += 15
                if is_strong:    conf_score += 10
                conf_score = min(conf_score, 100)
                
                if is_strong:  # Trending Market: SL แคบ = Local Swing ล่าสุด
                    swing_low  = get_local_swing_low(rates, lookback=5)
                    swing_high = get_local_swing_high(rates, lookback=5)
                    sl_mode    = "Trend-Tight"
                else:          # Ranging Market: SL กว้าง = Swing 10 แท่ง
                    swing_low  = get_swing_low(rates, lookback=10)
                    swing_high = get_swing_high(rates, lookback=10)
                    sl_mode    = "Range-Wide"
                
                # Pure Structure SL - no artificial pips/points buffer
                buy_sl  = round(swing_low, 5)
                sell_sl = round(swing_high, 5)
                
                # ── E. คำนวณ TP1 (1:1 R/R) ──
                buy_risk = abs(tick.ask - buy_sl)
                sell_risk = abs(sell_sl - tick.bid)
                buy_tp1 = round(tick.ask + buy_risk, 5)   # 1:1 TP
                sell_tp1 = round(tick.bid - sell_risk, 5)  # 1:1 TP
                
                trigger_buy, trigger_sell = False, False
                strategy_matched = ""
                
                # Check Momentum Approach (Impulsive Move)
                c1_body = abs(c1['open'] - c1['close'])
                is_impulsive = bool(atr and (c1_body > atr * 1.5))
                
                # ข้อมูล Volume
                avg_vol = get_average_volume(rates, 10)
                curr_vol = c1['tick_volume']
                vol_ratio = (curr_vol / avg_vol) if avg_vol > 0 else 1.0
                has_vol_conf = (vol_ratio >= 1.2)
                vol_str = f"Vol:{vol_ratio:.1f}x"
                
                # ตรวจสอบ Absorption State ก่อนตรวจสอบ PA รอบปกติ
                waiting_abs = absorption_state.get(cache_key)
                if waiting_abs:
                    if waiting_abs["direction"] == "BUY" and c1['close'] > c1['open'] and has_vol_conf:
                        trigger_buy, strategy_matched = True, "Volume Pressure Absorption"
                        absorption_state.pop(cache_key, None)
                    elif waiting_abs["direction"] == "SELL" and c1['close'] < c1['open'] and has_vol_conf:
                        trigger_sell, strategy_matched = True, "Volume Pressure Absorption"
                        absorption_state.pop(cache_key, None)
                
                # ล้างสถานะถ้าเวลาผ่านไปนานเกิน (เช่น 3 แท่งเทียน)
                if waiting_abs and (curr_candle_time - waiting_abs["time"]) > (trigger_tf * 3):
                    absorption_state.pop(cache_key, None)
                    
                # ── ฝั่ง BUY ──
                hit_perfect = (c1['low'] <= sup_high and c1['close'] >= sup_low)
                hit_sweep   = (plan.get("allow_fake_out") and c2['low'] < sup_low and c1['close'] > sup_low)
                hit_miss    = (plan.get("allow_front_run") and c1['low'] > sup_high and c1['low'] <= sup_high * 1.0005)
                
                if hit_perfect or hit_sweep or hit_miss:
                    if "MORNING_STAR"    in pa_triggers and math_is_morning_star(c3, c2, c1):    trigger_buy, strategy_matched = True, "3-Bar MorningStar"
                    elif "BULLISH_ENGULFING" in pa_triggers and math_is_bullish_engulfing(c2, c1): trigger_buy, strategy_matched = True, "2-Bar Engulfing"
                    elif "TWEEZER_BOTTOM"    in pa_triggers and math_is_tweezer_bottom(c2, c1):    trigger_buy, strategy_matched = True, "2-Bar Tweezer"
                    elif "BULLISH_HARAMI"    in pa_triggers and math_is_bullish_harami(c2, c1):    trigger_buy, strategy_matched = True, "2-Bar Harami"
                    elif "PINBAR_REJECTION"  in pa_triggers and math_is_bullish_pinbar(c1):        trigger_buy, strategy_matched = True, "1-Bar Pinbar"
                    elif "MARUBOZU"          in pa_triggers and math_is_bullish_marubozu(c1):      trigger_buy, strategy_matched = True, "1-Bar Marubozu"
                    
                    if trigger_buy and not has_vol_conf:
                        print(f"[{datetime.now().strftime('%H:%M:%S')}] \U0001f6d1 [SKIP BUY] {symbol} {strategy_matched} ล้มเหลวเพราะวอลลุ่มน้อยเกินไป ({vol_str})")
                        trigger_buy, strategy_matched = False, ""
                    elif trigger_buy and is_impulsive:
                        print(f"[{datetime.now().strftime('%H:%M:%S')}] ⚡ [SKIP BUY] {symbol} Impulsive Approach - ตั้งสถานะรอ Volume Absorption!")
                        trigger_buy, strategy_matched = False, ""
                        absorption_state[cache_key] = {"direction": "BUY", "time": curr_candle_time}
                    elif trigger_buy:
                        strategy_matched += f" ({vol_str})"

                    if not trigger_buy:
                        is_climax, c_ratio = is_volume_climax(rates, c1, -2, 2.5)
                        if is_climax:
                            trigger_buy, strategy_matched = True, f"Volume Climax Rejection ({c_ratio:.1f}x)"
                
                if trigger_buy:
                    # ── Correlation Guard ──
                    corr_count = get_correlated_position_count(symbol, "BUY")
                    if corr_count >= MAX_CORRELATED_POSITIONS:
                        log_info(f"🔗 [CORR] BUY {symbol} skipped — {corr_count} correlated BUY positions already open")
                        trigger_buy = False

                if trigger_buy:
                    tag = strategy_matched
                    if hit_sweep: tag += " (FakeoutSweep)"
                    elif hit_miss: tag += " (FrontRun)"
                    tag += f" [{sl_mode}]"
                    details = {
                        "style": term_name.upper(),
                        "trend": context,
                        "news_trend": news_env.get("fundamental_bias", "N/A"),
                        "trade_allowance": news_env.get("trade_allowance", "N/A"),
                        "zone_tf": base_tf_str,
                        "key_level": plan.get("key_level_type", "S/R Zone"),
                        "entry_tf": trigger_tf_str,
                        "trigger": strategy_matched,
                        "risk": f"{sl_mode.upper()} Trailing",
                        "trade_grade": "SMC",
                        "confidence": conf_score,
                        "ema20": round(snap_ema20, 5),
                        "ema50": round(snap_ema50, 5),
                        "rsi": round(snap_rsi, 1),
                        "atr": round(snap_atr, 6),
                        "vol_ratio": round(vol_ratio, 2),
                        "fibo_level": "N/A",
                    }
                    style_risk = STYLE_RISK_CONFIG.get(term_name, 1.0)
                    execute_market_order(symbol, mt5.ORDER_TYPE_BUY, buy_sl, buy_tp1, risk_percent=style_risk, strategy=f"{term_name}_{tag}", magic=term_magic, details=details)
                    
                # ── ฝั่ง SELL ──
                hit_perfect_res = (c1['high'] >= res_low and c1['close'] <= res_high)
                hit_sweep_res   = (plan.get("allow_fake_out") and c2['high'] > res_high and c1['close'] < res_high)
                hit_miss_res    = (plan.get("allow_front_run") and c1['high'] < res_low and c1['high'] >= res_low * 0.9995)
                
                if hit_perfect_res or hit_sweep_res or hit_miss_res:
                    if "EVENING_STAR"     in pa_triggers and math_is_evening_star(c3, c2, c1):    trigger_sell, strategy_matched = True, "3-Bar EveningStar"
                    elif "BEARISH_ENGULFING" in pa_triggers and math_is_bearish_engulfing(c2, c1): trigger_sell, strategy_matched = True, "2-Bar Engulfing"
                    elif "TWEEZER_TOP"       in pa_triggers and math_is_tweezer_top(c2, c1):       trigger_sell, strategy_matched = True, "2-Bar Tweezer"
                    elif "BEARISH_HARAMI"    in pa_triggers and math_is_bearish_harami(c2, c1):    trigger_sell, strategy_matched = True, "2-Bar Harami"
                    elif "PINBAR_REJECTION"  in pa_triggers and math_is_bearish_pinbar(c1):        trigger_sell, strategy_matched = True, "1-Bar Pinbar"
                    elif "MARUBOZU"          in pa_triggers and math_is_bearish_marubozu(c1):      trigger_sell, strategy_matched = True, "1-Bar Marubozu"
                    
                    if trigger_sell and not has_vol_conf:
                        print(f"[{datetime.now().strftime('%H:%M:%S')}] \U0001f6d1 [SKIP SELL] {symbol} {strategy_matched} ล้มเหลวเพราะวอลลุ่มน้อยเกินไป ({vol_str})")
                        trigger_sell, strategy_matched = False, ""
                    elif trigger_sell and is_impulsive:
                        print(f"[{datetime.now().strftime('%H:%M:%S')}] ⚡ [SKIP SELL] {symbol} Impulsive Approach - ตั้งสถานะรอ Volume Absorption!")
                        trigger_sell, strategy_matched = False, ""
                        absorption_state[cache_key] = {"direction": "SELL", "time": curr_candle_time}
                    elif trigger_sell:
                        strategy_matched += f" ({vol_str})"

                    if not trigger_sell:
                        is_climax, c_ratio = is_volume_climax(rates, c1, -2, 2.5)
                        if is_climax:
                            trigger_sell, strategy_matched = True, f"Volume Climax Rejection ({c_ratio:.1f}x)"
                    
                if trigger_sell:
                    # ── Correlation Guard ──
                    corr_count = get_correlated_position_count(symbol, "SELL")
                    if corr_count >= MAX_CORRELATED_POSITIONS:
                        log_info(f"🔗 [CORR] SELL {symbol} skipped — {corr_count} correlated SELL positions already open")
                        trigger_sell = False

                if trigger_sell:
                    tag = strategy_matched
                    if hit_sweep_res: tag += " (FakeoutSweep)"
                    elif hit_miss_res: tag += " (FrontRun)"
                    tag += f" [{sl_mode}]"
                    details = {
                        "style": term_name.upper(),
                        "trend": context,
                        "news_trend": news_env.get("fundamental_bias", "N/A"),
                        "trade_allowance": news_env.get("trade_allowance", "N/A"),
                        "zone_tf": base_tf_str,
                        "key_level": plan.get("key_level_type", "S/R Zone"),
                        "entry_tf": trigger_tf_str,
                        "trigger": strategy_matched,
                        "risk": f"{sl_mode.upper()} Trailing",
                        "trade_grade": "SMC",
                        "confidence": conf_score,
                        "ema20": round(snap_ema20, 5),
                        "ema50": round(snap_ema50, 5),
                        "rsi": round(snap_rsi, 1),
                        "atr": round(snap_atr, 6),
                        "vol_ratio": round(vol_ratio, 2),
                        "fibo_level": "N/A",
                    }
                    style_risk = STYLE_RISK_CONFIG.get(term_name, 1.0)
                    execute_market_order(symbol, mt5.ORDER_TYPE_SELL, sell_sl, sell_tp1, risk_percent=style_risk, strategy=f"{term_name}_{tag}", magic=term_magic, details=details)

        # ── F. Dashboard Exporter ──
        try:
            cache_dir = os.path.join(BASE_DIR, "dashboard_cache")
            os.makedirs(cache_dir, exist_ok=True)
            
            # 1. เช็ค News
            news_freeze = False
            news_env_check = blueprint.get("news_environment", {})
            if news_env_check.get("fundamental_bias") == "RISK_OFF" and "FREEZE" in news_env_check.get("trade_allowance", ""):
                news_freeze = True
                
            dashboard_state = {
                "news_freeze": news_freeze,
                "symbols": {},
                "positions": []
            }
            
            # 2. เก็บ Positions
            open_pos = mt5.positions_get()
            if open_pos:
                for p in open_pos:
                    if p.magic in ALL_MAGICS:
                        dashboard_state["positions"].append({
                            "ticket": p.ticket,
                            "symbol": p.symbol,
                            "type": p.type,
                            "volume": p.volume,
                            "price_open": round(p.price_open, 5),
                            "sl": p.sl,
                            "profit": round(p.profit, 2)
                        })
                        
            # 3. เก็บ Context
            for sym in blueprint.get("zones", {}).keys():
                context, is_strong = get_market_context(sym, mt5.TIMEFRAME_M15)
                atr_val = get_latest_atr(sym, mt5.TIMEFRAME_M15)
                dashboard_state["symbols"][sym] = {
                    "trend": context,
                    "is_strong": is_strong,
                    "atr": atr_val
                }

            # 4. Dump ลงไฟล์ (Atomic write เพื่อป้องกันไฟล์พังเวลาอ่าน)
            cache_file = os.path.join(cache_dir, "engine_state.json")
            tmp_file = cache_file + ".tmp"
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(dashboard_state, f)
            os.replace(tmp_file, cache_file)
        except Exception as e:
            pass # ซ่อน Error ไว้ไม่ให้กวนระบบเทรด

        time.sleep(1)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\U0001f6d1 Engine Shutting Down.")
        mt5.shutdown()


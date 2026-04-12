import MetaTrader5 as mt5
import pandas as pd
import pandas_ta as ta
import numpy as np
import os
import json
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ==========================================
# 1. ตั้งค่าพื้นฐาน (Configurations)
# ==========================================
SYMBOLS = ["EURUSD.sml", "GBPUSD.sml", "USDJPY.sml", "USDCAD", "USDCHF", "AUDUSD.sml", "NZDUSD", "XAUUSD.sml", "US30"]

TIMEFRAMES = {
    "M1":  mt5.TIMEFRAME_M1,
    "M5":  mt5.TIMEFRAME_M5,
    "M15": mt5.TIMEFRAME_M15,
    "M30": mt5.TIMEFRAME_M30,
    "H1":  mt5.TIMEFRAME_H1,
    "H4":  mt5.TIMEFRAME_H4,
    "D1":  mt5.TIMEFRAME_D1
}

# Timeframes ที่ SMC Engine จะคำนวณ (M1/M5 เพิ่ม Noise ไม่คุ้มค่า)
SMC_TIMEFRAMES = ["M15", "M30", "H1", "H4", "D1"]

CANDLES_COUNT = 500

# ==========================================
# 2. 🧠 DETERMINISTIC SMC ENGINE (Phase 1)
#    คำนวณ FVG, BOS, Order Block ด้วยคณิตศาสตร์ล้วนๆ (ไม่ใช้ AI มโน)
# ==========================================

def find_fvg(df: pd.DataFrame) -> pd.DataFrame:
    """
    Fair Value Gap (FVG) Detection — Vectorized Pandas

    Bullish FVG: candle[i-2].high  < candle[i].low   (ช่องว่างขั้นบัน = แวด Support)
    Bearish FVG: candle[i-2].low  > candle[i].high  (ช่องว่างขั้นล่าง = แวด Resistance)

    Returns:
        DataFrame เฉพาะแถวที่มี FVG พร้อม columns:
        fvg_type ('BULL'/'BEAR'), fvg_top, fvg_bottom, fvg_size
    """
    h = df['high']
    l = df['low']

    bull_mask = h.shift(2) < l          # Candle N-2 High ต่ำกว่า Candle N Low
    bear_mask = l.shift(2) > h          # Candle N-2 Low สูงกว่า Candle N High

    results = []
    for i in df.index[bull_mask]:
        fvg_top = float(l[i])
        fvg_bottom = float(h.shift(2)[i])
        
        # 🛡️ Mitigation Check (ลบโซนถ้าโดนทะลุหรือถูกถมเต็มไปแล้ว)
        future_lows = df.loc[i:]['low'].iloc[1:]
        if not future_lows.empty and future_lows.min() <= fvg_bottom:
            continue  # โดนแตะ/ถมแล้ว (Mitigated) -> ข้าม
            
        results.append({
            'time':       i,
            'fvg_type':   'BULL',
            'fvg_top':    fvg_top,
            'fvg_bottom': fvg_bottom,
            'fvg_size':   float(fvg_top - fvg_bottom),
        })
        
    for i in df.index[bear_mask]:
        fvg_top = float(l.shift(2)[i])
        fvg_bottom = float(h[i])
        
        # 🛡️ Mitigation Check
        future_highs = df.loc[i:]['high'].iloc[1:]
        if not future_highs.empty and future_highs.max() >= fvg_top:
            continue  # โดนแตะ/ถมแล้ว (Mitigated) -> ข้าม
            
        results.append({
            'time':       i,
            'fvg_type':   'BEAR',
            'fvg_top':    fvg_top,
            'fvg_bottom': fvg_bottom,
            'fvg_size':   float(fvg_top - fvg_bottom),
        })

    if not results:
        return pd.DataFrame(columns=['time','fvg_type','fvg_top','fvg_bottom','fvg_size'])

    out = pd.DataFrame(results).sort_values('time').reset_index(drop=True)
    # กรองเฉพาะ FVG ที่ยังไม่ถูกเติม (ที่ 50 ฬนล่าสุด)
    return out.tail(50)


def find_bos(df: pd.DataFrame, swing_lookback: int = 5) -> pd.DataFrame:
    """
    True Break of Structure (BOS) Detection

    เงื่อนไข: CANDLE MUST CLOSE ทะลุ Swing High/Low เดิม
    (Wick ทะลุ = ไม่นับ! ต้อง Close จริงๆ)

    Returns:
        DataFrame ของจุด BOS ที่ยืนยันแล้ว พร้อม bos_type ('BULL_BOS'/'BEAR_BOS')
        และ broken_level (ราคา Swing ที่ถูกทำลาย)
    """
    close = df['close'].values
    high  = df['high'].values
    low   = df['low'].values
    idx   = df.index.tolist()
    n     = len(df)

    bos_records = []

    for i in range(swing_lookback, n):
        # หา Swing High/Low จากเทียนที่ผ่านมา (lookback แท่ง ไม่รวมแท่งปัจจุบัน)
        prev_highs = high[i - swing_lookback : i]
        prev_lows  = low[i  - swing_lookback : i]
        swing_high = float(np.max(prev_highs))
        swing_low  = float(np.min(prev_lows))
        current_close = float(close[i])

        # Bullish BOS: Close ทะลุ Swing High
        if current_close > swing_high:
            bos_records.append({
                'time':          idx[i],
                'bos_type':      'BULL_BOS',
                'broken_level':  swing_high,
                'close_price':   current_close,
            })
        # Bearish BOS: Close ทะลุ Swing Low
        elif current_close < swing_low:
            bos_records.append({
                'time':          idx[i],
                'bos_type':      'BEAR_BOS',
                'broken_level':  swing_low,
                'close_price':   current_close,
            })

    if not bos_records:
        return pd.DataFrame(columns=['time','bos_type','broken_level','close_price'])
    return pd.DataFrame(bos_records).tail(30)


def find_order_blocks(df: pd.DataFrame, bos_df: pd.DataFrame, fvg_df: pd.DataFrame) -> pd.DataFrame:
    """
    Order Block (OB) Identification

    เงื่อนไข:
    - OB = แท่งเทียนสีตรงข้าม (สุดท้าย BEFORE BOS) = Last down-candle before Bullish BOS
    - ต้องมี FVG อยู่ใน Move เดียวกัน (วัด window 5 แท่งแรก)
    - Bullish OB = zone [ob_low, ob_high] ที่ราคาควรกลับมา Retest
    - Bearish OB = zone [ob_low, ob_high] ที่ราคาควรกลับมา Retest

    Returns:
        DataFrame ของ Order Blocks ที่ยัง Active
    """
    ob_records = []

    for _, bos_row in bos_df.iterrows():
        bos_time = bos_row['time']
        bos_type = bos_row['bos_type']

        # ดึงแท่งเทียนก่อน BOS (10 แท่ง)
        pre_bos = df[df.index < bos_time].tail(10)
        if pre_bos.empty:
            continue

        if bos_type == 'BULL_BOS':
            # หา Last Down-Candle (close < open) ก่อน BOS
            down_candles = pre_bos[pre_bos['close'] < pre_bos['open']]
            if down_candles.empty:
                continue
            ob_candle = down_candles.iloc[-1]  # last down-candle
            ob_type = 'BULL_OB'
        else:
            # หา Last Up-Candle (close > open) ก่อน BOS
            up_candles = pre_bos[pre_bos['close'] > pre_bos['open']]
            if up_candles.empty:
                continue
            ob_candle = up_candles.iloc[-1]
            ob_type = 'BEAR_OB'

        ob_high = float(ob_candle['high'])
        ob_low  = float(ob_candle['low'])
        ob_time = ob_candle.name

        # 🛡️ Mitigation Check: โดนทดสอบไปแล้วหรือยัง? (ถ้าชนแล้วคือตาย ลบทิ้ง)
        future_df = df.loc[ob_time:].iloc[1:]
        if not future_df.empty:
            if ob_type == 'BULL_OB' and future_df['low'].min() <= ob_high:
                continue  # กราฟย่อลงมาแตะแนวรับ OB นี้ไปแล้ว -> ลบทิ้ง
            elif ob_type == 'BEAR_OB' and future_df['high'].max() >= ob_low:
                continue  # กราฟเด้งขึ้นไปแตะแนวต้าน OB นี้ไปแล้ว -> ลบทิ้ง

        # ตรวจว่ามี FVG ใน Window 5 แท่งหลัง OB หรือไม่ (OB+FVG คือ Institutional Grade)
        window_start = ob_time
        window_end   = bos_time
        if not fvg_df.empty:
            fvg_in_window = fvg_df[
                (fvg_df['time'] >= window_start) &
                (fvg_df['time'] <= window_end)
            ]
            has_fvg = not fvg_in_window.empty
        else:
            has_fvg = False

        ob_records.append({
            'time':         ob_time,
            'bos_time':     bos_time,
            'ob_type':      ob_type,
            'ob_high':      ob_high,
            'ob_low':       ob_low,
            'has_fvg':      has_fvg,
            'quality':      'OB+FVG' if has_fvg else 'OB_ONLY',
        })

    if not ob_records:
        return pd.DataFrame(columns=['time','bos_time','ob_type','ob_high','ob_low','has_fvg','quality'])
    return pd.DataFrame(ob_records).tail(20)


def compute_smc_zones(df: pd.DataFrame, symbol: str, tf_name: str, output_dir: str):
    """
    คำนวณ FVG + BOS + OB แล้วบันทึกลงไฟล์ JSON
    ถูกเรียกใช้ใน main() สำหรับ TF ที่อยู่ใน SMC_TIMEFRAMES
    """
    try:
        fvg_df = find_fvg(df)
        bos_df = find_bos(df, swing_lookback=5)
        ob_df  = find_order_blocks(df, bos_df, fvg_df)

        smc_data = {
            'symbol':    symbol,
            'tf':        tf_name,
            'generated': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'fvg':  fvg_df.to_dict('records'),
            'bos':  bos_df.to_dict('records'),
            'ob':   ob_df.to_dict('records'),
        }

        # แปลง Timestamp เป็น string เพื่อ JSON serialize
        def serialize(obj):
            if hasattr(obj, 'isoformat'): return obj.isoformat()
            if isinstance(obj, float) and (obj != obj): return None  # NaN → null
            return str(obj)

        os.makedirs(output_dir, exist_ok=True)
        out_file = os.path.join(output_dir, f"{symbol}_{tf_name}_smc.json")

        # Atomic write (ป้องกัน Race Condition)
        tmp = out_file + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(smc_data, f, indent=2, ensure_ascii=False, default=serialize)
        os.replace(tmp, out_file)

        print(f"  🎯 SMC [{symbol} {tf_name}] FVG:{len(fvg_df)} | BOS:{len(bos_df)} | OB:{len(ob_df)}")
    except Exception as e:
        print(f"  ⚠️ SMC compute failed [{symbol} {tf_name}]: {e}")

# ==========================================
# 2. ฟังก์ชันดึงข้อมูลพอร์ตฟอลิโอ (Portfolio)
# ==========================================
def extract_portfolio():
    print("⏳ กำลังดึงข้อมูล Portfolio ปัจจุบัน...")
    os.makedirs("port", exist_ok=True)
    
    # 3.1 ข้อมูลบัญชี (Balance, Equity, Margin)
    account_info = mt5.account_info()
    if account_info:
        acc_dict = account_info._asdict()
        # Atomic write
        tmp = "port/account.json.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(acc_dict, f, indent=4)
        os.replace(tmp, "port/account.json")
            
    # 3.2 ออเดอร์ที่ถืออยู่ (Active Positions)
    positions = mt5.positions_get()
    pos_list = [p._asdict() for p in positions] if positions else []
    tmp = "port/positions.json.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(pos_list, f, indent=4)
    os.replace(tmp, "port/positions.json")
        
    # 3.3 ออเดอร์ที่ตั้งรอไว้ (Pending Orders)
    orders = mt5.orders_get()
    ord_list = [o._asdict() for o in orders] if orders else []
    tmp = "port/orders.json.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(ord_list, f, indent=4)
    os.replace(tmp, "port/orders.json")
        
    print(f"✅ อัปเดต Portfolio (Positions: {len(pos_list)}, Pending: {len(ord_list)})")

# ==========================================
# 3. ฟังก์ชันหลัก (Main Execution)
# ==========================================
def main():
    print("🚀 เริ่มระบบ Technical Data + SMC Engine (tech.py)...")
    
    if not mt5.initialize():
        print("❌ เชื่อมต่อ MT5 ไม่สำเร็จ")
        return
        
    print(f"✅ เชื่อมต่อ MT5 สำเร็จ! (บัญชี: {mt5.account_info().login})")
    
    os.makedirs("tech", exist_ok=True)
    os.makedirs("indicator", exist_ok=True)
    os.makedirs("brain/smc", exist_ok=True)  # โฟลเดอร์ใหม่สำหรับ SMC zones
    
    extract_portfolio()
    
    print(f"⏳ กำลังดึงกราฟและคำนวณ Indicator + SMC ({CANDLES_COUNT} แท่งล่าสุด)...")
    
    for symbol in SYMBOLS:
        if not mt5.symbol_select(symbol, True):
            print(f"⚠️ ไม่พบสินทรัพย์: {symbol} (ข้าม)")
            continue
            
        for tf_name, tf_code in TIMEFRAMES.items():
            rates = mt5.copy_rates_from_pos(symbol, tf_code, 0, CANDLES_COUNT)
            if rates is None or len(rates) == 0:
                continue
                
            df = pd.DataFrame(rates)
            df['time'] = pd.to_datetime(df['time'], unit='s')
            df.set_index('time', inplace=True)
            
            # ── บันทึกไฟล์ Tech (OHLCV) — Atomic Write ──
            tech_file = os.path.join("tech", f"{symbol}_{tf_name}_tech.csv")
            tmp_tech  = tech_file + ".tmp"
            df[['open', 'high', 'low', 'close', 'tick_volume']].to_csv(tmp_tech)
            os.replace(tmp_tech, tech_file)
            
            # ── คำนวณ Indicators ──
            ind_df = pd.DataFrame(index=df.index)
            ind_df['close'] = df['close']
            
            try:
                ind_df['EMA_20']  = ta.ema(df['close'], length=20)
                ind_df['EMA_50']  = ta.ema(df['close'], length=50)
                ind_df['EMA_200'] = ta.ema(df['close'], length=200)
                ind_df['RSI_14']  = ta.rsi(df['close'], length=14)
                
                macd = ta.macd(df['close'], fast=12, slow=26, signal=9)
                if macd is not None: ind_df = pd.concat([ind_df, macd], axis=1)
                    
                bbands = ta.bbands(df['close'], length=20, std=2)
                if bbands is not None: ind_df = pd.concat([ind_df, bbands], axis=1)
                    
                ind_df['ATR_14'] = ta.atr(df['high'], df['low'], df['close'], length=14)
                adx = ta.adx(df['high'], df['low'], df['close'], length=14)
                if adx is not None: ind_df = pd.concat([ind_df, adx], axis=1)
                
                # Atomic write Indicator
                ind_file = os.path.join("indicator", f"{symbol}_{tf_name}_indicator.csv")
                tmp_ind  = ind_file + ".tmp"
                ind_df.to_csv(tmp_ind)
                os.replace(tmp_ind, ind_file)
                
                # VPVR
                try:
                    vp = df.groupby(pd.cut(df['close'], bins=20), observed=False)['tick_volume'].sum().reset_index()
                    vp['mean_close'] = vp['close'].apply(lambda x: x.mid)
                    vp = vp[['mean_close', 'tick_volume']].rename(columns={'tick_volume': 'total_volume'})
                    vp_file = os.path.join("indicator", f"{symbol}_{tf_name}_VPVR.csv")
                    tmp_vp  = vp_file + ".tmp"
                    vp.to_csv(tmp_vp, index=False)
                    os.replace(tmp_vp, vp_file)
                except Exception:
                    pass
                    
            except Exception as e:
                print(f"  ❌ Error คำนวณ Indicator ของ {symbol}: {e}")

            # ── คำนวณ SMC Zones เฉพาะ TF ที่คุ้มค่า SMC (M15 ขึ้นไป) ──
            if tf_name in SMC_TIMEFRAMES and len(df) >= 30:
                smc_output_dir = os.path.join(BASE_DIR, "brain", "smc")
                compute_smc_zones(df, symbol, tf_name, smc_output_dir)
                
        print(f"✅ บันทึกล่าสุด: {symbol}")
    
    mt5.shutdown()
    print("🎯 ระบบทำงานเสร็จสมบูรณ์! (Tech + SMC zones saved)")

if __name__ == "__main__":
    main()

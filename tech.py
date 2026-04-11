import MetaTrader5 as mt5
import pandas as pd
import pandas_ta as ta
import os
import json
from datetime import datetime

# ==========================================
# 1. ตั้งค่าพื้นฐาน (Configurations)
# ==========================================
SYMBOLS = ["EURUSD.sml", "GBPUSD.sml", "USDJPY.sml", "USDCAD", "USDCHF", "AUDUSD.sml", "NZDUSD", "XAUUSD.sml", "US30"]

TIMEFRAMES = {
    "M1": mt5.TIMEFRAME_M1,
    "M5": mt5.TIMEFRAME_M5,
    "M15": mt5.TIMEFRAME_M15,
    "M30": mt5.TIMEFRAME_M30,
    "H1": mt5.TIMEFRAME_H1,
    "H4": mt5.TIMEFRAME_H4,
    "D1": mt5.TIMEFRAME_D1
}

CANDLES_COUNT = 500

# ==========================================
# 2. ฟังก์ชันดึงข้อมูลพอร์ตฟอลิโอ (Portfolio)
# ==========================================
def extract_portfolio():
    print("⏳ กำลังดึงข้อมูล Portfolio ปัจจุบัน...")
    os.makedirs("port", exist_ok=True)
    
    # 2.1 ข้อมูลบัญชี (Balance, Equity, Margin)
    account_info = mt5.account_info()
    if account_info:
        acc_dict = account_info._asdict()
        with open("port/account.json", "w", encoding="utf-8") as f:
            json.dump(acc_dict, f, indent=4)
            
    # 2.2 ออเดอร์ที่ถืออยู่ (Active Positions - เช่น Buy/Sell ที่เปิดอยู่)
    positions = mt5.positions_get()
    pos_list = [p._asdict() for p in positions] if positions else []
    with open("port/positions.json", "w", encoding="utf-8") as f:
        json.dump(pos_list, f, indent=4)
        
    # 2.3 ออเดอร์ที่ตั้งรอไว้ (Pending Orders - เช่น Buy Limit)
    orders = mt5.orders_get()
    ord_list = [o._asdict() for o in orders] if orders else []
    with open("port/orders.json", "w", encoding="utf-8") as f:
        json.dump(ord_list, f, indent=4)
        
    print(f"✅ อัปเดต Portfolio ลงโฟลเดอร์ 'port/' เรียบร้อย (Positions: {len(pos_list)}, Pending: {len(ord_list)})")

# ==========================================
# 3. ฟังก์ชันหลัก (Main Execution)
# ==========================================
def main():
    print("🚀 เริ่มระบบ Technical Data (tech.py)...")
    
    # เชื่อมต่อ MT5
    if not mt5.initialize():
        print("❌ เชื่อมต่อ MT5 ไม่สำเร็จ กรุณาเช็คว่าเปิดโปรแกรมอยู่หรือไม่")
        return
        
    print(f"✅ เชื่อมต่อ MT5 สำเร็จ! (บัญชี: {mt5.account_info().login})")
    
    # เตรียมโฟลเดอร์ (ไม่ต้องสร้าง _old แล้ว)
    os.makedirs("tech", exist_ok=True)
    os.makedirs("indicator", exist_ok=True)
    
    # 3.1 อัปเดตข้อมูลพอร์ตการลงทุน
    extract_portfolio()
    
    print(f"⏳ กำลังดึงกราฟและคำนวณ Indicator (รักษา {CANDLES_COUNT} แท่งล่าสุดแบบเขียนทับ)...")
    
    # 3.2 ลูปดึงตามสัญลักษณ์ และเขียนทับเป็นข้อมูลสดเสมอ (Incremental Override)
    for symbol in SYMBOLS:
        if not mt5.symbol_select(symbol, True):
            print(f"⚠️ ไม่พบสินทรัพย์: {symbol} (ข้าม)")
            continue
            
        for tf_name, tf_code in TIMEFRAMES.items():
            # ดึงแท่งจาก MT5 โดยตรง (การดึง 500 แท่งใน MT5 Local ใช้เวลาแค่หลัก Milliseconds)
            # ไม่จำเป็นต้องทำ CSV Append เพื่อต่อไฟล์ เพราะ MT5 ถือ Cache ไว้ในแรมอยู่แล้ว การดึงใหม่ทั้งก้อนและเขียนทับจะเร็วกว่าและเสถียรกว่ามาก
            rates = mt5.copy_rates_from_pos(symbol, tf_code, 0, CANDLES_COUNT)
            if rates is None or len(rates) == 0:
                continue
                
            df = pd.DataFrame(rates)
            df['time'] = pd.to_datetime(df['time'], unit='s')
            df.set_index('time', inplace=True)
            
            # --- บันทึกไฟล์ Tech (ราคาดิบ) ด้วยชื่อคงที่ (ขะถูกเขียนทับด้วยข้อมูลล่าสุดเสมอ) ---
            tech_file = os.path.join("tech", f"{symbol}_{tf_name}_tech.csv")
            df[['open', 'high', 'low', 'close', 'tick_volume']].to_csv(tech_file)
            
            # --- คำนวณรวดเดียว ---
            ind_df = pd.DataFrame(index=df.index)
            ind_df['close'] = df['close']
            
            try:
                ind_df['EMA_20'] = ta.ema(df['close'], length=20)
                ind_df['EMA_50'] = ta.ema(df['close'], length=50)
                ind_df['EMA_200'] = ta.ema(df['close'], length=200)
                ind_df['RSI_14'] = ta.rsi(df['close'], length=14)
                
                macd = ta.macd(df['close'], fast=12, slow=26, signal=9)
                if macd is not None: ind_df = pd.concat([ind_df, macd], axis=1)
                    
                bbands = ta.bbands(df['close'], length=20, std=2)
                if bbands is not None: ind_df = pd.concat([ind_df, bbands], axis=1)
                    
                ind_df['ATR_14'] = ta.atr(df['high'], df['low'], df['close'], length=14)
                adx = ta.adx(df['high'], df['low'], df['close'], length=14)
                if adx is not None: ind_df = pd.concat([ind_df, adx], axis=1)
                
                ind_file = os.path.join("indicator", f"{symbol}_{tf_name}_indicator.csv") # ชื่อคงที่
                ind_df.to_csv(ind_file)
                
                # VPVR
                try:
                    vp = df.groupby(pd.cut(df['close'], bins=20), observed=False)['tick_volume'].sum().reset_index()
                    vp['mean_close'] = vp['close'].apply(lambda x: x.mid)
                    vp = vp[['mean_close', 'tick_volume']].rename(columns={'tick_volume': 'total_volume'})
                    vp_file = os.path.join("indicator", f"{symbol}_{tf_name}_VPVR.csv") # ชื่อคงที่
                    vp.to_csv(vp_file, index=False)
                except Exception:
                    pass
            except Exception as e:
                print(f"  ❌ Error คำนวณของ {symbol}: {e}")
                
        print(f"✅ บันทึกล่าสุด: {symbol}")
    
    mt5.shutdown()
    print("🎯 ระบบทำงานเสร็จสมบูรณ์!")

if __name__ == "__main__":
    main()

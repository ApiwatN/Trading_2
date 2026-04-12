import sys
sys.stdout.reconfigure(encoding='utf-8')
import os
import json
import time
import logging
import threading
import subprocess
import re
from datetime import datetime
import pandas as pd

from bot_utils import (
    log_info, log_error, log_critical,
    atomic_write_json, safe_read_json,
    set_global_halt, is_global_halt,
    send_error_alert
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

def run_script(script_name):
    """รันสคริปต์แบบ Block Thread จนกว่าสคริปต์ย่อยจะทำงานเสร็จ"""
    print(f"[{datetime.now().strftime('%H:%M:%S')}] ⚙️ Executing {script_name}...")
    try:
        if os.name == 'nt':
            subprocess.run(["python", script_name], cwd=BASE_DIR, shell=True)
        else:
            subprocess.run(["python3", script_name], cwd=BASE_DIR)
    except Exception as e:
        print(f"❌ Error running {script_name}: {e}")

def tech_loop():
    """ดึงกราฟและพอร์ตใหม่ทุก 10 นาที"""
    while True:
        try:
            run_script("tech.py")
        except Exception as e:
            log_error("tech_loop crashed", exc_info=True)
            send_error_alert(f"tech_loop error: {e}")
        log_info("⏳ Tech Loop Sleeping for 10 mins...")
        time.sleep(600)

def news_loop():
    """เช็คเวลาข่าว ถงเวลาค่อยยิง News Aggregator + AI Sentiment"""
    while True:
        try:
            next_run_file = os.path.join(BASE_DIR, "news", "next_run.md")
            should_run = False
            if os.path.exists(next_run_file):
                try:
                    with open(next_run_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        next_time = datetime.strptime(data["next_run_time"], "%Y-%m-%d %H:%M:%S")
                        if datetime.now() >= next_time:
                            should_run = True
                except Exception:
                    should_run = True
            else:
                should_run = True

            if should_run:
                run_script("news.py")
                run_script("news_brain.py")
                log_info("✅ News Pipeline Complete. Waiting for next window...")
        except Exception as e:
            log_error("news_loop crashed", exc_info=True)
            send_error_alert(f"news_loop error: {e}")

        time.sleep(60)

def build_zones():
    """
    รวบรวมข้อมูล CSV 500 แท่งเฉพาะ Timeframe โครงสร้าง (M15-D1) 
    พร้อมด้วยพอร์ตและข่าวปัจจุบัน แล้วยิงเข้า Gemini CLI เพื่อคำนวณ MTF Zone 
    """
    print(f"[{datetime.now().strftime('%H:%M:%S')}] 🧠 AI MTF Zone Builder Initiated...")
    
    prompt = """You are an Institutional Forex Trading AI.
Analyze the following Multi-Timeframe (MTF) datasets (M15, M30, H1, H4, D1), News Sentiment, and Portfolio Status.
Generate highly precise trading zones for downstream Python Execution Streams to monitor.

## STRICT EXECUTION RULES:
1. "news_environment": This governs risk absolute. If High-Impact News is hitting soon, enforce strict PA constraints, lower risk, or output a "Do not trade" freeze status.
2. Construct four exact zones: `sniper` (M15 base), `short_term` (M30 base), `medium_term` (H1 base), and `long_term` (D1-H4 base).
3. "pa_trigger": Explicitly map the Entry rules to standard Price Action patterns on trigger timeframes (M1-M5). DO NOT invent your own names. Allowed ENUMS ONLY:
   - For BUY  (support): MORNING_STAR, BULLISH_ENGULFING, TWEEZER_BOTTOM, BULLISH_HARAMI, PINBAR_REJECTION, MARUBOZU
   - For SELL (resistance): EVENING_STAR, BEARISH_ENGULFING, TWEEZER_TOP, BEARISH_HARAMI, PINBAR_REJECTION, MARUBOZU
4. Implement Fake-out and Front-run entry instructions if momentum violates the zone structure but quickly recovers.
5. SL Placement: Calculate dynamic hard stop loss boundaries incorporating typical ATR buffering off the Swing Low/High.
6. **MANDATORY**: DO NOT invent your own support/resistance. You MUST stick strictly to the actual prices provided in "PRE-COMPUTED SMC ZONES". Select the highest quality one and use it as your zone.

"""
    # ── 1. หอบเอา News Bias ──
    news_file = os.path.join(BASE_DIR, "brain", "news.json")
    if os.path.exists(news_file):
        with open(news_file, "r", encoding="utf-8") as f:
            prompt += f"\n## 📰 FUNDAMENTAL BIAS (news.json)\n{f.read()}\n\n"
            
    # ── 2. หอบเอา Portfolio ──
    prompt += "## 💼 CURRENT PORTFOLIO & ORDERS\n"
    for pf in ["account.json", "positions.json", "orders.json"]:
        pf_path = os.path.join(BASE_DIR, "port", pf)
        if os.path.exists(pf_path):
            with open(pf_path, "r", encoding="utf-8") as f:
               prompt += f"### {pf}\n{f.read()}\n"
               
    # ── 3. หอบเอา Technical Structure (DATA COMPRESSION STRATEGY) ──
    # M1, M5 -> 60 bars
    # M15, M30 -> 120 bars
    # H1, H4, D1 -> 250 bars
    target_tfs = ["D1", "H4", "H1", "M30", "M15", "M5", "M1"]
    symbols = ["EURUSD.sml", "GBPUSD.sml", "USDJPY.sml", "USDCAD", "USDCHF", "AUDUSD.sml", "NZDUSD", "XAUUSD.sml", "US30"]
    
    prompt += "\n## 📈 STRUCTURAL CHART DATA (COMPRESSED OHLCV & INDICATORS)\n"
    
    for symbol in symbols:
        has_data = False
        sym_prompt = f"### SYMBOL: {symbol}\n"
        for tf in target_tfs:
            tech_file = os.path.join(BASE_DIR, "tech", f"{symbol}_{tf}_tech.csv")
            ind_file = os.path.join(BASE_DIR, "indicator", f"{symbol}_{tf}_indicator.csv")
            
            if os.path.exists(tech_file) and os.path.exists(ind_file):
                try:
                    df_t = pd.read_csv(tech_file, index_col="time")
                    df_i = pd.read_csv(ind_file, index_col="time")
                    
                    cols_to_keep = [col for col in ['EMA_20','EMA_50','RSI_14','ATR_14'] if col in df_i.columns]
                    merged = df_t[['high', 'low', 'close']].join(df_i[cols_to_keep], how="left").fillna(0)
                    merged = merged.round(5)
                    
                    # Data Compression Logic
                    if tf in ["M1", "M5"]:
                        merged = merged.tail(60)
                    elif tf in ["M15", "M30"]:
                        merged = merged.tail(120)
                    else:
                        merged = merged.tail(250)
                        
                    csv_string = merged.to_csv()
                    sym_prompt += f"==== {tf} MTF DATA (Summary {len(merged)} bars) ====\n{csv_string}\n"
                    has_data = True
                except Exception as e:
                    pass
        if has_data:
            prompt += sym_prompt

    # ── 4. ฉีด SMC Zones (Math-precomputed by tech.py) ──
    # AI จะเห็น FVG/BOS/OB ที่ Math คำนวณได้แล้ว → ทำหน้าที่ "ยืนยัน" ไม่ใช่ "สร้าง" Zones เอง
    smc_dir = os.path.join(BASE_DIR, "brain", "smc")
    if os.path.isdir(smc_dir):
        smc_summary = "\n## 🧠 PRE-COMPUTED SMC ZONES (Deterministic Math — DO NOT OVERRIDE)\n"
        smc_summary += "These FVG/BOS/OB levels were calculated from raw OHLCV data by a deterministic algorithm.\n"
        smc_summary += "Use them as CONFIRMED structural reference points. Your task is to SELECT the most relevant ones based on\n"
        smc_summary += "current market context and construct trade zones around them.\n\n"

        smc_files = sorted([
            f for f in os.listdir(smc_dir)
            if f.endswith("_smc.json")
        ])
        for smc_file in smc_files:
            try:
                with open(os.path.join(smc_dir, smc_file), "r", encoding="utf-8") as f:
                    smc_data = json.load(f)
                sym = smc_data.get("symbol", "")
                tf  = smc_data.get("tf", "")
                obs = smc_data.get("ob", [])
                fvgs = smc_data.get("fvg", [])
                boses = smc_data.get("bos", [])
                if obs or fvgs:
                    smc_summary += f"### {sym} [{tf}]\n"
                    if obs:
                        for ob in obs[-5:]:  # แสดง 5 OB ล่าสุด
                            smc_summary += f"  OB({ob.get('ob_type','?')}) [{ob.get('quality','?')}]: H={ob.get('ob_high'):.5f} L={ob.get('ob_low'):.5f}\n"
                    if fvgs:
                        for fvg in fvgs[-3:]:  # แสดง 3 FVG ล่าสุด
                            smc_summary += f"  FVG({fvg.get('fvg_type','?')}): Top={fvg.get('fvg_top'):.5f} Bot={fvg.get('fvg_bottom'):.5f}\n"
                    if boses:
                        last_bos = boses[-1]
                        smc_summary += f"  Latest BOS: {last_bos.get('bos_type')} @ {last_bos.get('broken_level'):.5f}\n"
                    smc_summary += "\n"
            except Exception:
                pass
        prompt += smc_summary
    # ── 4. สั่งจัดหน้าตาผลลัพธ์ JSON สุดท้าย ──
    prompt += """
## KEY LEVEL DEFINITIONS
Please classify "key_level_type" as one of the following:
1. "OB+FVG": Order Block with Fair Value Gap.
2. "Liquidity Sweep": Sweep of major highs/lows before reversal.
3. "HVN": High Volume Node (if identifiable).
4. "Flip Zone": Broken S/R flipped support to resistance or vice versa.

## Trading Styles Definition
1. "sniper": Trend: H1/M30 | Zone: M30/M15 | Entry: M5/M1
2. "short_term": Trend: H4/H1 | Zone: H1/M30 | Entry: M15/M5
3. "medium_term": Trend: D1/H4 | Zone: H4/H1 | Entry: M30/M15
4. "long_term": Trend: W1/D1 | Zone: D1/H4 | Entry: H1/M30

## OUTPUT FORMAT
Reply with ONLY a valid JSON object matching the following structure exactly (no markdown formatting block). 
Do NOT use freestyle English inside `pa_trigger`. You MUST use one of the ENUMS shown in the example.
{
  "news_environment": { "fundamental_bias": "RISK_OFF", "trade_allowance": "SELL_ONLY" },
  "zones": {
    "XAUUSD.sml": {
      "sniper": {
        "base_tf": "M30",
        "trigger_tf": "M5",
        "key_level_type": "Liquidity Sweep",
        "resistance": [4800.50, 4820.00],
        "support": [4750.60, 4735.00],
        "pa_trigger": ["PINBAR_REJECTION", "BULLISH_ENGULFING", "MARUBOZU", "TWEEZER_BOTTOM", "BULLISH_HARAMI", "MORNING_STAR"],
        "allow_fake_out": true,
        "allow_front_run": false
      },
      "short_term": { ... },
      "medium_term": { ... },
      "long_term": { ... }
    }
  }
}
"""
    prompt_file = os.path.join(BASE_DIR, "brain", "tmp_zone_prompt.txt")
    # Atomic write ป้องกัน stream_executor อ่านไฟล์แหว่ง
    tmp_prompt = prompt_file + ".tmp"
    with open(tmp_prompt, "w", encoding="utf-8") as f:
        f.write(prompt)
    os.replace(tmp_prompt, prompt_file)
        
    GEMINI_CLI = os.path.join(os.path.expandvars("%APPDATA%"), "npm", "gemini.cmd")
    cmd = ["cmd.exe", "/c", GEMINI_CLI]
    
    try:
        # ยิง Piping ส่งข้อมูลทะลวงเข้าไปใน CLI แบบ Native
        with open(prompt_file, "r", encoding="utf-8") as f_in:
            result = subprocess.run(
                cmd, stdin=f_in, capture_output=True, text=True,
                timeout=900, encoding="utf-8", errors="replace", cwd=BASE_DIR
            )
            
        raw = result.stdout.strip() or result.stderr.strip()
        
        # ถอดแยกเฉพาะ JSON ทิ้งตัวหนังสือรอบนอก
        parsed = None
        for pattern in [r'```json\s*(.*?)\s*```', r'```\s*(.*?)\s*```']:
            m = re.search(pattern, raw, re.DOTALL)
            if m:
                try: 
                    parsed = json.loads(m.group(1))
                    break
                except: pass
        if not parsed:
            st, ed = raw.find('{'), raw.rfind('}')
            if st != -1 and ed > st:
                try: parsed = json.loads(raw[st:ed+1])
                except: pass
                
        if parsed:
            output_file = os.path.join(BASE_DIR, "brain", "trading_zones.json")
            # Atomic write ป้องกัน stream_executor อ่านไฟล์แหว่ง
            atomic_write_json(output_file, parsed)
            log_info("✅ [Zones] trading_zones.json updated successfully")
        else:
            log_error(f"Zone JSON parsing failed. Raw output: {raw[:500]}")
    except Exception as e:
        log_error(f"Zone Builder crashed/timeout: {e}", exc_info=True)
        send_error_alert(f"build_zones() crashed: {e}")

def zone_loop():
    """ยิงโครงสร้างไปหาตีกรอบ Zone ใหม่ทันทีตอนเริ่ม แล้ววนทุก 10 นาที"""
    while True:
        try:
            if not is_global_halt():
                build_zones()
            else:
                log_info("⏸️ Zone Loop paused (GLOBAL HALT active)")
        except Exception as e:
            log_error("zone_loop crashed", exc_info=True)
            send_error_alert(f"zone_loop error: {e}")
        log_info("⏳ Zone Builder Sleeping for 10 mins...")
        time.sleep(600)

def telegram_loop():
    """สรุปยอดพอร์ตและ Win Rate แบบภาพรวม ลง Telegram ทุกๆ 1 ชั่วโมง"""
    try:
        from notifier import send_hourly_summary
    except ImportError:
        log_error("Notifier module not found")
        return

    import MetaTrader5 as mt5
    while True:
        try:
            if mt5.initialize():
                send_hourly_summary()
            log_info("📡 Telegram Hourly Summary sent.")
        except Exception as e:
            log_error("telegram_loop crashed", exc_info=True)
        time.sleep(3600)


# ====================================================
# WATCHDOG: ตรวจสุขภาพของ Data Feed จาก MT5
# ====================================================
def watchdog_loop():
    """
    ตรวจ os.path.getmtime() ของ CSV ล่าสุดทุก 5 วินาที
    ถ้าไฟล์เก่าเกิน 35 นาที → ตั้ง GLOBAL HALT ป้องกันออเดอร์ใหม่
    ถ้าไฟล์กลับมาอัปเดต → ยกเลิก Halt อัตโนมัติ
    """
    STALE_THRESHOLD = 35 * 60  # 35 นาที
    tech_dir = os.path.join(BASE_DIR, "tech")

    while True:
        try:
            csv_files = [
                os.path.join(tech_dir, f)
                for f in os.listdir(tech_dir)
                if f.endswith("_tech.csv")
            ] if os.path.isdir(tech_dir) else []

            if csv_files:
                latest_mtime = max(os.path.getmtime(f) for f in csv_files)
                age_seconds = time.time() - latest_mtime

                if age_seconds > STALE_THRESHOLD:
                    if not is_global_halt():
                        msg = f"MT5 data stale ({int(age_seconds/60)} mins). Halting new entries."
                        set_global_halt(True, msg)
                        send_error_alert(f"⚠️ {msg}")
                else:
                    if is_global_halt():
                        set_global_halt(False, "MT5 data feed restored")
        except Exception as e:
            log_error(f"watchdog_loop error: {e}", exc_info=True)

        time.sleep(5)

if __name__ == "__main__":
    t1 = threading.Thread(target=tech_loop, daemon=True)
    t2 = threading.Thread(target=news_loop, daemon=True)
    t3 = threading.Thread(target=zone_loop, daemon=True)
    t4 = threading.Thread(target=telegram_loop, daemon=True)
    t5 = threading.Thread(target=watchdog_loop, daemon=True)  # Watchdog

    t1.start()
    t2.start()
    t3.start()
    t4.start()
    t5.start()

    log_info("🕸️ Master Control Loop Orchestrator Online. Press Ctrl+C to stop.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        log_info("🛑 Stopping Master Loop.")

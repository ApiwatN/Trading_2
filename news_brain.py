#!/usr/bin/env python3
"""
news_brain.py
Unstoppable CLI-Only News Pipeline + Live Web Scraper
(Bypasses Google API Quotas completely)
"""

import os
import json
import subprocess
import re
from datetime import datetime

# === PATHS ===
BASE_DIR  = os.path.dirname(os.path.abspath(__file__))
NEWS_DIR  = os.path.join(BASE_DIR, "news")
BRAIN_DIR = os.path.join(BASE_DIR, "brain")
OUTPUT_FILE = os.path.join(BRAIN_DIR, "news.json")

SYMBOLS = [
    "EURUSD.sml", "GBPUSD.sml", "USDJPY.sml",
    "USDCAD", "USDCHF", "AUDUSD.sml",
    "NZDUSD", "XAUUSD.sml", "US30"
]

FILE_LIMITS = {
    "ForexFactory.md": 50000,    
    "FXStreet.md":    150000,    
    "ForexLive.md":   120000,    
    "Investingcom.md": 70000,    
    "AlphaVantage.md": 70000,    
    "Finnhub.md":       10000,   
}

# ─────────────────────────────────────────────
# 1. LIVE WEB SCRAPER (HUMAN SIMULATOR)
# ─────────────────────────────────────────────
def scrape_calendar_actuals() -> str:
    print("🌐 [SCRAPER] อวตารเป็นมนุษย์แอบเข้าไปดึงตาราง ForexFactory...")
    try:
        import cloudscraper
        from bs4 import BeautifulSoup
    except ImportError:
        print("⚠️ ขาดไลบรารี cloudscraper/bs4! ใช้ไฟล์ .md สำรอง")
        return ""
        
    try:
        scraper = cloudscraper.create_scraper()
        res = scraper.get("https://www.forexfactory.com/calendar?day=today", timeout=20)
        soup = BeautifulSoup(res.text, "html.parser")
        rows = soup.select("tr.calendar__row:not(.calendar__row--day-breaker)")
        
        out = "### 📅 ตารางข่าวเศรษฐกิจวันนี้ (LIVE SCRAPING)\n\n"
        last_time = ""
        count = 0
        
        for r in rows:
            time_el = r.select_one(".calendar__time")
            curr_el = r.select_one(".calendar__currency")
            imp_el = r.select_one(".calendar__impact span")
            event_el = r.select_one(".calendar__event")
            act_el = r.select_one(".calendar__actual")
            for_el = r.select_one(".calendar__forecast")
            prev_el = r.select_one(".calendar__previous")
            
            t = time_el.text.strip() if time_el else ""
            if t: last_time = t
            else: t = last_time
            
            c = curr_el.text.strip() if curr_el else ""
            
            imp = "Low"
            if imp_el:
                cls = imp_el.get("class", [])
                if "icon--ff-impact-red" in cls: imp = "High"
                elif "icon--ff-impact-ora" in cls: imp = "Medium"
                elif "icon--ff-impact-yel" in cls: imp = "Low"
                else: imp = "Holiday"
                
            e = event_el.text.strip() if event_el else ""
            act = act_el.text.replace("\n", "").strip() if act_el else ""
            fc = for_el.text.replace("\n", "").strip() if for_el else ""
            prev = prev_el.text.replace("\n", "").strip() if prev_el else ""
            
            if c and e and (imp == "High" or imp == "Medium"):
                 count += 1
                 out += f"- [{imp}] {t} | {c} | {e} | Forecast: {fc} | Previous: {prev} | **ACTUAL: {act}**\n"
                 
        print(f"✅ ขโมยมาได้ {count} อีเวนต์ที่มีความสำคัญ High/Medium!")
        return out
    except Exception as e:
        print(f"⚠️ การ Scrape ผิดพลาด: {e}")
        return ""

# ─────────────────────────────────────────────
# 2. READ NEWS FILES
# ─────────────────────────────────────────────
def read_news_files() -> dict:
    contents = {}
    for filename, max_chars in FILE_LIMITS.items():
        filepath = os.path.join(NEWS_DIR, filename)
        if os.path.exists(filepath):
            with open(filepath, "r", encoding="utf-8") as f:
                raw = f.read()
            if len(raw) > max_chars:
                contents[filename] = raw[:max_chars] + f"\n...[truncated {len(raw)-max_chars} chars]"
            else:
                contents[filename] = raw
        else:
            contents[filename] = "(file not found)"
    return contents

# ─────────────────────────────────────────────
# 3. BUILD AI PROMPT
# ─────────────────────────────────────────────
def build_sentiment_prompt(news: dict) -> str:
    today      = datetime.now().strftime("%Y-%m-%d")
    symbols_str = ", ".join(SYMBOLS)

    json_schema = r"""{
  "meta": {
    "generated_at": "ISO_TIMESTAMP",
    "data_version": "2.0",
    "reliability_index": 0.95,
    "active_session": "Asian/Pre-European"
  },
  "market_regime_analysis": {
    "current_regime": "Risk-Off",
    "volatility_outlook": "Extreme",
    "primary_driver": "US Inflation / Middle East Escalation",
    "intermarket_correlations": {
      "dxy_vs_gold": -0.85,
      "dxy_vs_us10y": 0.92,
      "sp500_vs_jpy": 0.75
    }
  },
  "macro_indicators_realtime": {
    "bond_market": {
      "us_10y_yield": { "value": "4.42%", "change_24h": "+0.05%", "trend": "Bullish" },
      "yield_curve_status": "Inverted"
    },
    "commodities": {
      "wti_crude": { "price": 86.50, "change": "+1.2%", "impact_on_cad": "Bullish" },
      "copper": { "price": 4.12, "change": "-0.5%", "impact_on_aud": "Bearish" }
    }
  },
  "central_bank_pulse": {
    "fed": {
      "next_meeting": "2026-05-02",
      "rate_hike_prob": "15%",
      "rate_pause_prob": "85%",
      "sentiment": "Hawkish-Hold",
      "speakers_today": [
        {
          "name": "John Williams",
          "position": "NY Fed President",
          "time_thai": "22:00",
          "significance": "High",
          "expected_stance": "Hawkish"
        }
      ]
    },
    "market_expectations": {
      "whisper_number_cpi": "3.5%",
      "priced_in_move": "65 pips"
    }
  },
  "economic_calendar_advanced": [
    {
      "event": "Event Name m/m",
      "currency": "USD",
      "priority": "Critical",
      "forecast": "1.0%",
      "previous": "0.3%",
      "actual": "0.4%",
      "surprise": "beat/miss/inline",
      "historical_context": {
        "3_month_avg": "derived trend",
        "trend": "Rising/Falling/Stable",
        "last_reaction": "implied narrative"
      },
      "scenarios": {
        "bullish_case": "> 0.4%",
        "bearish_case": "< 0.2%",
        "goldilocks_case": "0.3%"
      }
    }
  ],
  "geopolitical_monitor": {
    "risk_level": 8,
    "active_conflicts": [
      {
        "zone": "Middle East",
        "status": "Escalating",
        "safe_haven_flow": "Strong",
        "affected_assets": ["XAUUSD.sml", "USDJPY.sml"]
      }
    ],
    "breaking_news_urgency": "High"
  },
  "sentiment_liquidity": {
    "retail_sentiment": {
      "EURUSD.sml": { "long_pct": 65, "short_pct": 35, "signal": "Contrarian Sell" },
      "XAUUSD.sml": { "long_pct": 42, "short_pct": 58, "signal": "Contrarian Buy" }
    },
    "liquidity_gaps": {
      "description": "Thin liquidity expected 5 mins before/after CPI",
      "slippage_risk": "High"
    }
  },
  "technical_confluence_overlay": {
    "XAUUSD.sml": {
      "daily_bias": "Bullish",
      "key_levels": {
        "resistance": [2350, 2375],
        "support": [2320, 2305],
        "pivot": 2335
      },
      "atr_14": "25.5"
    }
  },
  "symbols": {
    "EURUSD.sml": {
      "sentiment": "bearish",
      "sentiment_score": -0.4,
      "trade_bias": "sell",
      "confidence": "medium",
      "news_summary": "1 sentence.",
      "expected_range": { "support": "1.0500", "resistance": "1.0600" }
    },
    "GBPUSD.sml": {},
    "USDJPY.sml": {},
    "USDCAD":     {},
    "USDCHF":     {},
    "AUDUSD.sml": {},
    "NZDUSD":     {},
    "XAUUSD.sml": {},
    "US30":       {}
  }
}"""

    prompt = f"""You are a professional Forex market analyst AI.
TODAY'S DATE: {today} | SYMBOLS TO ANALYZE: {symbols_str}

## ⚠️ STRICT GROUNDING RULES
- 📅 For "economic_calendar_advanced", ONLY use the 'LIVE FOREX FACTORY CALENDAR' below.
- If the LIVE calendar says "ACTUAL: " (empty), you MUST set `"actual": null` and `"surprise": null`. 
- Only label surprise as "beat" or "miss" if the ACTUAL number is explicitly provided and differs from Forecast.

## OUTPUT FORMAT
Reply with ONLY a valid JSON object matching this schema exactly without markdown wrapping.
{json_schema}

## LIVE FOREX FACTORY CALENDAR (WITH RECENT ACTUALS)
{news.get('ForexFactory.md','')}

## NEWS CONTENT
### [FXSTREET]
{news.get('FXStreet.md','')}
### [FOREXLIVE]
{news.get('ForexLive.md','')}
### [INVESTING]
{news.get('Investingcom.md','')}
### [ALPHA VANTAGE]
{news.get('AlphaVantage.md','')}
"""
    return prompt

# ─────────────────────────────────────────────
# 4. JSON EXTRACTION
# ─────────────────────────────────────────────
def extract_json(text: str) -> dict | None:
    try: return json.loads(text.strip())
    except Exception: pass
    for pattern in [r'```json\s*(.*?)\s*```', r'```\s*(.*?)\s*```']:
        m = re.search(pattern, text, re.DOTALL)
        if m:
            try: return json.loads(m.group(1))
            except: pass
    st = text.find('{')
    ed = text.rfind('}')
    if st != -1 and ed != -1 and ed > st:
        try: return json.loads(text[st:ed+1])
        except: pass
    return None

# ─────────────────────────────────────────────
# 4.5. SEMANTIC NEWS DEDUPLICATION (Phase 3)
#      ใช้ Event Tag + Numeric Divergence แทน String Similarity
# ─────────────────────────────────────────────

# Event Tag definitions — จับ keyword ใน headline แล้ว canonicalize
EVENT_TAGS = {
    "CPI":       ["cpi", "consumer price", "inflation", "core inflation"],
    "NFP":       ["nfp", "non-farm", "payroll", "employment change"],
    "FOMC":      ["fomc", "fed rate", "federal reserve", "interest rate decision", "powell"],
    "GDP":       ["gdp", "gross domestic product"],
    "PMI":       ["pmi", "purchasing managers"],
    "RETAIL":    ["retail sales"],
    "JOBS":      ["jobless", "unemployment", "initial claims"],
    "ISM":       ["ism", "services index"],
    "PPI":       ["ppi", "producer price"],
    "TRADE":     ["trade balance", "current account"],
}

def extract_event_tag(headline: str) -> str | None:
    """
    ระบุ Event Tag ของ headline เช่น 'CPI', 'NFP', 'FOMC'
    คืนค่า None ถ้าไม่มี Tag ที่ตรงกัน
    """
    hl = headline.lower()
    for tag, keywords in EVENT_TAGS.items():
        for kw in keywords:
            if kw in hl:
                return tag
    return None

def extract_numeric_value(text: str) -> float | None:
    """
    ดึงตัวเลขเศรษฐกิจสำคัญออกมาจาก Headline
    เช่น '+0.3%', '-0.1', '2.5%' → float
    """
    m = re.search(r'([+-]?\d+\.?\d*)\s*%', text)
    if m:
        return float(m.group(1))
    return None

def deduplicate_news(contents: dict) -> dict:
    """
    Semantic Deduplication ด้วย Event Tag + Numeric Divergence Guard
    
    Logic:
    1. ถ้า headline มี Event Tag เดียวกัน (เช่น CPI) → เก็บแค่ 1 รายการ
    2. ถ้าตัวเลขขัดแย้งกัน (เช่น +0.1 vs -0.1) → mark ว่า CONFLICTING
    3. Headline ที่สั้นเกิน (<15 chars) และไม่มี Tag → ตัดทิ้ง Noise
    """
    import difflib
    print("🧹 [DEDUPLICATE] Semantic dedup via Event Tag + Numeric Guard...")
    
    event_seen: dict[str, tuple[str, float | None]] = {}  # tag → (headline, value)
    conflicting_tags: set[str] = set()
    merged_lines = []  # used for non-event fallback dedup

    def is_string_dup(line: str) -> bool:
        for past in merged_lines[-150:]:
            if len(past) > 15 and difflib.SequenceMatcher(None, line, past).ratio() > 0.80:
                return True
        return False

    for source, text in contents.items():
        if source == "ForexFactory.md":
            continue  # calendar actuals — อย่าแตะ

        lines = text.split('\n')
        new_text = []
        for line in lines:
            line_str = line.strip()
            if len(line_str) < 15:
                new_text.append(line)
                continue

            tag = extract_event_tag(line_str)

            if tag:
                val = extract_numeric_value(line_str)
                if tag not in event_seen:
                    # บันทึก event นี้เป็นครั้งแรก
                    event_seen[tag] = (line_str, val)
                    new_text.append(line)
                else:
                    _, prev_val = event_seen[tag]
                    if prev_val is not None and val is not None:
                        # Numeric Divergence Guard
                        if (prev_val > 0 and val < 0) or (prev_val < 0 and val > 0):
                            conflicting_tags.add(tag)
                            print(f"  ⚠️ [CONFLICT] {tag}: {prev_val} vs {val} — marked NEUTRAL")
                    # ไม่เพิ่ม duplicate event เข้า prompt
            else:
                # ไม่มี Event Tag → fallback ใช้ String Similarity
                if not is_string_dup(line_str):
                    merged_lines.append(line_str)
                    new_text.append(line)

        contents[source] = '\n'.join(new_text)

    # ฝัง Conflict warnings กลับเข้า content เพื่อให้ AI รู้
    if conflicting_tags:
        conflict_note = "\n".join(
            f"⚠️ CONFLICTING DATA DETECTED FOR EVENT: {tag} — TREAT AS NEUTRAL"
            for tag in conflicting_tags
        )
        contents["_conflict_warnings"] = conflict_note
        print(f"  📋 Conflict notes injected for: {conflicting_tags}")

    return contents


# ─────────────────────────────────────────────
# 4.6. PRE-NEWS BLACKOUT WINDOW (Phase 3)
#      บล็อกออเดอร์ 15 นาทีก่อนและหลังข่าวแดง
# ─────────────────────────────────────────────
def check_news_blackout_window(calendar_text: str,
                                minutes_before: int = 15,
                                minutes_after: int = 15) -> bool:
    """
    อ่าน ForexFactory Calendar text ที่ scrape มาแล้ว
    ถ้าเวลาปัจจุบันอยู่ใน window ±X นาที ของข่าว High Impact (Red) →  return True

    Args:
        calendar_text: string output จาก scrape_calendar_actuals()
        minutes_before: นาทีก่อนข่าว ที่จะ Blackout
        minutes_after:  นาทีหลังข่าว ที่จะ Blackout

    Returns:
        True = ห้ามเข้าเทรด, False = ปลอดภัยเข้าเทรดได้
    """
    now = datetime.now()
    
    # Pattern: จับ lines ที่มี [High] หรือ [RED] อยู่
    # ForexFactory format: "08:30 | USD | CPI m/m | High | ..."
    high_impact_pattern = re.compile(
        r'(\d{1,2}:\d{2})\s*[|–-]\s*\w+\s*[|–-]\s*.*?High',
        re.IGNORECASE
    )
    
    for match in high_impact_pattern.finditer(calendar_text):
        time_str = match.group(1)
        try:
            news_time = datetime.strptime(
                f"{now.strftime('%Y-%m-%d')} {time_str}", "%Y-%m-%d %H:%M"
            )
            diff_minutes = (now - news_time).total_seconds() / 60
            # อยู่ใน window [-(before), +(after)]
            if -minutes_before <= diff_minutes <= minutes_after:
                print(f"🚫 [BLACKOUT] High-impact news at {time_str} — blocking trades!")
                return True
        except ValueError:
            continue
    
    return False

# ─────────────────────────────────────────────
# 5. CLI PIPELINE
# ─────────────────────────────────────────────
def main():
    os.makedirs(BRAIN_DIR, exist_ok=True)
    news = read_news_files()
    news = deduplicate_news(news)
    
    # ── Inject Live Scraped Data ──
    live_cal = scrape_calendar_actuals()
    if live_cal:
        news["ForexFactory.md"] = live_cal
        
    prompt = build_sentiment_prompt(news)
    print("🤖 [CLI] กำลังรัน Sentiment แบบควบรวม (Auto โควต้า 15RPM ของ Gemini 3.1)...")
    
    GEMINI_CLI = os.path.join(os.path.expandvars("%APPDATA%"), "npm", "gemini.cmd")
    prompt_file = os.path.join(BRAIN_DIR, "tmp_prompt_cli.txt")
    with open(prompt_file, "w", encoding="utf-8") as f:
        f.write(prompt)

    import platform
    if platform.system() == "Windows":
        cmd = ["cmd.exe", "/c", GEMINI_CLI]
    else:
        cmd = ["gemini"]

    try:
        with open(prompt_file, "r", encoding="utf-8") as f_in:
            result = subprocess.run(
                cmd, stdin=f_in, capture_output=True, text=True,
                timeout=300, encoding="utf-8", errors="replace", cwd=BASE_DIR
            )
            
        raw = result.stdout.strip()
        if not raw: raw = result.stderr.strip()
        
        parsed = extract_json(raw)
        if parsed:
            print("✅ วิเคราะห์สำเร็จ! 100% Free architecture ใช้งานได้จริง")
            with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
                json.dump(parsed, f, indent=2, ensure_ascii=False)
            print(f"💾 บันทึก: {OUTPUT_FILE}")
            
            # Print Calendar snippet for verification
            cals = parsed.get("economic_calendar_advanced", [])
            for c in cals:
                print(f"  👉 [Event] {c.get('event')} | Actual: {c.get('actual')} | Surprise: {c.get('surprise')}")

        else:
            print("❌ ไม่สามารถแยก JSON ได้ โปรดเช็ค", prompt_file)
            print("Raw Response:", raw[:500])
    except Exception as e:
        print(f"❌ [CLI] พัง: {e}")

if __name__ == "__main__":
    main()

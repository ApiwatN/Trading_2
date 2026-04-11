import os
import json
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

app = FastAPI(title="Sniper Engine Dashboard")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(BASE_DIR)
CACHE_DIR = os.path.join(PROJECT_ROOT, "dashboard_cache")

# สร้างโฟลเดอร์ Cache ถ้ายังไม่มี
os.makedirs(CACHE_DIR, exist_ok=True)

# Mounts
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))

@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")

from pydantic import BaseModel

class LogMsg(BaseModel):
    error: str

@app.post("/api/log_error")
async def log_error(msg: LogMsg):
    print("\n\n" + "="*50)
    print("🔥 FRONTEND JS ERROR 🔥")
    print(msg.error)
    print("="*50 + "\n\n")
    return {"status": "ok"}


@app.get("/api/data")
async def get_data():
    """
    อ่านข้อมูลจากไฟล์ JSON ที่เกิดจากการ Dump ของ stream_executor.py
    """
    data = {"status": "waiting_for_engine", "state": {}}
    cache_file = os.path.join(CACHE_DIR, "engine_state.json")
    
    if os.path.exists(cache_file):
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                content = f.read()
                if content.strip():
                    data["state"] = json.loads(content)
                    data["status"] = "live"
        except Exception as e:
            data["status"] = f"error_reading_cache: {str(e)}"
            
    return data

@app.get("/api/zones")
async def get_zones():
    zone_file = os.path.join(PROJECT_ROOT, "brain", "trading_zones.json")
    if os.path.exists(zone_file):
        try:
            with open(zone_file, "r", encoding="utf-8") as f:
                return json.load(f).get("zones", {})
        except Exception: pass
    return {}


import MetaTrader5 as mt5

@app.get("/api/chart/{symbol}")
def get_chart_data(symbol: str, tf: str = "15"):
    if not mt5.initialize():
        return [{"error": f"MT5 Init Fail: {mt5.last_error()}"}]
    
    mt5.symbol_select(symbol, True)
    
    tf_map = {"5": mt5.TIMEFRAME_M5, "15": mt5.TIMEFRAME_M15, "60": mt5.TIMEFRAME_H1}
    frame = tf_map.get(tf, mt5.TIMEFRAME_M15)
    
    rates = mt5.copy_rates_from_pos(symbol, frame, 0, 100)
    if rates is None or len(rates) == 0:
        err = mt5.last_error()
        return [{"error": f"MT5 Copy Rates Fail ({symbol}): {err}"}]
        
    import math
    res = []
    seen = set()
    
    # บังคับเรียงตามเวลาและกรองข้อมูลซ้ำ/เสีย
    rates_sorted = sorted(rates, key=lambda x: x['time'])
    for r in rates_sorted:
        t = int(r['time'])
        if t in seen: continue
        
        o, h, l, c = float(r['open']), float(r['high']), float(r['low']), float(r['close'])
        if math.isnan(o) or math.isnan(h) or math.isnan(l) or math.isnan(c):
            continue
            
        seen.add(t)
        res.append({
            "time": t,
            "open": o,
            "high": h,
            "low": l,
            "close": c
        })
        
    # print(f"Sent {len(res)} candles for {symbol}")
    return res


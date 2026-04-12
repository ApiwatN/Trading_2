"""
bot_utils.py
ชุดเครื่องมือกลางสำหรับ SMC Hybrid AI Trading Bot
- Atomic File I/O with FileLock (ป้องกัน Race Condition ระหว่าง MT5 และ Python)
- Structured Logging (แทน print ใน Production)
- Telegram Error Alerting
"""
import os
import json
import logging
import time
import threading
from datetime import datetime

# ========================
# 1. Setup Logging
# ========================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(BASE_DIR, "bot.log")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler()  # ยังคง print ออก terminal ด้วย
    ]
)
logger = logging.getLogger("SMCBot")

def log_info(msg: str):
    logger.info(msg)

def log_error(msg: str, exc_info=False):
    logger.error(msg, exc_info=exc_info)

def log_critical(msg: str):
    logger.critical(msg)

# ========================
# 2. Atomic File Writer
#    เขียนลง .tmp ก่อน แล้วค่อย os.replace() ทีเดียว
#    ป้องกัน Python อ่านไฟล์แหว่งขณะที่ MT5 กำลังเขียนทับ
# ========================
def atomic_write_json(filepath: str, data: dict | list, indent: int = 2):
    """
    เขียน JSON ลงไฟล์แบบ Atomic (Thread-safe)
    ใช้แทน with open(..., 'w') ทุกที่ที่ต้องการความปลอดภัย
    """
    try:
        from filelock import FileLock, Timeout
        tmp_path = filepath + ".tmp"
        lock_path = filepath + ".lock"
        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        with FileLock(lock_path, timeout=3):
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=indent, ensure_ascii=False)
            os.replace(tmp_path, filepath)  # Atomic swap: ไม่มีช่วงที่ไฟล์หายหรือแหว่ง
    except Exception as e:
        log_error(f"atomic_write_json failed [{filepath}]: {e}", exc_info=True)


def safe_read_json(filepath: str) -> dict | list | None:
    """
    อ่าน JSON ไฟล์แบบ Thread-safe พร้อม FileLock
    คืนค่า None ถ้าไฟล์ไม่มีหรืออ่านไม่ได้
    """
    if not os.path.exists(filepath):
        return None
    try:
        from filelock import FileLock, Timeout
        lock_path = filepath + ".lock"
        with FileLock(lock_path, timeout=2):
            with open(filepath, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception as e:
        log_error(f"safe_read_json failed [{filepath}]: {e}", exc_info=True)
        return None


# ========================
# 3. Retry Decorator
#    ครอบฟังก์ชันที่อาจ fail เพื่อ Retry อัตโนมัติ
# ========================
def with_retry(fn, retries=3, delay=2, label=""):
    """
    รัน fn() ซ้ำสูงสุด `retries` ครั้งถ้าเกิด Exception
    """
    for attempt in range(1, retries + 1):
        try:
            return fn()
        except Exception as e:
            log_error(f"[Retry {attempt}/{retries}] {label}: {e}", exc_info=True)
            if attempt < retries:
                time.sleep(delay)
    return None


# ========================
# 4. Global Halt Flag (Watchdog ใช้งาน)
# ========================
_halt_lock = threading.Lock()
_global_halt = False

def set_global_halt(value: bool, reason: str = ""):
    global _global_halt
    with _halt_lock:
        if value != _global_halt:
            _global_halt = value
            if value:
                log_critical(f"🚨 GLOBAL HALT SET: {reason}")
            else:
                log_info(f"✅ GLOBAL HALT CLEARED: {reason}")

def is_global_halt() -> bool:
    with _halt_lock:
        return _global_halt


# ========================
# 5. Telegram Error Alert
# ========================
def send_error_alert(message: str):
    """
    ส่งข้อความแจ้งเตือน Error เข้า Telegram
    ถ้า notifier import ไม่ได้ จะ log แทน
    """
    try:
        from notifier import send_message
        import threading
        threading.Thread(
            target=send_message,
            args=(f"🆘 <b>[BOT ERROR]</b>\n<pre>{message[:3000]}</pre>",),
            daemon=True
        ).start()
    except Exception as e:
        log_error(f"send_error_alert failed: {e}")

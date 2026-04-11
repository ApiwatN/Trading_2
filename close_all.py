"""
close_all.py — ปิดไม้ทุกตัวที่เปิดอยู่ทันที (Market Order)
รัน: python close_all.py
"""
import sys
sys.stdout.reconfigure(encoding='utf-8')
import MetaTrader5 as mt5

if not mt5.initialize():
    print("❌ MT5 เชื่อมต่อไม่ได้")
    exit()

positions = mt5.positions_get()
if positions:
    print(f"🔍 พบ Market Order ค้างอยู่ {len(positions)} ไม้ — กำลังปิดทั้งหมด...")
    for pos in positions:
        symbol   = pos.symbol
        ticket   = pos.ticket
        is_buy   = pos.type == mt5.ORDER_TYPE_BUY
        volume   = pos.volume

        tick = mt5.symbol_info_tick(symbol)
        if not tick:
            print(f"⚠️ ดึง Tick ของ {symbol} ไม่ได้ ข้ามไป")
            continue

        close_type  = mt5.ORDER_TYPE_SELL if is_buy else mt5.ORDER_TYPE_BUY
        close_price = tick.bid if is_buy else tick.ask
        direction   = "BUY" if is_buy else "SELL"

        request = {
            "action":   mt5.TRADE_ACTION_DEAL,
            "symbol":   symbol,
            "volume":   volume,
            "type":     close_type,
            "position": ticket,
            "price":    close_price,
            "deviation": 20,
            "magic":    pos.magic,
            "comment":  "close_all",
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
            
        if result.retcode == mt5.TRADE_RETCODE_DONE:
            pnl = pos.profit
            print(f"✅ ปิด Market Order แล้ว: {direction} {symbol} Lot:{volume} | P&L: {pnl:+.2f}")
        else:
            print(f"❌ ปิด Market Order ไม่ได้ [{symbol} #{ticket}]: {result.comment}")
else:
    print("✅ ไม่มี Market Order ค้างอยู่")

print("------------------------------------------")

# --- 2. ลบราคาสั่งล่วงหน้า (Pending Orders) ทั้งหมด ---
orders = mt5.orders_get()
if orders:
    print(f"🔍 พบ Pending Order ค้างอยู่ {len(orders)} ไม้ — กำลังยกเลิกทั้งหมด...")
    import time
    for ord in orders:
        req = {
            "action": mt5.TRADE_ACTION_REMOVE,
            "order": ord.ticket
        }
        res = mt5.order_send(req)
        if res.retcode == mt5.TRADE_RETCODE_DONE:
            print(f"✅ ยกเลิก Pending แล้ว: {ord.symbol} #{ord.ticket}")
        else:
            print(f"❌ ยกเลิก Pending ไม่ได้ [{ord.symbol} #{ord.ticket}]: {res.comment}")
        time.sleep(0.1)  # ป้องกัน Broker จำกัด Rate Limit (Invalid Request)
else:
    print("✅ ไม่มี Pending Order ค้างอยู่")

mt5.shutdown()
print("🏁 เสร็จสิ้น — ล้างพอร์ตเรียบร้อย")

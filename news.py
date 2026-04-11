import os
import feedparser
from newspaper import Article
import cloudscraper
import re
from datetime import datetime, timedelta
import time
import requests
import json

# ==========================================
# 1. ตั้งค่า API Keys (กรุณาใส่ Key ของคุณที่นี่)
# ==========================================
FINNHUB_API_KEY = "d73gd79r01qjjol2v8n0d73gd79r01qjjol2v8ng"
ALPHAVANTAGE_KEYS = [
    "VCFOUXAVEZPZE218",
    "HGBCQ3JFGK2MTIR3"
]
# แหล่งข่าว RSS
RSS_FEEDS = {
    "Investing.com": "https://www.investing.com/rss/news_1.rss",
    "FXStreet": "https://www.fxstreet.com/rss/news",
    "ForexLive": "https://www.forexlive.com/feed"
}

# ==========================================
# 3. ฟังก์ชันทำความสะอาดข้อความด้วย Regex
# ==========================================
def clean_junk_text(raw_text):
    if not raw_text: return ""
    junk_patterns = [
        r"(?i)Click here to read more\.*",
        r"(?i)Advertisement\.*",
        r"(?i)Subscribe( now)?( to our newsletter)?\.*",
        r"(?i)Sign up for( our)? newsletter\.*",
        r"(?i)Read more:.*",
        r"(?i)This article was written by.*",
        r"(?i)Join our Telegram channel.*",
        r"(?i)Follow us on Twitter.*",
        r"(?i)Share this article.*"
    ]
    cleaned_text = raw_text
    for pattern in junk_patterns:
        cleaned_text = re.sub(pattern, "", cleaned_text)
    return re.sub(r'\n\s*\n', '\n\n', cleaned_text).strip()


# ==========================================
# 5. ฟังก์ชันหลัก (Main Execution)
# ==========================================
def main():
    print("🚀 เริ่มระบบ Forex News Aggregator (Hybrid Mode)...")

    folder_name = "news"
    if not os.path.exists(folder_name):
        os.makedirs(folder_name)

    # โหลดไฟล์ความจำ History
    # โครงสร้างใหม่: { url: { "content": str, "published_at": str, "source": str } }
    history_file = "news_cache.json"
    content_cache = {}
    if os.path.exists(history_file):
        try:
            with open(history_file, "r", encoding="utf-8") as f:
                raw_cache = json.load(f).get("cache", {})
                # รองรับ cache format เก่า (string) และใหม่ (dict)
                for k, v in raw_cache.items():
                    if isinstance(v, str):
                        content_cache[k] = {"content": v, "published_at": None, "source": "unknown"}
                    else:
                        content_cache[k] = v
        except: pass

    scraper = cloudscraper.create_scraper(browser={'browser': 'chrome', 'platform': 'windows', 'desktop': True})
    display_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    cutoff_date = datetime.now() - timedelta(days=7)
    
    # --- PART A: RSS FEEDS ---
    for source_name, rss_url in RSS_FEEDS.items():
        safe_name = source_name.replace(" ", "").replace(".", "")
        print(f"⏳ [RSS] กำลังดึงข่าว: {source_name}")
        feed = feedparser.parse(rss_url)
        if not feed.entries: continue

        filepath = os.path.join(folder_name, f"{safe_name}.md")

        # ดึงและ cache ข่าวใหม่
        for i, entry in enumerate(feed.entries, 1):
            if entry.link in content_cache:
                print(f"  [{i}] ⚡ ใช้แคชเนื้อหาเดิม: {entry.title[:30]}...")
            else:
                print(f"  [{i}] 🌐 ดูดเนื้อหา: {entry.title[:30]}...")
                try:
                    res = scraper.get(entry.link, timeout=15)
                    article = Article(entry.link)
                    article.set_html(res.text); article.parse()
                    content = clean_junk_text(article.text)
                except: content = entry.get('description', '')

                # หาวันที่ตีพิมพ์จาก Feed
                pub_dt = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
                if hasattr(entry, 'published_parsed') and entry.published_parsed:
                    try:
                        pub_dt = datetime(*entry.published_parsed[:6]).strftime("%Y-%m-%dT%H:%M:%S")
                    except: pass

                item_str = f"[{entry.title}]({entry.link})\n\n{content}\n\n---\n\n"
                content_cache[entry.link] = {"content": item_str, "published_at": pub_dt, "source": source_name}
                time.sleep(2)

        # รวบรวมข่าวของ source นี้จาก cache + กรอง 7 วัน + เรียงใหม่สุดบนสุด
        articles = []
        for url_key, val in content_cache.items():
            if not isinstance(val, dict) or val.get("source") != source_name:
                continue
            pub_str = val.get("published_at")
            if not pub_str:
                continue
            try:
                pub_dt = datetime.fromisoformat(pub_str)
                if pub_dt >= cutoff_date:
                    articles.append((pub_dt, val["content"]))
            except: pass

        articles.sort(key=lambda x: x[0], reverse=True)  # ใหม่สุดบนสุด

        with open(filepath, "w", encoding="utf-8") as file:
            file.write(f"# 📰 News from {source_name}\n**Updated:** {display_time}\n\n---\n\n")
            if articles:
                for idx, (pub_dt, content) in enumerate(articles, 1):
                    file.write(f"### {idx}. {content}")
            else:
                file.write("ไม่มีข่าวอัปเดตในขณะนี้\n")
        print(f"✅ บันทึกสำเร็จ: {filepath} ({len(articles)} ข่าวใน 7 วัน)")

    # --- PART B: FINNHUB NEWS ---
    if FINNHUB_API_KEY != "ใส่_API_KEY_ของ_FINNHUB_ที่นี่":
        print("⏳ [API] กำลังดึงข่าว: Finnhub.io")
        try:
            res = requests.get(f"https://finnhub.io/api/v1/news?category=forex&token={FINNHUB_API_KEY}")
            if res.status_code == 200:
                source_name = "Finnhub"
                items = res.json()
                print(f"  Finnhub ส่งข่าวมา {len(items)} รายการ")
                for item in items[:50]:
                    # Finnhub อัปเดต published_at ทุกครั้ง เพราะ API คืนแต่ข่าวล่าสุดเสมอ
                    raw_ts = item.get('datetime', 0)
                    try:
                        pub_dt_obj = datetime.fromtimestamp(raw_ts)
                        if pub_dt_obj < cutoff_date:
                            pub_dt_obj = datetime.now()
                    except:
                        pub_dt_obj = datetime.now()
                    pub_dt = pub_dt_obj.strftime("%Y-%m-%dT%H:%M:%S")
                    item_str = f"[{item['headline']}]({item['url']})\n\n{item['summary']}\n\n---\n\n"
                    content_cache[item['url']] = {"content": item_str, "published_at": pub_dt, "source": source_name}

                articles = []
                for url_key, val in content_cache.items():
                    if not isinstance(val, dict) or val.get("source") != source_name:
                        continue
                    pub_str = val.get("published_at")
                    if not pub_str: continue
                    try:
                        pub_dt = datetime.fromisoformat(pub_str)
                        if pub_dt >= cutoff_date:
                            articles.append((pub_dt, val["content"]))
                    except: pass

                articles.sort(key=lambda x: x[0], reverse=True)
                filepath = os.path.join(folder_name, "Finnhub.md")
                with open(filepath, "w", encoding="utf-8") as f:
                    f.write(f"# 📰 Finnhub News\n**Updated:** {display_time}\n\n---\n\n")
                    for idx, (pub_dt, content) in enumerate(articles, 1):
                        f.write(f"### {idx}. {content}")
                print(f"✅ บันทึกสำเร็จ: {filepath} ({len(articles)} ข่าวใน 7 วัน)")
            else:
                print(f"❌ Finnhub News: HTTP {res.status_code} - {res.text[:100]}")
        except Exception as e: print(f"❌ Finnhub Error: {e}")

    # --- PART C: ALPHA VANTAGE ---
    if ALPHAVANTAGE_KEYS:
        print("⏳ [API] กำลังดึงข่าว: Alpha Vantage (ระบบสำรอง Key)")
        source_name = "AlphaVantage"
        success = False
        for current_key in ALPHAVANTAGE_KEYS:
            if success: break
            try:
                alpha_url = f"https://www.alphavantage.co/query?function=NEWS_SENTIMENT&topics=forex&apikey={current_key}"
                res = requests.get(alpha_url, timeout=15)
                data = res.json()

                if "Note" in data or "Information" in data:
                    print(f"⚠️ Key ปัจจุบันโควตาเต็มแล้ว... กำลังสลับไปใช้ Key สำรอง")
                    continue

                if "feed" in data:
                    for item in data["feed"][:50]:
                        if item['url'] not in content_cache:
                            try:
                                tp = item['time_published']  # format: "20260410T091621"
                                pub_dt = datetime.strptime(tp, "%Y%m%dT%H%M%S").strftime("%Y-%m-%dT%H:%M:%S")
                            except:
                                pub_dt = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
                            item_str = f"[{item['title']}]({item['url']})\n**Sentiment:** {item['overall_sentiment_label']}\n\n{item['summary']}\n\n---\n\n"
                            content_cache[item['url']] = {"content": item_str, "published_at": pub_dt, "source": source_name}

                    articles = []
                    for url_key, val in content_cache.items():
                        if not isinstance(val, dict) or val.get("source") != source_name:
                            continue
                        pub_str = val.get("published_at")
                        if not pub_str: continue
                        try:
                            pub_dt = datetime.fromisoformat(pub_str)
                            if pub_dt >= cutoff_date:
                                articles.append((pub_dt, val["content"]))
                        except: pass

                    articles.sort(key=lambda x: x[0], reverse=True)
                    filepath = os.path.join(folder_name, "AlphaVantage.md")
                    with open(filepath, "w", encoding="utf-8") as f:
                        f.write(f"# 📰 Alpha Vantage\n**Updated:** {display_time}\n\n---\n\n")
                        for idx, (pub_dt, content) in enumerate(articles, 1):
                            f.write(f"### {idx}. {content}")
                    print(f"✅ บันทึกสำเร็จ: {filepath} ({len(articles)} ข่าวใน 7 วัน)")
                    success = True
                else:
                    print(f"⚠️ ไม่พบข้อมูล Feed ใน Key นี้ ข้าม...")
            except Exception as e:
                print(f"❌ เกิดข้อผิดพลาดกับ Key นี้: {e}")

        if not success:
            print("🚫 ขออภัย: โควตาของทุก Key ที่คุณมี 'หมดเกลี้ยง' แล้วสำหรับวันนี้")


    # --- PART E: FOREX FACTORY (JSON) ---
    print("⏳ [API] กำลังดึงข่าวปฏิทินเศรษฐกิจ: ForexFactory")
    next_run_time = datetime.now() + timedelta(hours=1)

    # ── ดึง ForexFactory JSON ──
    try:
        ff_url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
        r = requests.get(ff_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        events = r.json()
        now_local = datetime.now()

        filepath = os.path.join(folder_name, "ForexFactory.md")
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(f"# 📅 ตารางข่าวเศรษฐกิจ ForexFactory\n**Updated:** {display_time}\n\n---\n\n")
            for idx, event in enumerate(events, 1):
                title        = event.get("title", "-")
                country      = event.get("country", "-")
                impact       = event.get("impact", "-")
                forecast_str = event.get("forecast", "") or "-"
                prev_str     = event.get("previous", "") or "-"
                date_raw     = event.get("date", "")

                # แปลง ISO datetime พร้อม timezone (เช่น "2026-04-10T08:30:00-04:00")
                event_thai = None
                event_display = date_raw
                try:
                    event_dt   = datetime.fromisoformat(date_raw)
                    utc_offset = event_dt.utcoffset()
                    event_utc  = event_dt.replace(tzinfo=None) - utc_offset
                    event_thai = event_utc + timedelta(hours=7)  # UTC+7 Thai
                    event_display = event_dt.strftime("%Y-%m-%d %H:%M") + " EST"
                except Exception:
                    pass

                f.write(f"### {idx}. [{impact}] {title} ({country})\n")
                f.write(f"**Time:** {event_display}\n")
                f.write(f"**Forecast:** {forecast_str} | **Previous:** {prev_str}\n\n---\n\n")

                # คำนวณ next_run_time (High impact ที่ใกล้มา)
                if impact == "High" and event_thai:
                    time_diff = event_thai - now_local
                    if timedelta(seconds=0) < time_diff <= timedelta(hours=1):
                        possible_next_run = now_local + time_diff + timedelta(minutes=1)
                        if possible_next_run < next_run_time:
                            next_run_time = possible_next_run

        print(f"✅ บันทึกสำเร็จ: {filepath}")

    except Exception as e:
        print(f"❌ ForexFactory Error: {e}")

        
    next_run_str = next_run_time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"🎯 เป้าหมายรันสคริปต์นัดถัดไป: {next_run_str}")
    
    next_filepath = os.path.join(folder_name, "next_run.md")
    with open(next_filepath, "w", encoding="utf-8") as fn:
        json.dump({"next_run_time": next_run_str}, fn, indent=4)
        
    print(f"✅ บันทึกเป้าหมายสำเร็จ: {next_filepath}")

    # บันทึก History กลับลงไฟล์ — ลบ URL ที่ published > 7 วันออกด้วย
    new_cache = {}
    for k, v in content_cache.items():
        if not isinstance(v, dict):
            continue
        pub_str = v.get("published_at")
        if pub_str:
            try:
                pub_dt = datetime.fromisoformat(pub_str)
                if pub_dt >= cutoff_date:
                    new_cache[k] = v
            except:
                new_cache[k] = v
        else:
            new_cache[k] = v
    try:
        with open(history_file, "w", encoding="utf-8") as hf:
            json.dump({"cache": new_cache}, hf, ensure_ascii=False, indent=2)
        print(f"💾 บันทึกประวัติและแคชเนื้อหาเรียบร้อยแล้ว ({len(new_cache)} รายการใน 7 วัน)")
    except Exception as e:
        print(f"⚠️ ไม่สามารถบันทึกประวัติความจำได้: {e}")

if __name__ == "__main__":
    main()
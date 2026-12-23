from datetime import datetime
import json
import os
import re
import time
from urllib.parse import urljoin
from bs4 import BeautifulSoup
import requests

BASE_URL = "https://enroll.tku.edu.tw/"
SEEN_FILE = "data/seen_courses.txt"
OUTPUT_JSON = "data/courses.json"
WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
}
KEYWORDS = ("研習", "講座", "工作坊", "說明會")
RECORD_TITLE = "\u500b\u4eba\u7814\u7fd2\u8a18\u9304"
EXCLUDE_TITLES = (RECORD_TITLE, "個人研習記錄")


def load_seen() -> set[str]:
    if not os.path.exists(SEEN_FILE):
        return set()
    with open(SEEN_FILE, "r", encoding="utf-8") as f:
        return {line.strip() for line in f if line.strip() and not line.startswith("#")}


def save_seen(seen: set[str]) -> None:
    os.makedirs(os.path.dirname(SEEN_FILE), exist_ok=True)
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        for url in sorted(seen):
            f.write(url + "\n")


def normalize_date(y: int, m: int, d: int) -> datetime | None:
    if y < 1911:
        y += 1911
    try:
        return datetime(y, m, d, 23, 59, 59)
    except ValueError:
        return None


def extract_dates_from_text(text: str) -> list[datetime]:
    cleaned = re.sub(r"\s+", " ", text)
    found: list[datetime] = []

    for y_s, m_s, d_s in re.findall(
        r"(?<!\d)(20\d{2}|11\d|12\d)[/-](0?[1-9]|1[0-2])[/-](0?[1-9]|[12]\d|3[01])(?!\d)",
        cleaned,
    ):
        dt = normalize_date(int(y_s), int(m_s), int(d_s))
        if dt:
            found.append(dt)

    for y_s, m_s, d_s in re.findall(
        r"(20\d{2}|11\d|12\d)\s*年\s*(0?[1-9]|1[0-2])\s*月\s*(0?[1-9]|[12]\d|3[01])\s*日",
        cleaned,
    ):
        dt = normalize_date(int(y_s), int(m_s), int(d_s))
        if dt:
            found.append(dt)

    return found


def _extract_range(text: str, label: str) -> str | None:
    pattern = (
        rf"{label}[：:\s]*"
        r"(\d{4}/\d{2}/\d{2}\s+\d{2}:\d{2}\s*~\s*\d{4}/\d{2}/\d{2}\s+\d{2}:\d{2})"
    )
    m = re.search(pattern, text)
    return m.group(1) if m else None


def fetch_detail_schedule(url: str) -> tuple[str, str, datetime | None]:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or "utf-8"
    except Exception:
        return "未標示", "未標示", None

    soup = BeautifulSoup(resp.text, "html.parser")
    text = re.sub(r"[ \t\r\f\v]+", " ", soup.get_text("\n", strip=True))

    event_range = _extract_range(text, "活動時間") or "未標示"
    reg_range = _extract_range(text, "報名時間")

    deadline_str = "未標示"
    deadline_dt = None

    if reg_range:
        end_part = reg_range.split("~", 1)[1].strip()
        try:
            deadline_dt = datetime.strptime(end_part, "%Y/%m/%d %H:%M")
            deadline_str = deadline_dt.strftime("%Y-%m-%d")
        except ValueError:
            pass
    elif event_range != "未標示":
        dates = extract_dates_from_text(event_range)
        if dates:
            deadline_dt = max(dates)
            deadline_str = deadline_dt.strftime("%Y-%m-%d")

    return deadline_str, event_range, deadline_dt


def fetch_courses() -> tuple[list[dict], str | None]:
    resp = requests.get(BASE_URL, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"
    soup = BeautifulSoup(resp.text, "html.parser")

    courses: list[dict] = []
    seen_urls: set[str] = set()
    personal_record_url: str | None = None

    for a in soup.select("a[href]"):
        title = " ".join(a.get_text(" ", strip=True).split())
        href = a.get("href", "").strip()
        if not title or len(title) < 4:
            continue

        url = urljoin(BASE_URL, href)
        if "enroll.tku.edu.tw" not in url:
            continue

        if any(ex in title for ex in EXCLUDE_TITLES):
            if RECORD_TITLE in title or "個人研習記錄" in title:
                personal_record_url = url
            continue

        if not any(k in title for k in KEYWORDS):
            continue

        if url in seen_urls:
            continue
        seen_urls.add(url)

        deadline_str, event_time, deadline_dt = fetch_detail_schedule(url)
        is_open = True if deadline_dt is None else (deadline_dt >= datetime.now())

        courses.append({
            "title": title,
            "url": url,
            "deadline": deadline_str,
            "event_time": event_time,
            "is_open": is_open,
        })
        time.sleep(0.25)

    return courses, personal_record_url


def send_discord(new_items: list[dict]) -> None:
    if not WEBHOOK_URL or not new_items:
        return
    lines = [f"📢 **淡江活動【講座／研習】（尚未截止）（共 {len(new_items)} 筆）**", ""]
    for idx, item in enumerate(new_items[:10], start=1):
        deadline_line = (
            "未填寫報名起迄日（預設保留）"
            if item["deadline"] == "未標示"
            else f"報名截止：{item['deadline']}"
        )
        lines.append(f"{idx}. **{item['title']}**")
        lines.append(f"   🗓️ {deadline_line}")
        if item.get("event_time") and item["event_time"] != "未標示":
            lines.append(f"   ⏰ {item['event_time']}")
        lines.append(f"   {item['url']}")
    payload = {
        "username": "淡江活動小幫手",
        "content": "\n".join(lines)[:1950],
    }
    r = requests.post(WEBHOOK_URL, json=payload, timeout=15)
    r.raise_for_status()


def main() -> None:
    seen = load_seen()
    courses, personal_record_url = fetch_courses()
    record_from_list = next(
        (c["url"] for c in courses if RECORD_TITLE in c["title"] or "個人研習紀錄" in c["title"]),
        None,
    )
    personal_record_url = personal_record_url or record_from_list
    courses = [
        c for c in courses
        if RECORD_TITLE not in c["title"] and "個人研習記錄" not in c["title"]
    ]

    active_courses = [c for c in courses if c["is_open"]]
    new_items = [c for c in active_courses if c["url"] not in seen]
    send_discord(new_items)

    for c in courses:
        seen.add(c["url"])
    save_seen(seen)

    os.makedirs(os.path.dirname(OUTPUT_JSON), exist_ok=True)
    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(
            {
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "personal_record_url": personal_record_url,
                "courses": courses,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )


if __name__ == "__main__":
    main()

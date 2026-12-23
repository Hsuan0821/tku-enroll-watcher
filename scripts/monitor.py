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
EXCLUDE_TITLES = ("個人研習記錄",)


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


def parse_deadline(text: str) -> datetime | None:
    m = re.search(r"(20\d{2})[-/](0?[1-9]|1[0-2])[-/](0?[1-9]|[12]\d|3[01])", text)
    if not m:
        return None
    y, mo, d = map(int, m.groups())
    try:
        return datetime(y, mo, d, 23, 59, 59)
    except ValueError:
        return None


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
            if "個人研習記錄" in title:
                personal_record_url = url
            continue

        if not any(k in title for k in KEYWORDS):
            continue

        if url in seen_urls:
            continue
        seen_urls.add(url)

        row_text = a.parent.get_text(" ", strip=True) if a.parent else title
        deadline_dt = parse_deadline(row_text)
        is_open = True if deadline_dt is None else (deadline_dt >= datetime.now())

        courses.append({
            "title": title,
            "url": url,
            "deadline": deadline_dt.strftime("%Y-%m-%d") if deadline_dt else "未標示",
            "is_open": is_open,
        })
        time.sleep(0.2)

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
    courses = [c for c in courses if "個人研習記錄" not in c["title"]]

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

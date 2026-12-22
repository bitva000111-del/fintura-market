#!/usr/bin/env python3
"""Collect public Lesta Games news headlines and source links."""
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import URLError, HTTPError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

SOURCE = "https://lesta.ru/press/news"
TELEGRAM = "https://t.me/s/channellesta"
OUTPUT = Path("site/games-news.json")
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131 Safari/537.36"}

def download(url):
    last_error = None
    for attempt in range(3):
        try:
            request = Request(url, headers=HEADERS)
            with urlopen(request, timeout=20) as response:
                return response.read()
        except (URLError, HTTPError, TimeoutError) as exc:
            last_error = exc
            print(f"Attempt {attempt + 1}/3 failed for {url}: {exc}")
            if attempt < 2:
                time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"Could not fetch {url}: {last_error}")

def collect_lesta_site(html):
    soup = BeautifulSoup(html, "html.parser")
    items, seen = [], set()
    for link in soup.select("a[href]"):
        href = urljoin(SOURCE, link.get("href", ""))
        parsed = urlparse(href)
        title = " ".join(link.get_text(" ", strip=True).split())
        if parsed.netloc not in {"lesta.ru", "www.lesta.ru"}:
            continue
        if not parsed.path.startswith("/press/news/") or parsed.path.rstrip("/") == "/press/news":
            continue
        if len(title) < 12 or href in seen or re.search(r"/press/news/[^/]+", parsed.path) is None:
            continue
        seen.add(href)
        container = link
        for _ in range(4):
            if container.parent:
                container = container.parent
        text = " ".join(container.get_text(" ", strip=True).split())
        date_match = re.search(r"\b(\d{2}\.\d{2}\.\d{4})\b", text)
        items.append({"title": title[:240], "url": href, "date": date_match.group(1) if date_match else ""})
        if len(items) >= 30:
            break
    return items

def collect_telegram(html):
    soup = BeautifulSoup(html, "html.parser")
    items, seen = [], set()
    for post in soup.select(".tgme_widget_message_wrap"):
        text_node = post.select_one(".tgme_widget_message_text")
        if not text_node:
            continue
        title = " ".join(text_node.get_text(" ", strip=True).split())
        if len(title) < 35:
            continue
        time_node = post.select_one("time[datetime]")
        date = time_node.get("datetime", "")[:10] if time_node else ""
        post_link = post.select_one(".tgme_widget_message_date")
        href = post_link.get("href") if post_link else ""
        if not href:
            continue
        if href in seen:
            continue
        seen.add(href)
        # Prefer an official Lesta article linked inside the post when available.
        article_link = next((a.get("href") for a in text_node.select("a[href]")
                             if urlparse(a.get("href", "")).netloc.endswith("lesta.ru")
                             or urlparse(a.get("href", "")).netloc.endswith("tanksblitz.ru")
                             or urlparse(a.get("href", "")).netloc.endswith("korabli.su")), None)
        items.append({"title": title[:240], "url": article_link or href, "date": date})
        if len(items) >= 30:
            break
    return items

items = []
try:
    items = collect_lesta_site(download(SOURCE))
    if items:
        print(f"Collected {len(items)} headlines from the Lesta website.")
except Exception as exc:
    print(f"Lesta website unavailable; trying the official Telegram channel: {exc}")

if not items:
    try:
        items = collect_telegram(download(TELEGRAM))
        if items:
            print(f"Collected {len(items)} posts from the official Lesta Games Telegram channel.")
    except Exception as exc:
        print(f"Official Telegram fallback unavailable: {exc}")

if not items:
    # Keep the last known feed intact when both official sources are temporarily unavailable.
    print("No source could be reached; preserving the existing news feed.")
    raise SystemExit(0)

OUTPUT.parent.mkdir(parents=True, exist_ok=True)
payload = {"source": SOURCE, "updated_at": datetime.now(timezone.utc).isoformat(), "items": items}
OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"Saved {len(items)} Lesta Games news items.")

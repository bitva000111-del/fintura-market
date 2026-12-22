#!/usr/bin/env python3
"""Collect public Lesta Games news headlines and source links."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

SOURCE = "https://lesta.ru/press/news"
OUTPUT = Path("site/games-news.json")

request = Request(SOURCE, headers={"User-Agent": "Mozilla/5.0 (compatible; FinturaMarketNewsBot/1.0)"})
with urlopen(request, timeout=30) as response:
    html = response.read()

soup = BeautifulSoup(html, "html.parser")
items = []
seen = set()

for link in soup.select("a[href]"):
    href = urljoin(SOURCE, link.get("href", ""))
    parsed = urlparse(href)
    title = " ".join(link.get_text(" ", strip=True).split())
    if parsed.netloc not in {"lesta.ru", "www.lesta.ru"}:
        continue
    if not parsed.path.startswith("/press/news/") or parsed.path.rstrip("/") == "/press/news":
        continue
    if len(title) < 12 or href in seen:
        continue
    # Ignore navigation and generic links; retain article-like links only.
    if re.search(r"/press/news/[^/]+", parsed.path) is None:
        continue
    seen.add(href)
    container = link
    for _ in range(4):
        if container.parent:
            container = container.parent
    text = " ".join(container.get_text(" ", strip=True).split())
    date_match = re.search(r"\\b(\\d{2}\\.\\d{2}\\.\\d{4})\\b", text)
    items.append({
        "title": title[:240],
        "url": href,
        "date": date_match.group(1) if date_match else "",
    })
    if len(items) >= 30:
        break

if not items:
    raise SystemExit("No article links found on official Lesta Games news page; keeping existing feed.")

OUTPUT.parent.mkdir(parents=True, exist_ok=True)
payload = {"source": SOURCE, "updated_at": datetime.now(timezone.utc).isoformat(), "items": items}
OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")
print(f"Collected {len(items)} Lesta Games headlines.")

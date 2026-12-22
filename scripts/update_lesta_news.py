#!/usr/bin/env python3
"""Fetch public Lesta Games press news and maintain a small local news index."""
import json
import re
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

SOURCE = "https://lesta.ru/press/news"
OUT = Path("site/games-news.json")
HEADERS = {"User-Agent": "FinturaMarketNewsBot/1.0 (+https://lesta.ru/press/news)"}

class NewsParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items = []
        self.anchor = None
        self.capture = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and attrs.get("href"):
            href = urljoin(SOURCE, attrs["href"])
            if "/press/news/" in href and href.rstrip("/") != SOURCE.rstrip("/"):
                self.anchor = {"url": href, "text": ""}
                self.capture = 1
        elif self.anchor is not None and tag in ("h1", "h2", "h3"):
            self.capture += 1

    def handle_data(self, data):
        if self.anchor is not None:
            self.anchor["text"] += " " + data

    def handle_endtag(self, tag):
        if tag == "a" and self.anchor is not None:
            title = re.sub(r"\\s+", " ", self.anchor["text"]).strip()
            if 12 <= len(title) <= 240:
                self.items.append({"title": title, "url": self.anchor["url"]})
            self.anchor = None
            self.capture = 0

def main():
    request = urllib.request.Request(SOURCE, headers=HEADERS)
    with urllib.request.urlopen(request, timeout=30) as response:
        html = response.read().decode("utf-8", "replace")
    parser = NewsParser()
    parser.feed(html)
    unique = []
    seen = set()
    for item in parser.items:
        if item["url"] not in seen:
            seen.add(item["url"])
            unique.append(item)
    if not unique:
        raise SystemExit("No news links found; refusing to overwrite the existing feed.")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "source": SOURCE,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "items": unique[:60],
    }
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")
    print(f"Saved {len(data['items'])} Lesta news items.")

if __name__ == "__main__":
    main()

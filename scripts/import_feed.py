#!/usr/bin/env python3
"""Stream a partner XML feed into small static JSON shards."""
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

FEED_URL = os.environ.get("ADMITAD_FEED_URL")
if not FEED_URL:
    raise SystemExit("Missing ADMITAD_FEED_URL secret")

OUT = Path("site/letu-data")
SHARD_SIZE = int(os.environ.get("SHARD_SIZE", "2500"))
if SHARD_SIZE < 100 or SHARD_SIZE > 10000:
    raise SystemExit("SHARD_SIZE must be between 100 and 10000")

def local_name(tag):
    return tag.rsplit("}", 1)[-1].lower()

def node_value(node):
    children = list(node)
    if not children:
        return (node.text or "").strip()
    result = {}
    for child in children:
        key = local_name(child.tag)
        value = node_value(child)
        if key in result:
            if not isinstance(result[key], list):
                result[key] = [result[key]]
            result[key].append(value)
        else:
            result[key] = value
    for key, value in node.attrib.items():
        result.setdefault("@" + key.lower(), value)
    return result

def first(mapping, *names):
    for name in names:
        value = mapping.get(name)
        if isinstance(value, list):
            value = next((v for v in value if v not in (None, "")), None)
        if isinstance(value, dict):
            value = value.get("#text") or value.get("value")
        if value not in (None, ""):
            return str(value).strip()
    return ""

def as_price(value):
    if not value:
        return None
    cleaned = re.sub(r"[^0-9,.-]", "", str(value)).replace(",", ".")
    try:
        return float(cleaned) if "." in cleaned else int(cleaned)
    except ValueError:
        return None

def as_bool(value):
    return str(value).strip().lower() not in {"false", "0", "no", "нет", "off"}

def normalize(node):
    raw = node_value(node)
    if not isinstance(raw, dict):
        raw = {}
    product_id = first(raw, "@id", "id", "offer_id", "sku")
    name = first(raw, "name", "title", "model")
    brand = first(raw, "vendor", "brand", "manufacturer")
    description = first(raw, "description", "comment")
    image = first(raw, "picture", "image", "img")
    if not image:
        image = first(raw, "pictures")
    link = first(raw, "url", "link", "affiliate_url", "deeplink")
    price = as_price(first(raw, "price", "price_amount", "sale_price"))
    old_price = as_price(first(raw, "oldprice", "old_price", "price_old"))
    available_raw = first(raw, "@available", "available", "availability")
    available = as_bool(available_raw) if available_raw else True
    category_raw = first(raw, "category", "category_name", "categoryname", "category_path", "categorypath", "categories", "product_type")
    if isinstance(raw.get("category"), dict):
        category_raw = first(raw["category"], "name", "title", "#text", "value") or category_raw
    category = re.sub(r"\s+", " ", category_raw).strip(" />|")
    if not name or not link:
        return None
    return {
        "id": product_id or "",
        "name": name,
        "brand": brand,
        "description": description,
        "price": price,
        "old_price": old_price,
        "image": image,
        "url": link,
        "available": available,
        "category": category or "Другое",
    }

request = urllib.request.Request(
    FEED_URL, headers={"User-Agent": "FinturaMarketFeedImporter/2.0"}
)
OUT.mkdir(parents=True, exist_ok=True)
for old_file in OUT.glob("products-*.json"):
    old_file.unlink()
manifest = {
    "store": "ЛЭТУАЛЬ",
    "currency": "RUB",
    "generated_at": None,
    "product_count": 0,
    "shard_size": SHARD_SIZE,
    "shards": [],
    "categories": {},
}
buffer = []
seen = 0
shard_no = 0
search_index = {}

def add_to_search_index(items, number):
    for item in items:
        text_value = (item.get("name", "") + " " + item.get("brand", "") + " " + item.get("category", "")).lower()
        words = re.findall(r"[0-9a-zа-яё]+", text_value)
        for word in set(words):
            for size in (2, 3, 4):
                if len(word) >= size:
                    prefix = word[:size]
                    search_index.setdefault(prefix, set()).add(number)

def write_shard(items, number):
    filename = f"products-{number:05d}.json"
    path = OUT / filename
    path.write_text(
        json.dumps(items, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8"
    )
    manifest["shards"].append({"file": filename, "count": len(items), "bytes": path.stat().st_size})
    for item in items:
        category = item.get("category") or "Другое"
        entry = manifest["categories"].setdefault(category, {"count": 0, "shards": []})
        entry["count"] += 1
        if number not in entry["shards"]:
            entry["shards"].append(number)
    add_to_search_index(items, number)

try:
    with urllib.request.urlopen(request, timeout=180) as response:
        # iterparse keeps memory bounded; each product node is cleared after use.
        stack = []
        product_tags = {"offer", "item", "product"}
        for event, elem in ET.iterparse(response, events=("start", "end")):
            if event == "start":
                stack.append(elem)
                continue
            tag = local_name(elem.tag)
            has_product_ancestor = any(local_name(parent.tag) in product_tags for parent in stack[:-1])
            is_product_record = tag in product_tags and not has_product_ancestor
            if is_product_record:
                item = normalize(elem)
                if item:
                    buffer.append(item)
                    seen += 1
                if len(buffer) >= SHARD_SIZE:
                    write_shard(buffer, shard_no)
                    shard_no += 1
                    buffer = []
            if is_product_record:
                if len(stack) > 1:
                    stack[-2].remove(elem)
                elem.clear()
            stack.pop()
except ET.ParseError as exc:
    raise SystemExit(f"Feed is not valid XML: {exc}")

if buffer:
    write_shard(buffer, shard_no)

if seen == 0:
    raise SystemExit("No usable products found: check XML product fields before publishing")

from datetime import datetime, timezone
manifest["generated_at"] = datetime.now(timezone.utc).isoformat()
manifest["product_count"] = seen
manifest["categories"] = [{"name": name, "count": data["count"], "shards": sorted(data["shards"])} for name, data in sorted(manifest["categories"].items(), key=lambda pair: pair[0].casefold())]
(OUT / "manifest.json").write_text(
    json.dumps(manifest, ensure_ascii=False, indent=2),
    encoding="utf-8"
)
(OUT / "search-index.json").write_text(
    json.dumps({key: sorted(value) for key, value in search_index.items()},
               ensure_ascii=False, separators=(",", ":")),
    encoding="utf-8"
)
print(f"Catalog parsed: {seen} products in {len(manifest['shards'])} shards")
print(f"Search index keys: {len(search_index)}")
print(f"Static catalog output: {OUT}")

#!/usr/bin/env python3
"""Stream a partner XML feed into small static JSON shards."""
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.error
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

def canonical_category(raw_category, product_text):
    """Collapse thousands of supplier taxonomy labels into a small shop-specific menu."""
    source = (str(raw_category or "") + " " + str(product_text or "")).lower().replace("ё", "е")
    is_joom = "joom-data" in str(OUT)

    if not is_joom:
        rules = [
            ("Парфюмерия", r"парфюм|духи|туалетн|парфюмирован|fragrance|perfume|eau de"),
            ("Макияж", r"макияж|косметик.*декоратив|тушь|помад|тональн|румян|пудр|eyeliner|mascara|lipstick"),
            ("Уход за лицом", r"лиц|крем.*(лиц|днев|ночн)|сыворот|маск.*лиц|очищен.*кож|face|serum"),
            ("Уход за телом", r"тел|рук|ног|дезодорант|гель для душа|body|hand cream"),
            ("Уход за волосами", r"волос|шампун|кондиционер|бальзам.*волос|hair"),
            ("Мужчинам", r"мужчин|для мужчин|men['’]?s|мужск"),
            ("Для детей", r"дет|ребен|малыш|baby|kids"),
            ("Аксессуары", r"аксессуар|расческ|кист[ьи]|спонж|косметичк|зеркал"),
        ]
    else:
        rules = [
            ("Электроника", r"электрон|наушник|гарнитур|колонк|динамик|камера|фотоаппарат|видеорегистратор|телевизор|смарт.?час|часы умн|power.?bank|пауэрбанк"),
            ("Телефоны и аксессуары", r"телефон|смартфон|iphone|айфон|чехол|защитн.*(экран|стекл)|зарядк|кабел[ьи]|держател.*тел"),
            ("Компьютеры и периферия", r"компьютер|ноутбук|планшет|монитор|клавиатур|мыш[ьи]|принтер|usb|ssd|флеш"),
            ("Дом и быт", r"кухн|посуда|столов|хранен|органайзер|уборк|ванн|полотенц|постель|белье|освещен|светильник|ламп|интерьер|декор|мебел|домашн"),
            ("Дом и дача", r"сад|дач|огород|растен|семен|рассад|полив|уличн|кемпинг|туризм|палатк|мангал|барбекю"),
            ("Одежда", r"одежд|плать|футболк|рубашк|куртк|пальто|брюк|джинс|свитер|белье|носки|нижн"),
            ("Обувь", r"обув|кроссов|ботин|сапог|туфл|сандал|сланц|тапоч"),
            ("Сумки и аксессуары", r"сумк|рюкзак|кошелек|ремень|очк|шарф|перчатк|головн.*убор|шапк|кепк"),
            ("Красота и здоровье", r"красот|космет|уход за кож|массаж|маникюр|педикюр|здоров|гигиен|бритв|трими|парикмах"),
            ("Детские товары", r"дет|ребен|малыш|игруш|коляск|школьн|baby|kids"),
            ("Спорт и отдых", r"спорт|фитнес|трениров|велосипед|рыбалк|охот|активн.*отдых|йог|мяч"),
            ("Авто и мото", r"авто|автомоб|машин|мото|велосипедн.*аксесс|автотовар|шины|покрыш"),
            ("Инструменты и ремонт", r"инструмент|дрел|шуруповерт|отвертк|ремонт|строитель|сантехник|крепеж|метиз"),
            ("Украшения", r"украшен|бижутер|ювелир|кольц|серьг|браслет|цепоч|кулон"),
        ]

    for label, pattern in rules:
        if re.search(pattern, source, flags=re.I):
            return label
    return "Другое"


def normalize(node, category_lookup):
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
    category_raw = first(raw, "category_name", "categoryname", "category_path", "categorypath", "product_type")
    category_node = raw.get("category")
    category_id = first(raw, "categoryid", "category_id", "category_ids")
    if isinstance(category_node, dict):
        category_raw = first(category_node, "name", "title", "#text", "value") or category_raw
        category_id = category_id or first(category_node, "@id", "id", "categoryid", "category_id")
    elif isinstance(category_node, list):
        for candidate in category_node:
            if isinstance(candidate, dict):
                category_raw = category_raw or first(candidate, "name", "title", "#text", "value")
                category_id = category_id or first(candidate, "@id", "id", "categoryid", "category_id")
            elif candidate:
                category_raw = category_raw or str(candidate).strip()
    elif category_node:
        category_raw = str(category_node).strip()
    # Many feeds store only a category ID on each product. Resolve it
    # using the dictionary collected from the feed's <category id="..."> nodes.
    category_key = category_id or category_raw
    if category_key and category_key in category_lookup:
        category_raw = category_lookup[category_key]
    category = re.sub(r"\\s+", " ", category_raw).strip(" />|")
    if not name or not link:
        return None
    category = canonical_category(category, " ".join((name, brand, description)))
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
STAGE = Path(tempfile.mkdtemp(prefix="letu-import-", dir=str(OUT.parent)))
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
        text_value = (item.get("name", "") + " " + item.get("brand", "") + " " + item.get("description", "") + " " + item.get("category", "")).lower().replace("ё", "е")
        words = re.findall(r"[0-9a-zа-я]+", text_value)
        for word in set(words):
            for size in (2, 3, 4):
                if len(word) >= size:
                    prefix = word[:size]
                    search_index.setdefault(prefix, set()).add(number)

def write_shard(items, number):
    filename = f"products-{number:05d}.json"
    path = STAGE / filename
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

last_error = None
for attempt in range(1, 4):
    for staged_file in STAGE.iterdir():
        if staged_file.is_file():
            staged_file.unlink()
        elif staged_file.is_dir():
            shutil.rmtree(staged_file)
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
    feed_path = None
    try:
        with tempfile.NamedTemporaryFile(prefix="letu-feed-", suffix=".xml", delete=False) as downloaded:
            feed_path = Path(downloaded.name)
            with urllib.request.urlopen(request, timeout=240) as response:
                expected_length = response.headers.get("Content-Length")
                shutil.copyfileobj(response, downloaded, length=1024 * 1024)
            downloaded.flush()
        actual_length = feed_path.stat().st_size
        if expected_length and actual_length != int(expected_length):
            raise IOError(f"Truncated feed download: expected {expected_length} bytes, received {actual_length}")
        # Build the feed's category-ID dictionary before processing product records.
        category_lookup = {}
        for _, category_node in ET.iterparse(str(feed_path), events=("end",)):
            if local_name(category_node.tag) == "category":
                category_id = category_node.attrib.get("id") or category_node.attrib.get("categoryId")
                category_name = (category_node.text or "").strip()
                if category_id and category_name:
                    category_lookup[category_id] = category_name
            category_node.clear()
        stack = []
        product_tags = {"offer", "item", "product"}
        for event, elem in ET.iterparse(str(feed_path), events=("start", "end")):
            if event == "start":
                stack.append(elem)
                continue
            tag = local_name(elem.tag)
            has_product_ancestor = any(local_name(parent.tag) in product_tags for parent in stack[:-1])
            is_product_record = tag in product_tags and not has_product_ancestor
            if is_product_record:
                item = normalize(elem, category_lookup)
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
        feed_path.unlink(missing_ok=True)
        print(f"Feed downloaded and XML validated on attempt {attempt}")
        last_error = None
        break
    except (ET.ParseError, urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        last_error = exc
        if feed_path is not None:
            feed_path.unlink(missing_ok=True)
        if attempt < 3:
            print(f"Feed download/validation failed on attempt {attempt}: {exc}; retrying in {attempt * 10}s")
            time.sleep(attempt * 10)
        else:
            raise SystemExit(f"Could not download a complete valid XML feed after 3 attempts: {exc}")


if buffer:
    write_shard(buffer, shard_no)

if seen == 0:
    raise SystemExit("No usable products found: check XML product fields before publishing")

from datetime import datetime, timezone
manifest["generated_at"] = datetime.now(timezone.utc).isoformat()
manifest["product_count"] = seen
manifest["categories"] = [{"name": name, "count": data["count"], "shards": sorted(data["shards"])} for name, data in sorted(manifest["categories"].items(), key=lambda pair: pair[0].casefold())]
(STAGE / "manifest.json").write_text(
    json.dumps(manifest, ensure_ascii=False, indent=2),
    encoding="utf-8"
)
(STAGE / "search-index.json").write_text(
    json.dumps({key: sorted(value) for key, value in search_index.items()},
               ensure_ascii=False, separators=(",", ":")),
    encoding="utf-8"
)

# Do not replace the live catalog until the entire XML feed has parsed.
for old_file in OUT.glob("products-*.json"):
    old_file.unlink()
for staged_file in STAGE.glob("products-*.json"):
    os.replace(staged_file, OUT / staged_file.name)
os.replace(STAGE / "search-index.json", OUT / "search-index.json")
os.replace(STAGE / "manifest.json", OUT / "manifest.json")
shutil.rmtree(STAGE, ignore_errors=True)
print(f"Catalog parsed: {seen} products in {len(manifest['shards'])} shards")
print(f"Search index keys: {len(search_index)}")
print(f"Static catalog output: {OUT}")

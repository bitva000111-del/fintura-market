#!/usr/bin/env python3
"""Download and normalize a partner XML feed without exposing its URL."""
import json
import os
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

FEED_URL = os.environ.get("ADMITAD_FEED_URL")
if not FEED_URL:
    raise SystemExit("Missing ADMITAD_FEED_URL secret")

request = urllib.request.Request(
    FEED_URL,
    headers={"User-Agent": "FinturaMarketFeedImporter/1.0"}
)
with urllib.request.urlopen(request, timeout=120) as response:
    payload = response.read()

try:
    root = ET.fromstring(payload)
except ET.ParseError as exc:
    raise SystemExit(f"Feed is not valid XML: {exc}")

def local_name(tag):
    return tag.rsplit("}", 1)[-1].lower()

def node_to_dict(node):
    result = {}
    for child in list(node):
        key = local_name(child.tag)
        value = node_to_dict(child) if list(child) else (child.text or "").strip()
        if key in result:
            if not isinstance(result[key], list):
                result[key] = [result[key]]
            result[key].append(value)
        else:
            result[key] = value
    for key, value in node.attrib.items():
        result.setdefault("@" + key, value)
    if not result and node.text:
        return node.text.strip()
    return result

# Find repeated product-like elements. YML commonly uses <offer>;
# other XML feeds often use <item> or <product>.
product_nodes = [
    node for node in root.iter()
    if local_name(node.tag) in {"offer", "item", "product"}
]
if not product_nodes:
    # Preserve the feed structure so we can inspect its actual schema
    # before writing a store-specific mapper.
    products = [{"_feed_root": node_to_dict(root)}]
else:
    products = [node_to_dict(node) for node in product_nodes]

Path("data").mkdir(exist_ok=True)
output = {
    "store": "ЛЭТУАЛЬ",
    "source_format": "xml",
    "product_count": len(product_nodes),
    "products": products
}
Path("data/letu_products.json").write_text(
    json.dumps(output, ensure_ascii=False, separators=(",", ":")),
    encoding="utf-8"
)
print(f"XML parsed successfully; product-like nodes: {len(product_nodes)}")
print("Output: data/letu_products.json")

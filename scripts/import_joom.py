from pathlib import Path
source = Path("scripts/import_feed.py").read_text(encoding="utf-8")
source = source.replace('OUT = Path("site/letu-data")', 'OUT = Path("site/joom-data")')
source = source.replace('"store": "ЛЭТУАЛЬ"', '"store": "Joom"')
source = source.replace('"currency": "RUB"', '"currency": ""')
exec(compile(source, "scripts/import_feed.py", "exec"))

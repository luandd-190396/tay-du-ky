from __future__ import annotations

import re
from pathlib import Path

from app.i18n import TRANSLATIONS

ROOT = Path(__file__).resolve().parents[1] / "app"
KEY_RE = re.compile(r"""(?:tr|_t|localize_text)\(\s*["']([a-zA-Z0-9_.]+)["']""")
RAW_KEY_RE = re.compile(r"""["']((?:dashboard|settings|signal|mt5|login|common|service|sheets)\.[a-z0-9_.]+)["']""")


def main() -> int:
    used: set[str] = set()
    for py in ROOT.rglob("*.py"):
        if py.name == "i18n.py":
            continue
        text = py.read_text(encoding="utf-8")
        used.update(KEY_RE.findall(text))
        for key in RAW_KEY_RE.findall(text):
            if key not in used and f'_t("{key}"' not in text and f"tr('{key}'" not in text:
                # likely raw key string usage
                if f'"{key}"' in text and "_t(" not in text.split(key)[0][-20:]:
                    used.add(key)

    vi = set(TRANSLATIONS["vi"])
    en = set(TRANSLATIONS["en"])
    missing_vi = sorted(used - vi)
    missing_en = sorted(used - en)
    only_vi = sorted(vi - en)
    only_en = sorted(en - vi)
    print("missing_vi:")
    for key in missing_vi:
        print(key)
    print("missing_en:")
    for key in missing_en:
        print(key)
    if only_vi:
        print("only_vi:")
        for key in only_vi:
            print(key)
    if only_en:
        print("only_en:")
        for key in only_en:
            print(key)
    return 1 if missing_vi or missing_en or only_vi or only_en else 0


if __name__ == "__main__":
    raise SystemExit(main())

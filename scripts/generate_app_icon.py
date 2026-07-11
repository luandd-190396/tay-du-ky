"""Generate images/app.ico from images/logo.png for EXE and window icons."""

from __future__ import annotations

import sys
from pathlib import Path


def main() -> int:
    project_root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(project_root))

    from app.services.app_icon import generate_app_icon

    try:
        ico_path = generate_app_icon(project_root / "images")
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    import struct

    data = ico_path.read_bytes()
    entry_count = struct.unpack_from("<H", data, 4)[0]
    if entry_count < 4:
        print(f"Invalid ICO generated ({entry_count} sizes).", file=sys.stderr)
        return 1

    print(f"Generated {ico_path.relative_to(project_root)} ({entry_count} sizes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

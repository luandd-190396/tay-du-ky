from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer


_ICON_BODIES = {
    "dashboard": """
        <rect x="3" y="3" width="8" height="8" rx="2" {stroke}/>
        <rect x="13" y="3" width="8" height="5" rx="2" {stroke}/>
        <rect x="13" y="10" width="8" height="11" rx="2" {stroke}/>
        <rect x="3" y="13" width="8" height="8" rx="2" {stroke}/>
    """,
    "signal": """
        <path d="M12 13.5a1.5 1.5 0 1 0 0.001 0z" fill="{color}"/>
        <path d="M8.5 17.5 12 10l3.5 7.5" {stroke}/>
        <path d="M6.5 8.5a8 8 0 0 1 11 0" {stroke}/>
        <path d="M4 5.5a11.5 11.5 0 0 1 16 0" {stroke}/>
    """,
    "chart": """
        <path d="M4 4v16h16" {stroke}/>
        <path d="M7 15.5 10 12l3.2 2.7L18 8.5" {stroke}/>
        <circle cx="7" cy="15.5" r="1" fill="{color}"/>
        <circle cx="10" cy="12" r="1" fill="{color}"/>
        <circle cx="13.2" cy="14.7" r="1" fill="{color}"/>
        <circle cx="18" cy="8.5" r="1" fill="{color}"/>
    """,
    "wallet": """
        <path d="M4 7.5A2.5 2.5 0 0 1 6.5 5H18a2 2 0 0 1 2 2v2.5" {stroke}/>
        <rect x="4" y="7.5" width="16" height="11.5" rx="2.5" {stroke}/>
        <path d="M15 12.5h5v3h-5a1.5 1.5 0 0 1 0-3Z" {stroke}/>
        <circle cx="15.8" cy="14" r="0.8" fill="{color}"/>
    """,
    "settings": """
        <circle cx="12" cy="12" r="2.6" {stroke}/>
        <path d="M12 3.8v2.1M12 18.1v2.1M20.2 12h-2.1M5.9 12H3.8M17.8 6.2l-1.5 1.5M7.7 16.3l-1.5 1.5M17.8 17.8l-1.5-1.5M7.7 7.7 6.2 6.2" {stroke}/>
        <circle cx="12" cy="12" r="6.2" {stroke}/>
    """,
    "document": """
        <path d="M7 3.5h7l4 4V19a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 6 19V5a1.5 1.5 0 0 1 1-1.5Z" {stroke}/>
        <path d="M14 3.5v4h4" {stroke}/>
        <path d="M9 11h6M9 14.5h6M9 18h4" {stroke}/>
    """,
    "profile": """
        <circle cx="12" cy="8.2" r="3.2" {stroke}/>
        <path d="M5.5 19a6.5 6.5 0 0 1 13 0" {stroke}/>
        <circle cx="12" cy="12" r="9" {stroke}/>
    """,
    "menu": """
        <path d="M4 6h16M4 12h16M4 18h16" {stroke}/>
    """,
    "language": """
        <circle cx="12" cy="12" r="8.5" {stroke}/>
        <path d="M3.8 12h16.4M12 3.5a12.5 12.5 0 0 1 0 17M12 3.5a12.5 12.5 0 0 0 0 17" {stroke}/>
    """,
    "robot": """
        <rect x="6" y="7.5" width="12" height="10" rx="3" {stroke}/>
        <path d="M12 4.5v3M9.5 12h0M14.5 12h0M9.5 15.2h5" {stroke}/>
        <path d="M7 10.5H5.5M18.5 10.5H17" {stroke}/>
        <circle cx="9.5" cy="12" r="0.9" fill="{color}"/>
        <circle cx="14.5" cy="12" r="0.9" fill="{color}"/>
    """,
    "minimize": """
        <path d="M5 12h14" {stroke}/>
    """,
    "maximize": """
        <rect x="5" y="5" width="14" height="14" rx="2" {stroke}/>
    """,
    "close": """
        <path d="M7 7l10 10M17 7 7 17" {stroke}/>
    """,
    "logout": """
        <path d="M10 5H6.5A2.5 2.5 0 0 0 4 7.5v9A2.5 2.5 0 0 0 6.5 19H10" {stroke}/>
        <path d="M14.5 8.5 18 12l-3.5 3.5M18 12H9" {stroke}/>
    """,
    "send": """
        <path d="M20 4 4.8 10.2a1 1 0 0 0 .1 1.9l5.6 1.8 1.8 5.6a1 1 0 0 0 1.9.1L20 4Z" {stroke}/>
        <path d="M10.4 13.6 20 4" {stroke}/>
    """,
    "shield": """
        <path d="M12 3.5 18.5 6v5.7c0 4.2-2.7 7.1-6.5 8.8-3.8-1.7-6.5-4.6-6.5-8.8V6L12 3.5Z" {stroke}/>
        <path d="m9 12.2 2.1 2.1 4-4.5" {stroke}/>
    """,
    "crescent": """
        <path d="M15.7 4.8a7.8 7.8 0 1 0 3.5 13.6A8.6 8.6 0 1 1 15.7 4.8Z" {stroke}/>
    """,
}


def _svg_markup(name: str, color: str) -> str:
    if name not in _ICON_BODIES:
        raise KeyError(f"Unknown icon: {name}")

    stroke = (
        f'stroke="{color}" stroke-width="1.85" stroke-linecap="round" '
        f'stroke-linejoin="round" fill="none"'
    )
    body = _ICON_BODIES[name].format(stroke=stroke, color=color)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">'
        f"{body}</svg>"
    )


def fluent_pixmap(name: str, color: str = "#ffffff", size: int = 20) -> QPixmap:
    svg = _svg_markup(name, QColor(color).name())
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))

    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    return pixmap


def fluent_icon(name: str, color: str = "#ffffff", size: int = 20) -> QIcon:
    return QIcon(fluent_pixmap(name=name, color=color, size=size))

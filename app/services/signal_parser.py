from __future__ import annotations

import math
from datetime import datetime

from app.i18n import tr
from app.services.signal_models import ParsedSignal


class SignalParseError(Exception):
    """Raised when a Telegram message cannot be parsed into a trading signal."""


class SignalParser:
    @staticmethod
    def parse(*, source: str, message_id: int, received_at: datetime, text: str) -> ParsedSignal:
        fields = SignalParser._extract_fields(text)

        symbol = fields.get("symbol", "").strip()
        type_value = fields.get("type", "").strip().upper()
        comment = fields.get("comment", "").strip()

        if not symbol:
            raise SignalParseError(tr("signal.parse_missing_symbol"))
        if not type_value:
            raise SignalParseError(tr("signal.parse_missing_type"))
        if not comment:
            raise SignalParseError(tr("signal.parse_missing_comment"))

        action, order_side, order_kind = SignalParser._parse_type(type_value)
        price = SignalParser._parse_optional_float(fields.get("price"))
        sl = SignalParser._parse_optional_float(fields.get("sl"))
        tp = SignalParser._parse_optional_float(fields.get("tp"))
        closed_volume = SignalParser._parse_optional_float(fields.get("closedvolume"))
        remaining_volume = SignalParser._parse_optional_float(fields.get("remainingvolume"))

        if action == "open" and order_kind == "limit" and price is None:
            raise SignalParseError(tr("signal.parse_missing_price_limit"))
        if action == "partial_close":
            if closed_volume is None or closed_volume <= 0:
                raise SignalParseError(tr("signal.parse_invalid_closed_volume"))
            if remaining_volume is None or remaining_volume < 0:
                raise SignalParseError(tr("signal.parse_invalid_remaining_volume"))

        return ParsedSignal(
            source=source,
            message_id=message_id,
            received_at=received_at,
            symbol=symbol,
            action=action,
            order_side=order_side,
            order_kind=order_kind,
            price=price,
            sl=sl,
            tp=tp,
            comment=comment,
            raw_text=text.strip(),
            closed_volume=closed_volume,
            remaining_volume=remaining_volume,
        )

    @staticmethod
    def _extract_fields(text: str) -> dict[str, str]:
        fields: dict[str, str] = {}
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line or ":" not in line:
                continue
            key, value = line.split(":", 1)
            fields[key.strip().lower()] = value.strip()
        return fields

    @staticmethod
    def _parse_type(type_value: str) -> tuple[str, str, str]:
        tokens = [token for token in type_value.split() if token]
        if not tokens:
            raise SignalParseError(tr("signal.parse_invalid_type"))

        if tokens[0] == "UPDATE" and len(tokens) >= 2:
            return "update", SignalParser._normalize_side(tokens[1]), "unknown"
        if tokens[:2] == ["PARTIAL", "CLOSE"] and len(tokens) >= 3:
            return "partial_close", SignalParser._normalize_side(tokens[2]), "unknown"
        if tokens[0] == "CLOSE" and len(tokens) >= 2:
            return "close", SignalParser._normalize_side(tokens[1]), "unknown"
        if tokens[0] in {"BUY", "SELL"}:
            order_kind = "limit" if len(tokens) >= 2 and tokens[1] == "LIMIT" else "market"
            return "open", SignalParser._normalize_side(tokens[0]), order_kind
        raise SignalParseError(tr("signal.parse_unsupported_type", type_value=type_value))

    @staticmethod
    def _normalize_side(side: str) -> str:
        side = side.strip().upper()
        if side not in {"BUY", "SELL"}:
            raise SignalParseError(tr("signal.parse_unsupported_side", side=side))
        return side.lower()

    @staticmethod
    def _parse_optional_float(value: str | None) -> float | None:
        if value is None or not value.strip():
            return None
        normalized = value.strip().replace(",", "")
        try:
            parsed = float(normalized)
        except ValueError as exc:
            raise SignalParseError(tr("signal.parse_invalid_numeric", value=value)) from exc
        if not math.isfinite(parsed):
            raise SignalParseError(tr("signal.parse_invalid_numeric", value=value))
        return parsed

from __future__ import annotations

import unittest
from datetime import datetime
from types import SimpleNamespace

from app.services.mt5_trade_service import MT5TradeService
from app.services.signal_parser import SignalParseError, SignalParser


class FakeMT5:
    POSITION_TYPE_BUY = 0
    POSITION_TYPE_SELL = 1
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1
    TRADE_ACTION_DEAL = 1
    ORDER_TIME_GTC = 0
    ORDER_FILLING_RETURN = 2
    ORDER_FILLING_FOK = 0
    ORDER_FILLING_IOC = 1
    TRADE_RETCODE_DONE = 10009
    TRADE_RETCODE_PLACED = 10008
    TRADE_RETCODE_DONE_PARTIAL = 10010
    TRADE_RETCODE_NO_CHANGES = 10025
    TRADE_RETCODE_INVALID_FILL = 10030

    def __init__(self, volume: float = 0.10, orders=None) -> None:
        self.position = SimpleNamespace(
            ticket=123,
            symbol="EURUSD",
            type=self.POSITION_TYPE_BUY,
            volume=volume,
            comment="abc123",
        )
        self.requests: list[dict[str, object]] = []
        self.orders = list(orders or [])

    def positions_get(self):
        return [self.position]

    def orders_get(self):
        return self.orders

    def symbol_info(self, _symbol: str):
        return SimpleNamespace(volume_step=0.01, volume_min=0.01, filling_mode=self.ORDER_FILLING_RETURN)

    def symbol_info_tick(self, _symbol: str):
        return SimpleNamespace(bid=1.10, ask=1.11)

    def order_send(self, request):
        self.requests.append(request)
        return SimpleNamespace(retcode=self.TRADE_RETCODE_DONE, comment="done")


class PartialCloseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.signal = SignalParser.parse(
            source="test",
            message_id=1,
            received_at=datetime.now().astimezone(),
            text=(
                "Symbol: EURUSD\n"
                "Type: PARTIAL CLOSE BUY\n"
                "ClosedVolume: 0.03\n"
                "RemainingVolume: 0.07\n"
                "Comment: abc123"
            ),
        )
        self.service = object.__new__(MT5TradeService)
        self.service.settings = SimpleNamespace(mt5_deviation=20, mt5_magic_number=20250709)

    def test_parser_reads_partial_close_volumes(self) -> None:
        self.assertEqual(self.signal.action, "partial_close")
        self.assertEqual(self.signal.order_side, "buy")
        self.assertEqual(self.signal.closed_volume, 0.03)
        self.assertEqual(self.signal.remaining_volume, 0.07)

    def test_parser_accepts_market_sell_signal_with_price(self) -> None:
        signal = SignalParser.parse(
            source="test",
            message_id=3,
            received_at=datetime.now().astimezone(),
            text=(
                "Symbol: XAUUSD\n"
                "Type: SELL\n"
                "Price: 4101\n"
                "SL: 4120\n"
                "TP: 4026.128\n"
                "Comment: DuongTang-2171257590"
            ),
        )

        self.assertEqual(signal.action, "open")
        self.assertEqual(signal.order_side, "sell")
        self.assertEqual(signal.order_kind, "market")
        self.assertEqual(signal.price, 4101)

    def test_parser_rejects_non_finite_volume(self) -> None:
        with self.assertRaises(SignalParseError):
            SignalParser.parse(
                source="test",
                message_id=2,
                received_at=datetime.now().astimezone(),
                text=(
                    "Symbol: EURUSD\n"
                    "Type: PARTIAL CLOSE BUY\n"
                    "ClosedVolume: nan\n"
                    "RemainingVolume: 0.07\n"
                    "Comment: abc123"
                ),
            )

    def test_partial_close_sends_requested_volume(self) -> None:
        mt5 = FakeMT5()
        logs = []

        changed = self.service._partial_close_signal(mt5, self.signal, "abc123", logs)

        self.assertTrue(changed)
        self.assertEqual(len(mt5.requests), 1)
        self.assertEqual(mt5.requests[0]["position"], 123)
        self.assertEqual(mt5.requests[0]["volume"], 0.03)
        self.assertEqual(mt5.requests[0]["type"], mt5.ORDER_TYPE_SELL)

    def test_partial_close_applies_ratio_to_each_mt5_volume(self) -> None:
        mt5 = FakeMT5(volume=0.20)

        changed = self.service._partial_close_signal(mt5, self.signal, "abc123", [])

        self.assertTrue(changed)
        self.assertEqual(mt5.requests[0]["volume"], 0.06)

    def test_partial_close_rounds_down_to_broker_step(self) -> None:
        mt5 = FakeMT5(volume=0.05)

        changed = self.service._partial_close_signal(mt5, self.signal, "abc123", [])

        self.assertTrue(changed)
        self.assertEqual(mt5.requests[0]["volume"], 0.01)

    def test_partial_close_skips_when_volume_is_below_minimum(self) -> None:
        mt5 = FakeMT5(volume=0.03)

        changed = self.service._partial_close_signal(mt5, self.signal, "abc123", [])

        self.assertFalse(changed)
        self.assertEqual(mt5.requests, [])

    def test_trade_request_retries_when_filling_mode_is_unsupported(self) -> None:
        mt5 = FakeMT5()
        symbol_info = SimpleNamespace(filling_mode=0)
        request = {"action": mt5.TRADE_ACTION_DEAL, "symbol": "EURUSD"}

        def reject_return_then_accept(request_payload):
            mt5.requests.append(request_payload)
            if request_payload["type_filling"] == mt5.ORDER_FILLING_RETURN:
                return SimpleNamespace(retcode=mt5.TRADE_RETCODE_INVALID_FILL, comment="Unsupported filling mode")
            return SimpleNamespace(retcode=mt5.TRADE_RETCODE_DONE, comment="done")

        mt5.order_send = reject_return_then_accept

        result = self.service._send_trade_request(mt5, request, symbol_info)

        self.assertEqual(result.retcode, mt5.TRADE_RETCODE_DONE)
        self.assertEqual(len(mt5.requests), 2)
        self.assertEqual(mt5.requests[0]["type_filling"], mt5.ORDER_FILLING_RETURN)
        self.assertEqual(mt5.requests[1]["type_filling"], mt5.ORDER_FILLING_FOK)

    def test_open_skips_existing_position_with_same_comment(self) -> None:
        signal = SignalParser.parse(
            source="test",
            message_id=4,
            received_at=datetime.now().astimezone(),
            text=(
                "Symbol: EURUSD\n"
                "Type: BUY\n"
                "SL: 1.09\n"
                "TP: 1.12\n"
                "Comment: abc123"
            ),
        )
        mt5 = FakeMT5()
        logs = []

        opened = self.service._open_signal(mt5, signal, "abc123", 0.01, logs)

        self.assertFalse(opened)
        self.assertEqual(mt5.requests, [])
        self.assertEqual(logs[0].level, "warning")

    def test_open_skips_existing_pending_order_with_alias_comment(self) -> None:
        signal = SignalParser.parse(
            source="test",
            message_id=5,
            received_at=datetime.now().astimezone(),
            text=(
                "Symbol: EURUSD\n"
                "Type: SELL LIMIT\n"
                "Price: 1.12\n"
                "SL: 1.13\n"
                "TP: 1.09\n"
                "Comment: long-original-comment"
            ),
        )
        mt5 = FakeMT5(orders=[SimpleNamespace(comment="TDK-alias")])
        mt5.position.comment = "different-comment"

        opened = self.service._open_signal(mt5, signal, "TDK-alias", 0.01, [])

        self.assertFalse(opened)
        self.assertEqual(mt5.requests, [])


if __name__ == "__main__":
    unittest.main()

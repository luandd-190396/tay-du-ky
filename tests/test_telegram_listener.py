from __future__ import annotations

import unittest
from types import SimpleNamespace

from app.services.telegram_signal_listener import TelegramSignalListenerService
from app.services.telegram_source_config_service import TelegramSourceConfig


class TelegramListenerTests(unittest.TestCase):
    def test_same_group_can_match_multiple_topics(self) -> None:
        configs = [
            TelegramSourceConfig("group:2", -1004295643148, "Group", 2, True, ""),
            TelegramSourceConfig("group:1372", -1004295643148, "Group", 1372, True, ""),
        ]
        message = SimpleNamespace(
            id=1485,
            peer_id=SimpleNamespace(channel_id=4295643148),
            reply_to=SimpleNamespace(reply_to_top_id=None, reply_to_msg_id=1372),
            reply_to_top_id=None,
            reply_to_msg_id=1372,
            top_msg_id=None,
            thread_id=None,
        )
        event = SimpleNamespace(chat_id=-1004295643148, message=message)

        service = TelegramSignalListenerService.__new__(TelegramSignalListenerService)
        matched = service._find_matching_source(configs, event)

        self.assertIsNotNone(matched)
        self.assertEqual(matched.topic_id, 1372)
        self.assertEqual(
            TelegramSignalListenerService._configured_channel_id(configs, event),
            -1004295643148,
        )


if __name__ == "__main__":
    unittest.main()

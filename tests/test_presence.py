import unittest

from schoolsite import presence


class PresenceTests(unittest.TestCase):
    def setUp(self):
        presence.reset()
        self.clock = 1000.0
        presence.now = lambda: self.clock

    def tearDown(self):
        presence.reset()

    def test_online_expires_and_touch_refreshes(self):
        presence.touch("account:1")
        self.assertTrue(presence.is_online("account:1"))
        self.clock += presence.ONLINE_TTL - 1
        presence.touch("account:1")
        self.clock += presence.ONLINE_TTL - 1
        self.assertTrue(presence.is_online("account:1"))
        self.clock += 2
        self.assertFalse(presence.is_online("account:1"))
        self.assertEqual(presence.online_keys(), set())

    def test_typing_expires_and_only_returns_allowed_people(self):
        presence.typing(7, "account:1", "Ada")
        presence.typing(7, "account:2", "Bola")
        presence.typing(8, "account:1", "Ada")
        self.assertEqual(presence.typing_names(7, {"account:1", "account:2"}), ["Ada", "Bola"])
        self.assertEqual(presence.typing_names(7, {"account:2"}), ["Bola"])
        self.clock += presence.TYPING_TTL + 1
        self.assertEqual(presence.typing_names(7, {"account:1", "account:2"}), [])

    def test_forget_and_reset_clear_state(self):
        presence.touch("staff:1")
        presence.typing(3, "staff:1", "Teacher")
        presence.forget("staff:1")
        self.assertFalse(presence.is_online("staff:1"))
        self.assertEqual(presence.typing_names(3, {"staff:1"}), [])
        presence.touch("account:2")
        presence.reset()
        self.assertEqual(presence.online_keys(), set())


if __name__ == "__main__":
    unittest.main()

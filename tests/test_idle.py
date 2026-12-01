import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agents"))
import idle


class ShutdownPolicyTests(unittest.TestCase):
    def setUp(self):
        self.now = 2000
        self.observed = self.now
        self.sessions = {"1": [0, 10, 10, 0, "desktop-1", 1900, 1900]}
        self.clock = patch.object(idle.time, "time", side_effect=lambda: self.now)
        self.sampling = patch.object(idle, "session_snapshot", side_effect=lambda *_:
            (self.sessions, self.observed) if self.sessions else None)
        self.clock.start()
        self.sampling.start()
        self.addCleanup(self.clock.stop)
        self.addCleanup(self.sampling.stop)
        self.record = idle.arm_idle("stop-id", ".")

    def decide(self):
        return idle.idle_decision(self.record, ".")

    def test_requires_five_minutes_observed_by_all_sessions(self):
        for elapsed in range(15, 300, 15):
            self.now = self.observed = 2000 + elapsed
            self.assertEqual(self.decide(), "wait")
        self.now = self.observed = 2299
        self.assertEqual(self.decide(), "wait")
        self.now = 2300
        self.assertEqual(self.decide(), "wait")
        self.observed = 2300
        self.assertEqual(self.decide(), "shutdown")

    def test_session_change_or_monitor_restart_cancels(self):
        for field, value in ((0, 4), (1, 20), (4, "desktop-2")):
            with self.subTest(field=field):
                self.sessions = {"1": list(self.record["sessions"]["1"])}
                self.sessions["1"][field] = value
                self.assertEqual(self.decide(), "cancel")

    def test_each_device_cancels_after_arming(self):
        self.now = self.observed = 2002
        for field in (5, 6):
            with self.subTest(field=field):
                self.sessions = {"1": list(self.record["sessions"]["1"])}
                self.sessions["1"][field] = 2001
                self.assertEqual(self.decide(), "cancel_input")

    def test_late_report_of_input_before_arming_keeps_timer(self):
        self.now = self.observed = 2002
        self.sessions = {"1": list(self.sessions["1"])}
        self.sessions["1"][6] = 1999.9
        self.assertEqual(self.decide(), "wait")

    def test_unknown_legacy_or_gap_never_arms_or_authorizes_shutdown(self):
        self.assertEqual(idle.idle_decision({"since": 1}, "."), "cancel")
        self.now += idle.MAX_HOST_GAP + 1
        self.assertEqual(self.decide(), "cancel")
        self.now = 2000
        self.sessions = {}
        self.assertIsNone(idle.arm_idle("stop-id", "."))
        self.assertEqual(self.decide(), "cancel")


if __name__ == "__main__":
    unittest.main()

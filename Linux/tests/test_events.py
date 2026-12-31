"""Offline Guardian message fixtures. No service, file or network access."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with patch.object(Path, 'read_text', return_value='test-boot'):
    from guardian import classify


class EventTests(unittest.TestCase):
    def check_variants(self, role, items):
        suffix = {"core": "MTCore", "watchdog": "Watchdog", "monitor": "Telegram Bot Monitor"}[role]
        for expected, line in items:
            for candidate in (line, f"{line} / {suffix}", f"\t{line} / {suffix}\r\n"):
                with self.subTest(role=role, line=candidate):
                    self.assertEqual(classify(role, candidate), expected)

    def test_journal_and_health(self):
        for role in ("core", "watchdog"):
            self.check_variants(role, [
                ("no_hb", "WARN NO_HEARTBEAT_OBSERVED"),
                ("first", "CLEAR NO_HEARTBEAT_OBSERVED"),
                ("first", "INFO FIRST_HEARTBEAT"),
                ("stale", "WARN HEARTBEAT_STALE"),
                ("fresh", "CLEAR HEARTBEAT_STALE"),
                ("log_fault", "WARN LOG_UNAVAILABLE"),
                ("log_ok", "CLEAR LOG_UNAVAILABLE"),
                ("quiet", "WARN LOG_GAP"),
                ("quiet", "CLEAR LOG_GAP"),
                ("quiet", "WARN UNHANDLED_162"),
                ("mode", "WARN MTCore restarted itself in another mode, PID 153."
                         " It may be a TRADING CORE. Check it now."),
                ("console", "WARN MTCore restarted itself, PID 153."
                            " Monitoring continues, console is lost."),
            ])

    def test_shared_states(self):
        for role in ("core", "watchdog", "monitor"):
            self.check_variants(role, [
                ("quiet", "INFO Guardian active"),
                ("check_failed", "WARN Guardian check failed"),
                ("check_ok", "CLEAR Guardian check"),
                ("pause", "WARN PROCESS_STOPPED"),
                ("resume", "CLEAR PROCESS_STOPPED"),
                ("session", "WARN tmux server is down, launch postponed"),
                ("conflict", "WARN unmanaged or multiple processes. Automatic start blocked."),
                ("slow_stop", "WARN still stopping after 60 seconds. Inspect --attach, repeat --stop."),
                ("stop", "INFO stopped by operator"),
            ])

    def test_core_recovery_and_limits(self):
        for cause in ("UNMARKED_EXIT", "CRASH_MARKER", "REBOOT"):
            subject = f"{cause} old_pid=201"
            label = "START after reboot" if cause == "REBOOT" else "RESTART"
            expected = "boot" if cause == "REBOOT" else "exit"
            self.check_variants("core", [
                (expected, f"INFO RECOVERY {subject} attempt=3/3"),
                (expected, f"{label} / {subject} / attempt=3/3 PID=202"),
                ("retry", f"WARN {subject} / automatic start failed 2/3 (FileNotFoundError)"),
                ("conflict", f"WARN {subject} / process or session conflict, recovery blocked"),
                ("profile", f"WARN {subject} / no saved default profile. Manual start required to finish setup."),
                ("limit", f"WARN {subject} / restart limit 3/600s, waiting for a free attempt"),
                ("unknown", f"WARN {subject} / unrecognized cause"),
            ])
        self.check_variants("core", [
            ("bad_state", "WARN invalid managed core record. Manual start required."),
            ("manual", "WARN process ended without crash marker. Manual start required."),
            ("quiet", "WARN process ended without crash marker. UNMARKED_EXIT old_pid=203"),
        ])

    def test_duo_both_versions(self):
        for role in ("watchdog", "monitor"):
            self.check_variants(role, [
                ("manual", "WARN restart limit reached (3/600s). The process is OFF."),
                ("manual", "WARN automatic start failed. Check the console and settings before starting manually."),
                ("limit", "WARN restart limit 3/600s, process down. Retry pending."),
                ("retry", "WARN launch failed, retry pending. TimeoutExpired"),
                ("conflict", "WARN process or session conflict. Automatic start blocked."),
                ("boot", "START after reboot"),
                ("boot", "RESTART after reboot. Attempt 1/3, PID 22221. Verify connections."),
                ("exit", "RESTART after crash marker. Attempt 2/3, PID 777"),
                ("exit", "RESTART after unexpected exit. Attempt 3/3, PID 204"),
                ("exit", "RESTART after unexpected exit. Attempt 3/3, PID 205. Verify connections."),
            ])
        self.check_variants("watchdog", [
            ("setup", "WARN NEEDS_WATCHDOG_NAME / MoonTrader watchdog --attach"),
            ("mode", "WARN Unexpected Watchdog mode. Automatic start blocked."),
            ("quiet", "CLEAR Watchdog heartbeat observed. Check monitored cores."),
        ])
        self.check_variants("monitor", [
            ("setup", "WARN NEEDS_BOT_TOKEN / MoonTrader monitor --attach"),
            ("setup", "WARN NEEDS_CHAT_ID / MoonTrader monitor --attach"),
            ("setup", "WARN NEEDS_BOT_TOKEN"),
            ("setup", "WARN NEEDS_CHAT_ID"),
        ])

    def test_no_raw_fallback_or_false_clear(self):
        self.check_variants("core", [
            ("unknown", "WARN mysterious diagnostic"),
            ("unknown", "ERROR: unrecognized startup result"),
            ("unknown", "WARN LOG_GAP_UNRECOGNIZED"),
            ("quiet", "CLEAR HEARTBEAT_STALE_EXTRA"),
            ("quiet", "CLEAR mystery"),
            ("quiet", "debug WARN Guardian check failed"),
            ("quiet", "Telegram delivery failed"),
            ("quiet", "Alert dropped after 24 hours / example WARN NO_HEARTBEAT_OBSERVED"),
            ("quiet", "Alert queue unreadable, starting a new one"),
            ("quiet", "Invalid Guardian notification token"),
        ])
        self.assertEqual(classify("watchdog", "CLEAR HEARTBEAT_STALE / MTCore"), "quiet")
        self.assertEqual(classify("monitor", "WARN NO_HEARTBEAT_OBSERVED / Watchdog"), "quiet")
        self.assertEqual(classify("core", ""), "quiet")
        with self.assertRaises(ValueError):
            classify("unrecognized", "INFO FIRST_HEARTBEAT")


if __name__ == "__main__":
    unittest.main()

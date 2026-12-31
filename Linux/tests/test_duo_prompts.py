"""Offline Duo prompt observations. No commands, credentials or application launches."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with patch.object(Path, 'read_text', return_value='test-boot'):
    import guardian as g

PROMPT = 'Enter WATCHDOG client token:'
HINT = 'Please, enter WATCHDOG client token for this profile or just hit ENTER to generate one.'
LOG = '2026-01-02 00:00:05.335|1767312005335|INFO|3024|4|MTLogger'
ROTATION = (f'Input BotToken: {LOG}(1626).LogWorkerLoop|New log opened: new.log, previous log: old.log|\n'
            f'{LOG}(2337).DeleteOldLogs|No old log files to delete|\n'
            f'{LOG}(2496).CompressLogFile|Compressed old.log|\n\n')


class Prompts(unittest.TestCase):
    def observe(self, role='watchdog', line=PROMPT, view=None, col=None, attached=0,
                pane_pid=3024, profile=False, unattended=True, copied=0, status=False):
        if col is None:
            col = len(line) + 1 if line else 0
        if view is None:
            view = HINT + '\n\n' + line + ' \n'
        rec = {'server': '712', 'pid': 3024}
        guard = SimpleNamespace(role=role, key=role, alive=lambda r: r is rec)

        def fake(*args, key):
            self.assertEqual(key, role)
            self.assertEqual(args[args.index('-t') + 1], '%9')
            if args[0] == 'display-message':
                data = f'712 mt-{role} %9 3024 {attached} {copied} {col} 10'
            else:
                self.assertEqual(args[0], 'capture-pane')
                self.assertEqual(args[args.index('-E') + 1], '10')
                if args[args.index('-S') + 1] == '10':
                    data = line + '\n'
                else:
                    self.assertIn('-J', args)
                    if role == 'watchdog':
                        self.assertEqual(args[args.index('-S') + 1], '0')
                    data = view
            return SimpleNamespace(stdout=data)

        with patch.object(g, 'panes', return_value=[('%9', str(pane_pid))]), \
             patch.object(g, 'tmux', fake), patch.object(g.os.path, 'lexists', return_value=profile):
            if status:
                return g.stage(guard, rec)
            return g.console_line(guard, rec, unattended=unattended)

    def test_watchdog_token_and_cursor(self):
        for col in (len(PROMPT), len(PROMPT) + 1):
            self.assertEqual(self.observe(col=col), ('NEEDS_WATCHDOG_TOKEN', '%9'))
        self.assertEqual(self.observe(status=True), 'NEEDS_WATCHDOG_TOKEN')

    def test_watchdog_rejects_stale_hint_and_partial_answer(self):
        for opts in (dict(col=1), dict(col=len(PROMPT) + 2), dict(view=PROMPT),
                     dict(view=HINT + '\nOther question\n' + PROMPT),
                     dict(view=HINT + '\n' + PROMPT + ' partial'),
                     dict(line=PROMPT + ' partial'), dict(line=' ' + PROMPT),
                     dict(pane_pid=3025), dict(attached=1), dict(copied=1)):
            with self.subTest(opts=opts):
                self.assertIn(self.observe(**opts)[0], ('CHECK_CONSOLE', 'UNKNOWN'))

    def test_monitor_rotation_diagnostic_only(self):
        self.assertEqual(self.observe('monitor', '', ROTATION), ('BOT_PROMPT_OBSCURED', '%9'))
        self.assertEqual(self.observe('monitor', '', ROTATION, status=True), 'BOT_PROMPT_OBSCURED')
        self.assertEqual(self.observe('monitor', 'Input BotToken:', ROTATION), ('NEEDS_BOT_TOKEN', '%9'))

    def test_monitor_does_not_infer_prompt_from_history(self):
        for view in (ROTATION.replace('|3024|', '|3025|'), ROTATION.replace('MTLogger', 'Other'),
                     ROTATION.replace('New log opened:', 'Unrelated:'), ROTATION + 'Other prompt:\n',
                     'Input BotToken:\n', ROTATION.replace('BotToken: ', 'BotToken: partial ')):
            self.assertEqual(self.observe('monitor', '', view)[0], 'NO_PROMPT_SEEN')
        for opts in (dict(profile=True), dict(col=7), dict(attached=1), dict(pane_pid=3025)):
            self.assertIn(self.observe('monitor', '', ROTATION, **opts)[0], ('NO_PROMPT_SEEN', 'UNKNOWN'))

    def test_setup_notifications_are_grouped_per_role(self):
        for role, old, new in (('watchdog', 'NEEDS_WATCHDOG_NAME', 'NEEDS_WATCHDOG_TOKEN'),
                               ('monitor', 'NEEDS_BOT_TOKEN', 'BOT_PROMPT_OBSCURED')):
            event = 'WARN ' + new + ' / MoonTrader ' + role + ' --attach'
            self.assertEqual(g.classify(role, event), 'setup')
            alerts = g.Alerts('test-host')
            self.assertFalse(alerts.step(1, g.Sample(role, (event,), wizard=True)))
            message, = alerts.step(2, g.Sample(role, (event,)))
            self.assertNotIn(new, message.text)
            alerts.finish(message)
            self.assertFalse(alerts.step(3, g.Sample(role, ('WARN ' + old,))))


if __name__ == '__main__':
    unittest.main()

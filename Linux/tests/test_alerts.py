"""Simulated Guardian observations and acknowledgements. No network or daemon."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with patch.object(Path, 'read_text', return_value='test-boot'):
    from guardian import Alerts, Sample

HOST = 'example-host'
EXIT = '🔴 MTCore stopped'
BACK = '🟢 MTCore back to work'
WAIT = '🔘 MTCore no heartbeat yet'
WORKS = '🟢 MTCore works'
STALE = '🔴 MTCore inactive for 95 seconds'
LIMIT = 'WARN CRASH_MARKER old_pid=208 / restart limit 3/600s, waiting for a free attempt / MTCore'
MANUAL = 'WARN restart limit reached (3/600s). The process is OFF.'
CHECK = 'WARN Guardian check failed'
CLEAR = 'CLEAR Guardian check'
LOG = 'WARN LOG_UNAVAILABLE'
SEEN = 'CLEAR LOG_UNAVAILABLE'


def live(*events, role='core', pid=10, start=0, beat=None, **kw):
    return Sample(role, events, ('boot', pid, 100*start), start, beat, **kw)


def reload_alerts(engine):
    state = json.loads(json.dumps(engine.data))
    result = Alerts(state["host"], state["boxes"])
    result.data = state
    return result


class TestAlerts(unittest.TestCase):
    def setUp(self):
        self.a = Alerts(HOST)

    def send(self, t, *samples):
        deliveries = self.a.step(t, *samples)
        lines = []
        for delivery in deliveries:
            self.a.finish(delivery)
            host, *texts = delivery.text.splitlines()
            self.assertEqual(host, HOST)
            lines.extend(texts)
        return lines

    def test_exact_heartbeat_thresholds_and_duplicate_labels(self):
        self.assertEqual(self.send(119, live()), [])
        self.assertEqual(self.send(120, live('WARN NO_HEARTBEAT_OBSERVED')), [WAIT])
        self.assertEqual(self.send(130, live('WARN NO_HEARTBEAT_OBSERVED')), [])
        labels = ('CLEAR NO_HEARTBEAT_OBSERVED', 'INFO FIRST_HEARTBEAT')
        self.assertEqual(self.send(131, live(*labels, beat=131)), [WORKS])
        self.assertEqual(self.send(225, live(*labels, beat=131)), [])
        self.assertEqual(self.send(226, live('WARN HEARTBEAT_STALE', beat=131)), [STALE])
        self.assertEqual(self.send(227, live('CLEAR HEARTBEAT_STALE', beat=131)), [])
        self.assertEqual(self.send(228, live('CLEAR HEARTBEAT_STALE', beat=228)), [BACK])
        self.assertEqual(self.send(229, live('CLEAR HEARTBEAT_STALE', beat=228)), [])

    def test_incident_with_six_holds_and_new_guardians(self):
        launches = [0, 13, 114, 600, 648, 714, 1201]
        pids = [206, 207, 208, 209, 210, 211, 212]
        holds = [125, 160, 340, 530, 726, 1000]
        all_sent = []
        for t in sorted(launches + holds):
            if t in holds:
                self.a = reload_alerts(self.a)
                self.assertEqual(self.a.pending(), [])
                all_sent.extend(self.send(t, Sample('core', (LIMIT,))))
                continue
            idx = launches.index(t)
            old = pids[idx-1] if idx else 213
            cause = 'UNMARKED_EXIT' if idx > 3 else 'CRASH_MARKER'
            restart = f'RESTART / {cause} old_pid={old} / attempt={min(idx+1,3)}/3 PID={pids[idx]} / MTCore'
            all_sent.extend(self.send(t, live(restart, pid=pids[idx], start=t)))
            all_sent.extend(self.send(t+7, live('INFO FIRST_HEARTBEAT', pid=pids[idx], start=t, beat=t+7)))
        self.assertEqual(all_sent, [EXIT])
        self.assertEqual(self.send(1271, live(pid=212, start=1201, beat=1271)), [])
        self.assertEqual(self.send(1320, live(pid=212, start=1201, beat=1271)), [])
        self.a = reload_alerts(self.a)
        self.assertEqual(self.send(1321, live(pid=212, start=1201, beat=1271)), [BACK])

    def test_count_only_distinct_heartbeats_on_current_process(self):
        self.assertEqual(self.send(0, Sample('core', lost=True)), [EXIT])
        self.send(10, live(start=10, beat=10))
        self.send(90, live(start=10, beat=90))
        self.assertEqual(self.send(130, live(start=30, beat=28)), [])
        self.assertEqual(self.send(150, live(start=30, beat=150)), [])
        self.assertEqual(self.send(151, live('INFO FIRST_HEARTBEAT', start=30, beat=150)), [])
        self.assertEqual(self.send(152, live(start=30, beat=151)), [BACK])

    def test_confirmed_loss_never_clears_on_same_dead_pid(self):
        self.send(0, live(beat=0))
        self.send(90, live(beat=90))
        self.assertEqual(self.send(120, live(lost=True)), [EXIT])
        self.assertEqual(self.send(121, live(beat=120)), [])
        self.assertEqual(self.send(122, live(pid=11, start=121, beat=122)), [])
        self.assertEqual(self.send(241, live(pid=11, start=121, beat=236)), [BACK])

    def test_manual_stop_does_not_send_recovery(self):
        self.send(0, Sample('core', lost=True))
        self.send(5, live(LOG, start=5))
        self.assertEqual(self.send(8, Sample('core', ('INFO stopped by operator',))), [])
        self.assertEqual(self.send(10, live('START after reboot', start=10)), [])
        self.assertEqual(self.send(130, live(start=10)), [WAIT])
        self.assertEqual(self.send(140, live(start=10, beat=140)), [WORKS])

    def test_operator_stop_clears_unsent_application_deliveries_only(self):
        self.a.step(0, Sample('core', (CHECK,), lost=True))
        self.assertEqual(self.send(1, Sample('core', stopped=True)), ['🔴 Guardian cannot check MTCore'])
        self.assertEqual(self.send(2, Sample('core', (CLEAR,), stopped=True)), ['🟢 Guardian checks resumed'])
        self.assertEqual(self.send(3, Sample('core')), [])

    def test_blind_monitor_does_not_clear_from_an_old_beat(self):
        self.send(0, live(beat=0))
        self.assertEqual(self.send(3, live(LOG, 'WARN NO_HEARTBEAT_OBSERVED')), ['🟠 Cannot check MTCore heartbeat'])
        self.assertEqual(self.send(4, live(SEEN, beat=0)), [])
        self.assertEqual(self.send(5, live(beat=5)), ['🟢 MTCore monitoring restored'])

    def test_log_loss_and_actual_outage_have_one_recovery(self):
        self.send(1, live(LOG))
        self.assertEqual(self.send(2, Sample('core', lost=True)), [EXIT])
        self.assertEqual(self.send(3, live(SEEN, start=3, beat=3)), [])
        self.assertEqual(self.send(123, live(start=3, beat=122)), [BACK])

    def test_pause_resume_requires_new_heartbeat(self):
        self.send(0, live(beat=0))
        self.assertEqual(self.send(1, live('WARN PROCESS_STOPPED')), ['🔴 MTCore paused'])
        self.assertEqual(self.send(2, live('CLEAR PROCESS_STOPPED', beat=0)), [])
        self.assertEqual(self.send(3, live(beat=3)), [BACK])

    def test_independent_simultaneous_clears(self):
        self.send(0, live(beat=0))
        self.send(95, live('WARN HEARTBEAT_STALE'))
        self.assertEqual(self.send(96, live(CHECK)), ['🔴 Guardian cannot check MTCore'])
        rows = self.a.step(97, live(CLEAR, 'CLEAR HEARTBEAT_STALE', 'INFO FIRST_HEARTBEAT', beat=97))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].text.splitlines(), [HOST,'🟢 Guardian checks resumed',BACK])
        self.a.finish(rows[0])
        self.assertEqual(self.send(98, live(CLEAR, beat=98)), [])

    def test_new_independent_mode_conflict_during_other_outage(self):
        self.send(0, Sample('core', lost=True))
        mode = 'WARN MTCore restarted itself in another mode, PID 891. It may be a TRADING CORE. Check it now.'
        conflict = 'WARN unmanaged or multiple processes. Automatic start blocked.'
        self.assertEqual(self.send(1, live(mode, conflict, start=1)), ['🔴 Check MTCore mode now', '🔴 Check MTCore processes'])
        self.assertEqual(self.send(123, live(mode, conflict, start=1, beat=123)), [])
        self.assertEqual(self.send(124, live(start=1, beat=124, cleared=('mode','conflict'))), [])
        self.assertEqual(self.send(130, live(start=1, beat=130)), [BACK])

    def test_duo_groups_and_escalates_off_without_green_for_bot_pid(self):
        wd = Sample('watchdog', lost=True)
        bot = Sample('monitor', lost=True)
        rows = self.a.step(0, wd, bot)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].text.splitlines(), [HOST,'🔴 Watchdog stopped','🔴 BotClient stopped'])
        self.a.finish(rows[0])
        self.assertEqual(self.send(1, Sample('monitor', (MANUAL,))), ['🔴 BotClient needs a manual start'])
        self.assertEqual(self.send(2, Sample('monitor', (MANUAL,))), [])
        self.assertEqual(self.send(3, live(role='monitor', start=3)), [])
        self.assertEqual(self.send(4, live(role='monitor', start=3, bot_setup_complete=True)), ['🟠 Check BotClient in Telegram'])
        self.assertEqual(self.send(5, live(role='monitor', start=3, bot_setup_complete=True)), [])

    def test_setup_prompt_transitions(self):
        bot = 'WARN NEEDS_BOT_TOKEN'
        self.assertEqual(self.send(1, live(bot, role='monitor', wizard=True)), [])
        self.assertEqual(self.send(2, live(bot, role='monitor')), ['🟠 Finish BotClient setup'])
        self.assertEqual(self.send(3, live('WARN NEEDS_CHAT_ID', role='monitor')), [])
        self.assertEqual(self.send(4, live('WARN NEEDS_WATCHDOG_NAME', role='watchdog')), ['🟠 Watchdog needs a profile'])

    def test_failed_delivery_and_stale_acknowledgement_per_recipient(self):
        self.a=Alerts(HOST, ('A','B','B'))
        self.send(0, live(beat=0))
        a,b = self.a.step(95, live())
        self.a.finish(a)
        self.a.finish(b, False, retry_after=60)
        self.a=reload_alerts(self.a)
        self.assertEqual(self.a.pending(), [])
        recovered, = self.a.step(96, live(beat=96))
        self.assertEqual((recovered.recipient,recovered.text.splitlines()[1]), ('A',BACK))
        self.a.finish(recovered)
        self.a.finish(b) # delayed success must not consume the superseding notice
        self.assertEqual(self.send(154, live(beat=154)), [])
        only_b, = self.a.step(155, live(beat=154))
        self.assertEqual((only_b.recipient,only_b.text.splitlines()[1]), ('B','🟠 MTCore outage resolved'))
        self.a.finish(only_b)
        self.assertEqual(self.send(156, live(beat=154)), [])

    def test_queued_green_replaced_by_next_outage(self):
        self.send(0, live(beat=0))
        self.send(95, live())
        green, = self.a.step(96, live(beat=96))
        self.a.finish(green, False)
        self.a.step(97, Sample('core', lost=True))
        self.a.finish(green)
        self.assertEqual(self.send(101, Sample('core', lost=True)), [EXIT])

    def test_queued_green_requires_live_evidence_after_restore(self):
        self.send(0, live(beat=0))
        self.send(95, live())
        green, = self.a.step(96, live(beat=96))
        self.a.finish(green, False)
        self.a = reload_alerts(self.a)
        self.assertEqual(self.send(101, Sample('core')), [])
        self.assertEqual(self.send(102, live(pid=11,start=102)), [])
        self.assertEqual(self.send(103, live(pid=11,start=102,beat=103)), [])
        self.assertEqual(self.send(221, live(pid=11,start=102,beat=218)), [])
        self.assertEqual(self.send(222, live(pid=11,start=102,beat=218)), [BACK])

    def test_reload_needs_fresh_observation_not_just_pid_for_green(self):
        self.send(0, live(beat=0))
        self.send(95, live())
        green, = self.a.step(96, live(beat=96))
        self.a.finish(green, False)
        self.a = reload_alerts(self.a)
        self.assertEqual(self.send(101,live()), [])
        self.assertEqual(self.send(102,live(beat=102)), [BACK])

    def test_second_pid_change_restarts_pending_stability_window(self):
        self.send(0, live(beat=0))
        self.send(95, live())
        green, = self.a.step(96, live(beat=96))
        self.a.finish(green, False)
        self.assertEqual(self.send(110,live(pid=11,start=100,beat=109)), [])
        self.assertEqual(self.send(215,live(pid=12,start=214,beat=215)), [])
        self.assertEqual(self.send(220,live(pid=12,start=214,beat=220)), [])
        self.assertEqual(self.send(334,live(pid=12,start=214,beat=330)), [BACK])

    def test_new_incident_immediately_supersedes_deferred_green(self):
        self.send(0,live(beat=0))
        self.send(95,live())
        green, = self.a.step(96,live(beat=96))
        self.a.finish(green,False)
        self.assertEqual(self.send(101,live(pid=12,start=101,beat=101)), [])
        self.assertEqual(self.send(102,Sample('core',lost=True)), [EXIT])


    def test_unknown_text_never_exposed(self):
        raw = 'WARN future_problem id=secret-value'
        self.assertEqual(self.send(0,Sample('core',(raw,))), ['🟠 Check MTCore in Guardian'])
        self.assertEqual(self.send(1,Sample('core',(raw,))), [])
        self.assertNotIn('secret-value',json.dumps(self.a.data))

    def test_new_process_after_log_failure_can_recover_without_a_clear_label(self):
        self.send(1, live(LOG))
        self.a = reload_alerts(self.a)
        self.assertEqual(self.send(2, live(beat=0)), [])
        self.assertEqual(self.send(3, live(beat=3)), ['🟢 MTCore monitoring restored'])

    def test_verified_setup_suppresses_unsent_prompt(self):
        prompt, = self.a.step(1, live('WARN NEEDS_BOT_TOKEN', role='monitor'))
        self.a.finish(prompt, False)
        self.assertEqual(self.send(6, live(role='monitor', bot_setup_complete=True)), [])

    def test_deferred_log_recovery_does_not_duplicate_outage_resolution(self):
        self.send(1, live(LOG))
        recovery, = self.a.step(2, live(SEEN, beat=2))
        self.a.finish(recovery, False)
        self.a.step(4, Sample('core', lost=True))
        self.assertEqual(self.send(7, live(start=7, beat=7)), [EXIT])
        self.assertEqual(self.send(127, live(start=7, beat=127)), [BACK])

    def test_old_log_warning_superseded_by_confirmed_exit(self):
        warning, = self.a.step(1, live(LOG))
        self.a.finish(warning,False)
        self.assertEqual(self.send(6, Sample('core', lost=True)), [EXIT])

    def test_manual_stop_drops_an_unsent_green(self):
        self.send(0, live(beat=0))
        self.send(95, live())
        self.a.step(96, live(beat=96))
        self.assertEqual(self.send(97, Sample('core', stopped=True)), [])
        self.assertEqual(self.send(98, live(start=98, beat=98)), [])

    def test_telegram_backoff_caps_and_honors_longer_requested_delay(self):
        lost = Sample('core', lost=True)
        t = 0
        for delay in (5,10,20,40,80,160,300,300,600):
            notice, = self.a.step(t, lost)
            self.a.finish(notice, False, retry_after=600 if delay==600 else 0)
            t += delay
            self.assertEqual(self.send(t-1, lost), [])
        self.assertEqual(self.send(t,lost), [EXIT])

    def test_queued_red_must_not_replay_after_a_new_process_beat(self):
        self.send(0, live(beat=0))
        red, = self.a.step(95, live())
        self.a.finish(red, False)
        self.assertEqual(self.send(100, live(start=98, beat=100)), [])
        self.assertEqual(self.send(218, live(start=98, beat=215)), ['🟠 MTCore outage resolved'])

    def test_failed_sample_classification_quiet_under_normal_conditions(self):
        self.assertEqual(self.send(0, live('WARN UNHANDLED_162','WARN LOG_GAP','CLEAR LOG_GAP','INFO Guardian active',beat=0)), [])
        self.assertEqual(self.send(1, live('CLEAR Watchdog heartbeat observed. Check monitored cores.',role='watchdog',beat=1)), [])

    def test_only_observed_roles_are_retried_after_reload(self):
        self.a.step(0,Sample('watchdog', lost=True), Sample('monitor', lost=True))
        self.a = reload_alerts(self.a)
        self.assertEqual(self.send(1,Sample('monitor', lost=True)), ['🔴 BotClient stopped'])
        self.assertEqual(self.send(2,Sample('watchdog', lost=True)), ['🔴 Watchdog stopped'])

    def test_actionable_conditions_deduplicate_and_rearm_on_explicit_clear(self):
        for issue, event, expected in (
                ('bad_state', 'WARN invalid managed core record. Manual start required.', '🔴 Check MTCore startup'),
                ('profile', 'WARN REBOOT old_pid=3000 / no saved default profile. Manual start required to finish setup.', '🔴 MTCore needs a profile'),
                ('console', 'WARN MTCore restarted itself, PID 67. Monitoring continues, console is lost.', '🟠 MTCore console unavailable'),
                ('slow_stop', 'WARN still stopping after 60 seconds. Inspect --attach, repeat --stop.', '🟠 MTCore is still stopping')):
            with self.subTest(issue=issue):
                self.a = Alerts(HOST)
                self.assertEqual(self.send(0, Sample('core', (event,))), [expected])
                self.assertEqual(self.send(1, Sample('core', (event,))), [])
                self.assertEqual(self.send(2, Sample('core', cleared=(issue,))), [])
                self.assertEqual(self.send(3, Sample('core', (event,))), [expected])

    def test_session_and_automatic_retry(self):
        session = 'WARN tmux server is down, launch postponed'
        self.assertEqual(self.send(0,Sample('core',(session,))), ['🔴 MTCore session unavailable'])
        self.assertEqual(self.send(1,Sample('core',(session,))), [])
        self.assertEqual(self.send(2,Sample('core',('WARN CRASH_MARKER old_pid=17 / automatic start failed 1/3 (RuntimeError)',))),[EXIT])
        self.assertEqual(self.send(3,Sample('core',(session,LIMIT))), [])

    def test_watchdog_mode_and_live_heartbeat_after_wizard(self):
        mode = 'WARN Unexpected Watchdog mode. Automatic start blocked.'
        self.assertEqual(self.send(0,Sample('watchdog',(mode,))), ['🔴 Check Watchdog mode'])
        self.send(1, live('WARN NEEDS_WATCHDOG_NAME',role='watchdog',cleared=('mode',)))
        self.assertEqual(self.send(2, live('INFO FIRST_HEARTBEAT',role='watchdog',beat=2)), [])
        self.assertEqual(self.send(97, live(role='watchdog')), ['🔴 Watchdog inactive for 95 seconds'])

    def test_wizard_disarms_pending_prompts(self):
        prompt = 'WARN NEEDS_CHAT_ID'
        self.a.step(0,live(prompt,role='monitor'))
        self.assertEqual(self.send(1,live(prompt,role='monitor',wizard=True)), [])


    def test_reloads_do_not_conflate_recipients(self):
        original = Alerts(HOST, ("a", "b"))
        a, b = original.step(0, Sample("core", lost=True))
        original.finish(a)
        result = reload_alerts(original)
        self.assertEqual(result.step(1, Sample("core", lost=True)), [b])

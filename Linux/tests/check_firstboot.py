"""Offline tests for first boot and detached Duo setup. Run with python3 -IB tests/check_firstboot.py."""
import contextlib, io, json, os, pwd, subprocess, sys, tempfile, types, unittest
from pathlib import Path as P
from unittest.mock import patch
sys.path.insert(0,str(P(__file__).resolve().parents[1]))
def audit(event,args):
    if event in ('os.system','os.exec','os.kill','subprocess.Popen','socket.connect','socket.getaddrinfo'):
        raise AssertionError('offline only')
sys.addaudithook(audit)
with patch.object(P,'read_text',return_value='newboot'):
    import guardian as g
import firstboot as f
assert f.g is g
WD,BOT=g.PAIR
TOKEN='123456:abcdefghijklmnopqrstu_TEST'
CHAT_ID='987654321'
NAME='Duo-Example'
WD_VALUE='aZ9k' * 16
NS=types.SimpleNamespace

class Clock:
    def __init__(self):self.now=150.
    def sleep(self,s):self.now+=s
    def time(self):return self.now
    def monotonic(self):return self.now

class Duo(unittest.TestCase):
    def setUp(self):
        stack=self.stack=contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.addCleanup(self.verify_private)
        def use(obj,key,value):stack.enter_context(patch.object(obj,key,value))
        self.log=io.StringIO()
        stack.enter_context(contextlib.redirect_stdout(self.log))
        stack.enter_context(contextlib.redirect_stderr(self.log))
        use(self.log,'isatty',lambda:True)
        use(sys.stdin,'isatty',lambda:True)
        home=P(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        data=home/"MTGuardian";data.mkdir(mode=0o700)
        use(g,"HOME",home);use(g,"DATA",data)
        use(g,"META",home/"meta.json")
        use(g,"STATE",data/".guardian-state.json")
        use(g,"SETTINGS",data/"MTGuardian.settings")
        use(f,"PENDING",data/".pending-first-boot")
        use(f,"INPUT",data/".duo-setup")
        use(f,"RECEIPT",data/".duo-submission.json")
        use(f,"PROFILE",home/".config/bot-client/data/default.profile")
        use(P,"home",classmethod(lambda cls:home))
        user=pwd.getpwuid(os.getuid()).pw_name
        use(f,"pwd",NS(getpwuid=lambda uid:NS(pw_name=user,pw_dir=str(home))))
        g.META.write_text(json.dumps(dict(role='duo',guardian=True,user=pwd.getpwuid(os.getuid()).pw_name)))
        f.PROFILE.parent.mkdir(parents=True)
        for exe in ('MTCore','BotClient/BotClient'):
            p=home/'moontrader'/exe
            p.parent.mkdir(parents=True,exist_ok=True)
            p.touch(mode=0o700)
        g.SETTINGS.write_text("MT_ROLE=duo\nMT_CORE_DIR="+str(home/"moontrader")+
                "\nMT_CORE_ARGS='--watchdog-mode --no-update '\nBOT_CLIENT_ARGS=''\nMT_CORE_SERVER_NAME='"+NAME+"'\n")
        self.clock=Clock()
        self.running=set()
        self.pid={WD:3011,BOT:3078}
        self.id={WD:"%1",BOT:"%2"}
        self.prompt={WD:"Profile name:",BOT:"Input BotToken:"}
        self.args={WD:["./MTCore","--watchdog-mode","--no-update"],BOT:["./BotClient"]}
        self.attached={WD:0,BOT:0};self.copy={WD:0,BOT:0}
        self.buffers={}
        self.answers=[]
        self.activations=[]
        self.race=False
        self.emit_profile=True
        self.wait_chat=True
        self.hb=0
        self.bot_busy=False
        self.badmode=False
        self.heading=True
        self.require_wd_token=False
        self.rotated=False
        self.wd_race=False
        self.wd_accepted=True
        self.changed=False
        use(f,"time",self.clock);use(g,"time",self.clock)
        use(g,"tmux",self.tmux)
        use(g,"server_pid",lambda role:'99')
        use(g,"panes",lambda key:[(self.id[key],str(self.pid[key]))] if key in self.running else [])
        use(g,"processes",lambda key:[self.pid[key]]+([777] if self.bot_busy and key==BOT else []) if key in self.running else [])
        use(g,"command_line",lambda pid:self.args[WD if pid==self.pid[WD] else BOT])
        use(g,"heartbeat_age",lambda pid,rec:self.hb)
        use(g.Guardian,"same_program",lambda obj,pid:pid==self.pid[obj.key])
        use(g.health,"identity",lambda pid:(pid*10,'S' if any(pid==self.pid[r] for r in self.running) else 'Z'))
        use(f,"subprocess",NS(run=self.buffer,DEVNULL=-3,SubprocessError=subprocess.SubprocessError))
        use(f,"run",lambda *a,**kw:"active\nactive")
        use(f.getpass,"getpass",lambda prompt: TOKEN if 'token' in prompt else CHAT_ID)
        self.root=home

    def verify_private(self):
        self.assertNotIn(WD_VALUE,self.log.getvalue())
        if f.wd_record().exists():
            self.assertNotIn(WD_VALUE,f.wd_record().read_text())
            self.assertEqual(f.wd_record().stat().st_mode & 0o777,0o600)
        self.assertNotIn(TOKEN,self.log.getvalue())
        self.assertNotIn(CHAT_ID,self.log.getvalue())
        self.assertFalse(self.buffers)
        if f.RECEIPT.exists():
            self.assertNotIn(TOKEN,f.RECEIPT.read_text())
            self.assertNotIn(CHAT_ID,f.RECEIPT.read_text())
            self.assertEqual(f.RECEIPT.stat().st_mode & 0o777,0o600)

    def buffer(self,a,**kw):
        assert a[:5] in (g.server(BOT),g.server(WD)) and a[5]=='load-buffer' and a[-1]=='-'
        assert WD_VALUE not in str(a)
        assert TOKEN not in str(a) and CHAT_ID not in str(a)
        self.buffers[a[-2]]=kw['input']
        if self.race:self.attached[BOT]=1
        if self.wd_race and a[:5]==g.server(WD):self.attached[WD]=1
        return NS(returncode=0)

    def tmux(self,*args,key=None,**kw):
        assert WD_VALUE not in str(args)
        assert TOKEN not in str(args) and CHAT_ID not in str(args)
        op=args[0]
        if op=='new-session':
            assert key not in self.running
            assert args[-1]==("exec ./MTCore --watchdog-mode --no-update" if key==WD else "exec ./BotClient")
            self.activations.append(key)
            self.running.add(key)
        elif op=='display-message':
            col=len(self.prompt[key])+1 if self.prompt[key] else 0
            return NS(stdout=f"99 mt-{key} {self.id[key]} {self.pid[key]} {self.attached[key]} {self.copy[key]} {col} 2")
        elif op=='capture-pane':
            head="Welcome WATCHDOG profile\n" if self.heading and args[args.index('-S')+1]=='0' else ""
            if '-J' in args and key==WD and self.heading:
                head=g._WD_TOKEN_HINT+"\n\n"
            if '-J' in args and key==BOT and self.rotated:
                head="Input BotToken: 2026-01-02 00:00:05.335|1767312005335|INFO|3078|4|MTLogger(1626).LogWorkerLoop|New log opened: log|\n"
            return NS(stdout=head+self.prompt[key]+'\n')
        elif op=='send-keys':
            assert key==WD and args[2]==self.id[WD]
            assert bytes.fromhex("".join(args[4:]))==(NAME+"\r").encode()
            self.answers.append('name')
            self.prompt[WD]=g._WD_TOKEN_PROMPT if self.require_wd_token else 'running'
        elif op=='paste-buffer' and key==WD:
            assert args[1:3]==('-r','-d') and args[-1]==self.id[WD]
            assert self.prompt[WD]==g._WD_TOKEN_PROMPT
            content=self.buffers.pop(args[args.index('-b')+1])
            assert content==(WD_VALUE+'\r').encode()
            self.answers.append('wd-token')
            if self.wd_accepted:self.prompt[WD]='running'
        elif op=='paste-buffer':
            assert key==BOT and args[1:3]==('-r','-d') and args[-1]==self.id[BOT]
            content=self.buffers.pop(args[args.index('-b')+1])
            if self.prompt[BOT]=='Input BotToken:':
                assert content==(TOKEN+'\r').encode()
                self.answers.append("token")
                self.prompt[BOT]='Input ChatID:' if self.wait_chat else 'pending'
            else:
                assert self.prompt[BOT]=='Input ChatID:' and content==(CHAT_ID+'\r').encode()
                self.answers.append('chat')
                self.prompt[BOT]='running'
                if self.emit_profile:f.PROFILE.write_bytes(b'profile')
        elif op=='delete-buffer':self.buffers.pop(args[-1],None)
        else:raise AssertionError(op)
        return NS(stdout='')

    def staged(self):
        f.INPUT.write_text(TOKEN+'\n'+CHAT_ID+'\n')
        f.INPUT.chmod(0o600)

    def existing(self,roles=(WD,BOT)):
        for role in roles:
            f.start_member(role)
        self.activations.clear()

    def test_fresh_boot_and_repeat(self):
        self.staged()
        f.PENDING.write_text('eeeeeeee-0000-0000-0000-000000000002\n')
        self.assertTrue(f.duo())
        self.assertTrue(f.duo())
        self.assertTrue(f.finish())
        self.assertEqual(self.activations,[WD,BOT])
        self.assertEqual(self.answers,['name','token','chat'])
        self.assertFalse(f.INPUT.exists())
        self.assertFalse(f.RECEIPT.exists())
        self.assertIn('[OK] watchdog',self.log.getvalue())
        self.assertIn('/help',self.log.getvalue())

    def test_existing_v1(self):
        self.existing()
        self.require_wd_token=True
        with patch.object(f,'choose_watchdog',return_value=WD_VALUE):
            f.prepare_inputs()
        self.assertFalse(self.answers)
        self.assertTrue(f.finish(interactive=True))
        self.assertEqual(self.answers,['name','token','wd-token','chat'])
        self.assertFalse(self.activations)

    def test_bot_missing_watchdog_still_completed(self):
        self.existing([WD])
        self.assertFalse(f.finish(interactive=True))
        self.assertEqual(self.answers,['name'])
        self.assertIn('[OK] watchdog',self.log.getvalue())
        self.assertIn('[SEND] monitor',self.log.getvalue())
        self.assertFalse(self.activations)

    def test_wd_missing_bot_completed(self):
        self.existing([BOT])
        f.prepare_inputs()
        self.assertFalse(f.finish(interactive=True))
        self.assertEqual(self.answers,['token','chat'])
        self.assertIn('[OK] monitor',self.log.getvalue())
        self.assertFalse(self.activations)

    def test_failure_fresh_wd_only(self):
        self.staged()
        f.PENDING.write_text('eeeeeeee-0000-0000-0000-000000000002\n')
        (self.root/'moontrader/MTCore').unlink()
        self.assertFalse(f.duo())
        self.assertEqual(self.activations,[BOT])
        self.assertEqual(self.answers,['token','chat'])

    def test_resume_after_interrupt(self):
        self.existing();self.staged()
        guard,rec=f.inspect_one(BOT)
        self.assertTrue(f.send_answer(guard,rec,f.TOKEN,f.credentials()))
        self.assertTrue(f.finish())
        self.assertEqual(self.answers,['token','name','chat'])
        self.assertFalse(self.activations)

    def test_no_blind_chat_after_pane_change(self):
        self.existing();self.staged()
        guard,rec=f.inspect_one(BOT)
        self.assertTrue(f.send_answer(guard,rec,f.TOKEN,f.credentials()))
        self.id[BOT]='%3'
        self.assertFalse(f.finish())
        self.assertEqual(self.answers,['token','name'])
        self.assertTrue(f.INPUT.exists())

    def test_operator_confirmed_manual_chat(self):
        self.existing()
        self.prompt[BOT]='Input ChatID:'
        self.assertFalse(f.finish())
        with patch('builtins.input',return_value='NO'):
            self.assertFalse(f.finish(interactive=True))
        self.assertEqual(self.answers,['name'])
        with patch('builtins.input',return_value='YES'):
            self.assertTrue(f.finish(interactive=True))
        self.assertEqual(self.answers,['name','chat'])

    def test_no_profile_no_cleanup(self):
        self.existing();self.staged()
        self.emit_profile=False
        self.assertFalse(f.finish(seconds=12))
        self.assertTrue(f.INPUT.exists())
        self.assertEqual(self.answers,['name','token','chat'])

    def test_early_profile_requires_chat(self):
        self.existing();self.staged()
        self.wait_chat=False
        guard,rec=f.inspect_one(BOT)
        self.assertTrue(f.send_answer(guard,rec,f.TOKEN,f.credentials()))
        f.PROFILE.write_bytes(b'provisional')
        self.assertFalse(f.finish(seconds=12))
        self.assertTrue(f.INPUT.exists())
        self.assertTrue(f.RECEIPT.exists())
        self.prompt[BOT]='Input ChatID:'
        self.assertTrue(f.finish())
        self.assertEqual(self.answers,['token','name','chat'])

    def test_no_overwrite_existing_profile(self):
        self.existing();self.staged()
        f.PROFILE.write_bytes(b'profile')
        self.assertFalse(f.finish())
        self.assertTrue(f.INPUT.exists())
        self.assertEqual(f.PROFILE.read_bytes(),b'profile')
        self.assertEqual(self.answers,['name'])

    def test_no_heartbeat_no_success(self):
        self.existing();self.staged()
        self.hb=95
        self.assertFalse(f.finish(seconds=13))
        self.assertIn('[SEND] watchdog',self.log.getvalue())
        self.assertNotIn('[OK] watchdog',self.log.getvalue())

    def test_invalid_args(self):
        self.existing();self.staged()
        self.args[WD]=['./MTCore','--no-update']
        self.args[BOT]=['./BotClient','--unknown']
        self.assertFalse(f.finish())
        self.assertFalse(self.answers)

    def test_wrong_permissions(self):
        self.existing();self.staged()
        f.INPUT.chmod(0o644)
        self.assertFalse(f.finish())
        self.assertEqual(self.answers,['name'])
        self.assertTrue(f.INPUT.exists())

    def test_partial_answers_never_ready(self):
        self.existing()
        f.PROFILE.write_bytes(b'old')
        self.prompt[WD]='Profile name: partial'
        self.prompt[BOT]='Input BotToken: partial'
        self.assertFalse(f.finish(seconds=12))
        self.assertNotIn('[OK]',self.log.getvalue())
        self.assertFalse(self.answers)

    def test_bootstrap_record_mismatch(self):
        self.existing();self.staged()
        guard,rec=f.inspect_one(BOT)
        self.assertTrue(f.send_answer(guard,rec,f.TOKEN,f.credentials()))
        f.INPUT.unlink();self.staged()
        self.assertFalse(f.finish())
        self.assertEqual(self.answers,['token','name'])
        self.assertTrue(f.INPUT.exists())

    def test_detached_or_copy_mode(self):
        self.existing();self.staged()
        self.attached[BOT]=1;self.copy[WD]=1
        self.assertFalse(f.finish())
        self.assertFalse(self.answers)

    def test_detached_race(self):
        self.existing();self.staged()
        self.race=True
        self.assertFalse(f.finish())
        self.assertEqual(self.answers,['name'])
        self.assertTrue(f.INPUT.exists())

    def test_unrelated_watchdog_prompt(self):
        self.existing();self.staged()
        self.heading=False
        self.assertFalse(f.finish())
        self.assertEqual(self.answers,['token','chat'])

    def test_duplicate_pid(self):
        self.existing();self.staged()
        self.bot_busy=True
        self.assertFalse(f.finish())
        self.assertEqual(self.answers,['name'])

    def test_private_chat_and_secret(self):
        self.assertTrue(f.valid_secret(TOKEN,CHAT_ID))
        for bad in ('0','-123','01',' ',"a",CHAT_ID+'x','1'*20):
            self.assertFalse(f.valid_secret(TOKEN,bad))
        self.assertFalse(f.valid_secret('invalid',CHAT_ID))

    def test_exclusive_wizard(self):
        with f.exclusive_wizard():
            with self.assertRaises(RuntimeError):
                with f.exclusive_wizard():raise AssertionError()

    def stage_wd(self):
        p=g.DATA/'.watchdog-setup'
        p.write_text(WD_VALUE+'\n')
        p.chmod(0o600)
        return p

    def test_watchdog_new_install_with_name_and_token(self):
        self.require_wd_token=True
        token=self.stage_wd()
        self.staged()
        f.PENDING.write_text('eeeeeeee-0000-0000-0000-000000000002\n')
        self.assertTrue(f.duo())
        self.assertEqual(self.answers,['name','token','wd-token','chat'])
        self.assertFalse(token.exists() or f.wd_record().exists())
        self.assertTrue(f.finish(interactive=True))
        self.assertEqual(self.answers.count('wd-token'),1)

    def test_mid_setup_after_monitor_log_rotation(self):
        self.existing()
        self.prompt={WD:g._WD_TOKEN_PROMPT,BOT:''}
        self.rotated=True
        with patch.object(f,'choose_watchdog',return_value=WD_VALUE) as pick:
            f.prepare_inputs()
            f.prepare_inputs()
            pick.assert_called_once()
        self.assertFalse(self.answers)
        self.assertFalse(f.finish(interactive=True))
        self.assertIn('BOT_PROMPT_OBSCURED',self.log.getvalue())
        self.assertEqual(self.answers,['wd-token'])
        self.assertTrue(f.INPUT.exists())
        self.assertFalse(f.wd_record().exists())
        self.assertFalse(self.activations)
        self.prompt[BOT]='Input BotToken:'
        self.assertTrue(f.finish(interactive=True))
        self.assertEqual(self.answers,['wd-token','token','chat'])

    def test_watchdog_interrupted_no_replay(self):
        self.existing([WD]);self.prompt[WD]=g._WD_TOKEN_PROMPT
        self.wd_accepted=False
        pending=self.stage_wd()
        for _ in range(2):
            self.assertFalse(f.finish(seconds=12))
        self.assertTrue(pending.exists() and f.wd_record().exists())
        self.assertEqual(self.answers,['wd-token'])

    def test_skip_missing_bot_token_preserves_wd_setup(self):
        self.existing()
        self.prompt[WD]=g._WD_TOKEN_PROMPT
        with patch.object(f,'choose_watchdog',return_value=WD_VALUE), \
             patch.object(f,'hidden',side_effect=['bad','']):
            f.prepare_inputs()
        self.assertFalse(f.INPUT.exists())
        self.assertFalse(f.finish(interactive=True))
        self.assertEqual(self.answers,['wd-token'])
        self.assertIn('[OK] watchdog',self.log.getvalue())

    def test_prepare_retries_bad_chat_before_any_submission(self):
        self.existing()
        with patch.object(f,'choose_watchdog',return_value=WD_VALUE), \
             patch.object(f,'hidden',side_effect=[TOKEN,'-123',CHAT_ID]):
            f.prepare_inputs()
        self.assertEqual(f.credentials()[1],[TOKEN,CHAT_ID])
        self.assertEqual(f.watchdog_credentials()[1],WD_VALUE)
        self.assertFalse(self.answers)

    def test_watchdog_no_stdin_fallback_or_blank_answer(self):
        self.existing([WD]);self.prompt[WD]=g._WD_TOKEN_PROMPT
        self.assertFalse(f.finish())
        p=self.stage_wd()
        for token in ('', '1'*63, 'Z'*65, '!'*64, 'а'*64,'A'*63+' ', 'A'*63+'-', 'Z'*64+'\n'):
            p.write_text(token+'\n')
            self.assertFalse(f.finish())
            self.assertFalse(self.answers)
        p.write_text(WD_VALUE+'\n')
        p.chmod(0o644)
        self.assertFalse(f.finish())
        self.assertFalse(self.answers)

    def test_watchdog_race_and_changed_pane(self):
        self.existing([WD]);self.prompt[WD]=g._WD_TOKEN_PROMPT
        p=self.stage_wd()
        self.wd_race=True
        self.assertFalse(f.finish())
        self.assertFalse(self.answers)
        self.assertTrue(p.exists())
        self.assertFalse(f.wd_record().exists())

    def test_watchdog_cleanup_after_evidence(self):
        self.existing([WD]);self.prompt[WD]=g._WD_TOKEN_PROMPT
        self.hb=None
        p=self.stage_wd()
        self.assertFalse(f.finish(seconds=19))
        self.assertTrue(p.exists() and f.wd_record().exists())
        self.assertIn('[WAIT]',self.log.getvalue())
        self.hb=0
        self.id[WD]='%5'
        self.assertFalse(f.finish(seconds=10))
        self.assertTrue(p.exists())
        self.id[WD]='%1'
        self.assertFalse(f.finish(seconds=10))
        self.assertFalse(p.exists() or f.wd_record().exists())

    def test_watchdog_choice(self):
        for answer in ('','G','g'):
            with patch.object(f.getpass,'getpass',return_value=answer), \
                 patch.object(f,'display_watchdog') as show:
                value=f.choose_watchdog()
                self.assertRegex(value,r'^[0-9a-f]{64}$')
                show.assert_called_once_with(value)
        for answer in ('E','e'):
            with patch.object(f.getpass,'getpass',side_effect=[answer, '', '0'*63+'!',WD_VALUE]), \
                 patch.object(f,'display_watchdog',side_effect=AssertionError):
                self.assertEqual(f.choose_watchdog(),WD_VALUE)

if __name__=="__main__":unittest.main()

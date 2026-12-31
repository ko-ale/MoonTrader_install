"""Run locally with python3 -IB tests/check_notifications.py. Never call MT, systemd, tmux or Telegram."""
import io, contextlib, importlib, sys, tempfile, threading, unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
FORBIDDEN=("socket.connect","socket.getaddrinfo","subprocess.Popen","os.system","os.exec","os.kill")
def offline(event,args):
    if event in FORBIDDEN:raise AssertionError(event)
if __name__ == "__main__":
    sys.addaudithook(offline)


sys.path.insert(0, str(HERE.parent))
with patch.object(Path, 'read_text', return_value='test-boot'):
    import guardian as g

class Clock:
    now=1000.
    def time(self):return self.now+1700000000
    def monotonic(self):return self.now

class Tail:
    fault=False
    gap=False
    def __init__(self):self.lines=[]
    def poll(self):
        lines,self.lines=self.lines,[]
        return lines
    def beat(self,pid,stamp):
        self.lines.append(f"date|{stamp}|INFO|{pid}|1|CorePerformanceMonitor(14).MonitorLoop|x".encode())

def make_guard(role):
    return g.Guardian(role, "core" if role=="core" else "duo")

class Runtime:
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home=Path(tmp.name).resolve()
        data=home/"MTGuardian";data.mkdir()
        self.home=home
        self.clock=Clock()
        self.tail=Tail()
        self.alive={}
        self.status="S"
        self.chat=[]
        self.logs=io.StringIO()
        cm=contextlib.redirect_stdout(self.logs);cm.__enter__()
        self.addCleanup(cm.__exit__,None,None,None)
        self.failed=set()
        self.role="core" if self.mode=="core" else "watchdog"
        self.roles=["core"] if self.mode=="core" else ["watchdog","monitor"]
        self.settings=dict(TG_API_TOKEN="12345:mock_testing_secret",TG_CHAT_ID="-500000001 -500000001",
                           MT_CORE_SERVER_NAME="test-host",MT_CORE_DIR=str(home/"moontrader"),
                           MT_ROLE="core" if self.mode=="core" else "duo",
                           MT_DEFAULT_PROFILE_CONFIG=str(home/"default.profile"),
                           MT_CORE_ARGS="--no-update" if self.mode=="core" else "--watchdog-mode --no-update")
        (home/"default.profile").write_text("test")
        (data/"MTGuardian.settings").write_text("".join(f"{k}='{v}'\n" for k,v in self.settings.items()))
        def use(obj,key,new):
            cm=patch.object(obj,key,new)
            cm.start();self.addCleanup(cm.stop)
        use(g,"time",self.clock)
        use(g,"DATA",data)
        use(g,"HOME",home)
        use(g,"SETTINGS",data/"MTGuardian.settings")
        use(g,"STATE",data/".guardian-state.json")
        use(g,"panes",lambda key: [("p",str(p)) for p in self.pids(key)])
        use(g,"server_pid",lambda key:"567")
        use(g,"pane",lambda key:"")
        use(g,"marker",lambda rec: rec["pid"]%2==0)
        use(g,"processes",self.pids)
        use(g.Guardian,"same_program",lambda guard,pid: True)
        use(g.health,"identity",self.identity)
        use(g.health,"context",lambda pid: ("core",home))
        use(g.health,"Tails",lambda p:self.tail)
        use(g,"deliver",lambda token,chat,text: (self.chat.append(text) is None,0))
        use(g,"console_line",lambda *a,**k: ("NO_PROMPT_SEEN",None))
        def start(guard,state,**kw):
            self.invocations.append((guard.role,kw))
            self.nextpid+=1
            state["running"]=self.record(guard.role,self.nextpid)
            g.save(state,guard.key)
        use(g.Guardian,"start",start)
        self.invocations=[]
        self.nextpid=100
        for n,r in enumerate(self.roles):g.save({"running":self.record(r,20+n)},self.key(r))
        self.reload()

    def reload(self):
        self.guards={r:make_guard(r) for r in self.roles}
        self.n=g.Notices(self.settings)
        self.n._dispatch=self.n._send
        self.failed={r for r,st in self.n.engine.data["roles"].items() if "check_failed" in st["open"]}
    def key(self,r):return r if r!="core" else None
    def identity(self,p):
        if p not in self.alive:raise ProcessLookupError()
        return p*10,self.status
    def pids(self,key):
        return sorted(p for p,r in self.alive.items() if r==(key or "core"))
    def record(self,r,p):
        self.alive[p]=r
        return dict(role=r,pid=p,start=p*10,boot=g.BOOT,since=self.clock.time()-600,server=567)
    def tick(self,t,*roles,beat=None):
        self.clock.now=t+1000.
        if beat is not None:self.tail.beat(self.pids(self.key(self.role))[0],beat)
        seen=len(self.chat)
        g.watch_cycle([self.guards[r] for r in (roles or [self.role])],self.failed,self.n)
        self.assertFalse(self.n.fault,self.logs.getvalue())
        for s in self.chat:
            self.assertEqual(s.splitlines()[0],"test-host")
            self.assertNotRegex(s,r"old_pid|PID|WARN|attempt|RESTART|delayed|MARKER|\.service|mock_testing_secret")
        return [s.partition("\n")[2] for s in self.chat[seen:]]
    @property
    def label(self):return g.NAMES[self.role]

    def test_heartbeat_with_real_observer(self):
        self.assertEqual(self.tick(0),[])
        self.assertEqual(self.tick(119),[])
        self.assertEqual(self.tick(120),["🔘 "+self.label+" no heartbeat yet"])
        self.assertEqual(self.tick(121,beat=100),["🟢 "+self.label+" works"])
        self.assertEqual(self.tick(215,beat=100),[])
        self.assertEqual(self.tick(216),["🔴 "+self.label+" inactive for 95 seconds"])
        self.assertEqual(self.tick(217,beat=101),["🟢 "+self.label+" back to work"])
        self.assertEqual(self.tick(218),[])
        self.assertEqual(len(self.chat),4)
        self.assertIn("INFO FIRST_HEARTBEAT",self.logs.getvalue())

    def test_reload_storage_distinct_signals_and_private_state(self):
        self.tick(0,beat=100)
        path=self.n.path
        self.assertEqual(path.stat().st_mode & 0o777,0o600)
        self.assertNotIn("-50000000",path.read_text())
        self.assertNotIn("mock_testing_secret",path.read_text())
        original=g.state_file(self.key(self.role)).read_bytes()
        self.assertEqual(self.tick(95),["🔴 "+self.label+" inactive for 95 seconds"])
        self.tick(98);self.reload()
        self.assertEqual(self.tick(99,beat=100),[])
        self.assertEqual(self.tick(100,beat=101),["🟢 "+self.label+" back to work"])
        self.assertEqual(g.state_file(self.key(self.role)).read_bytes(),original)

    def test_fresh_evidence_after_reload_for_stability(self):
        self.alive.pop(20)
        self.assertEqual(self.tick(0),["🔴 "+self.label+" stopped"])
        self.tick(3,beat=3)
        self.tick(68,beat=68)
        self.reload()
        self.assertEqual(self.tick(123),[])
        self.assertEqual(self.tick(124,beat=68),[])
        self.assertEqual(self.tick(125,beat=125),["🟢 "+self.label+" back to work"])

    def test_notification_idle_flush(self):
        self.tick(0)
        self.tick(120)
        with patch.object(self.clock,"sleep",create=True):
            self.n.sleep_and_ack(3)
        self.assertFalse(self.n.busy)
        self.reload()
        self.assertEqual(self.tick(123),[])
        self.assertEqual(self.tick(125,beat=123),["🟢 "+self.label+" works"])

    def test_deadlines_after_log_failure(self):
        self.tail.fault=True
        self.assertEqual(self.tick(0),["🟠 Cannot check "+self.label+" heartbeat"])
        self.assertEqual(self.tick(121),[])
        self.tail.fault=False
        self.assertEqual(self.tick(124),["🔘 "+self.label+" no heartbeat yet"])
        self.assertEqual(self.tick(125,beat=155),["🟢 "+self.label+" works"])
        self.tail.fault=True
        self.assertEqual(self.tick(130),["🟠 Cannot check "+self.label+" heartbeat"])
        self.assertEqual(self.tick(225),[])
        self.tail.fault=False
        self.assertEqual(self.tick(230),["🔴 "+self.label+" inactive for 95 seconds"])
        self.assertEqual(self.tick(235,beat=165),["🟢 "+self.label+" back to work"])

    def test_observer_failure_and_reload(self):
        with patch.object(self.guards[self.role],"step",side_effect=RuntimeError("secret")):
            self.assertEqual(self.tick(1),["🔴 Guardian cannot check "+self.label])
            self.assertEqual(self.tick(2),[])
        self.reload()
        self.assertEqual(self.tick(3),["🟢 Guardian checks resumed"])
        self.assertEqual(self.tick(6),[])

    def test_manual_stop(self):
        self.tick(0,beat=1)
        self.tick(95)
        key=self.key(self.role)
        state=g.read_state(key);state["running"]["stopping"]=self.clock.time()
        g.save(state,key)
        self.alive.pop(20)
        self.assertEqual(self.tick(96),[])
        self.assertFalse(g.read_state(key).get("running"))
        self.assertFalse(self.n.engine.data["roles"][self.role]["open"])
        self.assertEqual(self.invocations,[])

    def test_delivery_offline_429_and_retry(self):
        with patch.object(g,"deliver",return_value=(False,40)) as fn:
            self.tick(0)
            self.tick(120);self.tick(123)
            self.assertEqual(fn.call_count,1)
        self.reload()
        self.assertEqual(self.tick(125,beat=125),[])
        self.assertEqual(self.tick(162),[])
        self.assertEqual(self.tick(163),["🟠 "+self.label+" outage resolved"])

    def test_network_off_thread(self):
        entered=threading.Event()
        end=threading.Event()
        def fake_send(*args):
            entered.set()
            end.wait(3)
            return True,0
        with patch.object(g,"deliver",side_effect=fake_send):
            del self.n._dispatch
            self.tick(0)
            try:
                self.tick(120)
                self.assertTrue(entered.wait(1))
                self.assertTrue(self.n.busy)
                self.tick(123,beat=123)
                self.assertIn("INFO FIRST_HEARTBEAT",self.logs.getvalue())
                self.assertTrue(self.n.busy)
            finally:end.set()
            self.n.answers.get(timeout=2)

    def test_corrupt_storage_kept_separate(self):
        self.n.path.write_text("broken")
        self.reload()
        self.assertTrue(self.n.save_error)
        self.assertEqual(self.tick(0),[])
        self.assertEqual(self.tick(120),["🔘 "+self.label+" no heartbeat yet"])
        self.assertEqual(self.n.path.read_text(),"broken")
        self.assertEqual(self.invocations,[])

class CoreRuntime(Runtime, unittest.TestCase):
    mode = "core"

    def test_core_invalid_state_blocks_launch(self):
        self.alive.clear()
        g.save({"running": {"pid": 20, "role": "core"}}, None)
        self.assertEqual(self.tick(1),["🔴 Check MTCore startup"])
        self.assertEqual(self.tick(4),[])
        self.assertFalse(self.invocations)

    def test_core_missing_profile_does_not_trigger_a_launch(self):
        self.alive.clear()
        (self.home/"default.profile").unlink()
        self.assertEqual(self.tick(0),["🔴 MTCore needs a profile"])
        self.assertFalse(self.invocations)
        (self.home/"default.profile").write_text("test")
        self.tick(3)
        self.assertEqual(self.invocations,[("core", {"auto":True,"no_update":True})])

    def test_recovery_hold_and_restart_through_real_step(self):
        self.tick(0,beat=1)
        events=[]
        stamps=[1,14,115,601,649,715,1202]
        holds=[126,161,341,531,727,1001]
        for t in sorted(stamps+holds):
            self.alive.clear()
            if t in holds:self.reload()
            events+=self.tick(t)
            events+=self.tick(t+1)
            if t in stamps:events+=self.tick(t+7,beat=t+5)
        self.assertEqual(len(self.invocations),7)
        self.assertEqual(self.logs.getvalue().count('waiting for a free attempt'),6)
        self.assertEqual(events,["🔴 MTCore stopped"])
        self.assertEqual(self.tick(1280,beat=1280),[])
        self.assertEqual(self.tick(1322),[])
        self.assertEqual(self.tick(1323),["🟢 MTCore back to work"])
        self.assertEqual(len(g.read_state()["restarts"]),3)
        self.assertEqual(len(self.chat),2)


class DuoRuntime(Runtime, unittest.TestCase):
    mode = "duo"

    def test_duo_pair_merge_and_no_green_bot_from_pid(self):
        self.alive.clear()
        self.assertEqual(self.tick(1,*self.roles),["🔴 Watchdog stopped\n🔴 BotClient stopped"])
        self.assertEqual(self.tick(2,*self.roles),[])
        p=self.home/".config/bot-client/data/default.profile"
        p.parent.mkdir(parents=True)
        p.write_text("test")
        self.assertEqual(self.tick(5,*self.roles),[])
        self.assertEqual(self.tick(121,"monitor"),[])
        self.assertEqual(self.tick(122,"monitor"),["🟠 Check BotClient in Telegram"])
        self.assertEqual(self.tick(125,"monitor"),[])


    def test_bot_restart_chain_is_one_incident(self):
        p=self.home/".config/bot-client/data/default.profile"
        p.parent.mkdir(parents=True)
        p.write_text("test")
        for t in (0,10,20):
            self.alive.pop(self.pids("monitor")[0])
            self.tick(t,"monitor")
            self.tick(t+3,"monitor")
        self.assertEqual(self.chat,["test-host\n🔴 BotClient stopped"])
        self.assertEqual(self.tick(142,"monitor"),[])
        self.assertEqual(self.tick(143,"monitor"),["🟠 Check BotClient in Telegram"])


    def test_duo_prompt_during_and_after_wizard(self):
        with patch.object(g,"console_line",return_value=("NEEDS_BOT_TOKEN",None)):
            with patch.object(g,"_duo_setup_active",return_value=True):
                self.assertEqual(self.tick(0,"monitor"),[])
            with patch.object(g,"_duo_setup_active",return_value=False):
                self.assertEqual(self.tick(15,"monitor"),["🟠 Finish BotClient setup"])
                self.assertEqual(self.tick(30,"monitor"),[])
        with patch.object(g,"console_line",return_value=("NEEDS_CHAT_ID",None)), \
             patch.object(g,"_duo_setup_active",return_value=False):
            self.assertEqual(self.tick(45,"monitor"),[])


    def test_missing_bot_profile_prompt(self):
        with patch.object(g,"console_line",return_value=("NEEDS_BOT_TOKEN","%1")), \
             patch.object(g,"_duo_setup_active",return_value=False):
            self.assertEqual(self.tick(0,"monitor"),["🟠 Finish BotClient setup"])
            self.assertEqual(self.tick(3,"monitor"),[])  # persist delivery ack
            self.reload()
            self.assertEqual(self.tick(123,"monitor"),[])

    def test_duo_retry_budgets_are_independent_across_reload(self):
        for role in self.roles:
            state = g.read_state(role)
            self.alive.pop(state["running"]["pid"])
            if role == "watchdog":
                state["restarts"] = [self.clock.time()] * 3
            g.save(state, role)
        self.tick(1,*self.roles)
        self.assertEqual(self.invocations, [("monitor", {"auto": True})])
        self.assertEqual(self.tick(4,*self.roles),[])  # persist delivery ack
        self.reload()
        self.tick(599, "watchdog")
        self.assertEqual(len(self.invocations), 1)
        self.tick(600, "watchdog")
        self.assertEqual(self.invocations[-1], ("watchdog", {"auto": True}))
        self.assertEqual(len(g.read_state("watchdog")["restarts"]), 1)
        self.assertEqual(len(g.read_state("monitor")["restarts"]), 1)
        self.assertEqual(len(self.chat), 1)

    def test_duo_pending(self):
        role="monitor"
        state=g.read_state(role)
        self.alive.pop(21)
        state['restarts']=[self.clock.time()]*3
        g.save(state,role)
        self.assertEqual(self.tick(1,role),["🔴 BotClient stopped"])
        self.assertEqual(self.tick(4,role),[])
        self.reload()
        self.assertEqual(self.tick(7,role),[])
        self.assertEqual(self.n.engine.data["roles"][role]["open"]["outage"]["code"],
                         "exit")


class Transport(unittest.TestCase):
    def test_actual_http_handler(self):
        error=HTTPError('mock',429,"busy",{},io.BytesIO(b'{"parameters":{"retry_after":29}}'))
        with patch.object(g.urllib.request,"build_opener") as builder:
            builder.return_value.open.side_effect=error
            self.assertEqual(g.deliver("12345:mock","123","message"),(False,29))
            builder.return_value.open.side_effect=OSError("test")
            self.assertEqual(g.deliver("12345:mock","123","message"),(False,0))
            builder.return_value.open.side_effect=None
            builder.return_value.open.return_value=io.BytesIO(b'{"ok":true}')
            self.assertEqual(g.deliver("12345:mock","123","message"),(True,0))

if __name__ == "__main__":
    modules = [importlib.import_module("test_alerts"), importlib.import_module("test_events"),
               sys.modules[__name__]]
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromModule(m) for m in modules)
    if not unittest.TextTestRunner().run(suite).wasSuccessful():
        sys.exit(1)

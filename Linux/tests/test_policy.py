"""Offline regression tests. No real service, package or policy actions. Run python3 -IB test_policy.py"""
import contextlib, io, os, stat, sys, tempfile, types, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import policy as p


class Policy(unittest.TestCase):
    def setUp(self):
        stack=contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root=Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.log=stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.calls=[]
        self.fail=None
        self.bad_config=False
        self.delays=0
        self.executed=0
        self.dependency=False
        self.now=0
        self.modes={x:'enabled' for x in p.TIMERS}
        self.active={x:'active' for x in p.TIMERS}
        self.orig_trusted=p.trusted
        self.real_run=p.run
        stack.enter_context(patch.object(os,'geteuid',return_value=0))
        stack.enter_context(patch.object(p,'P',self.remap))
        stack.enter_context(patch.object(p,'NR',self.remap(p.NR)))
        stack.enter_context(patch.object(p,'APT',self.remap(p.APT)))
        stack.enter_context(patch.object(p,'SYSTEM',self.remap(p.SYSTEM)))
        stack.enter_context(patch.object(p,'time',types.SimpleNamespace(monotonic=lambda:self.now,sleep=self.sleep)))
        stack.enter_context(patch.object(p,'run',self.run_cmd))
        stack.enter_context(patch.object(p,'trusted',self.trusted))
        self.raw_lstat=Path.lstat
        raw=self.raw_lstat
        root=self.root
        def lstat(path):
            result=raw(path)
            if path==root or root in path.parents:
                return os.stat_result((*result[:4],0,*result[5:]))
            return result
        stack.enter_context(patch.object(Path,'lstat',lstat))
        p.APT.parent.mkdir(parents=True)
        p.SYSTEM.mkdir(parents=True)
        self.put('/usr/lib/os-release','ID=ubuntu\nVERSION_ID="24.04"\n')
        self.put('/proc/locks','')

    def sleep(self,delay):
        self.now+=delay

    def trusted(self,path,directory=False):
        if path==self.root or self.root in path.parents:self.orig_trusted(path,directory)
        else:self.assertIn(path,self.root.parents)

    def remap(self,path):
        path=Path(path)
        return path if path==self.root or self.root in path.parents else self.root/str(path).lstrip('/')

    def put(self,path,data):
        path=self.remap(path)
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(data)
        path.chmod(0o644)
        return path

    def package(self):
        self.put('/usr/sbin/needrestart','fake')
        self.put('/etc/needrestart/needrestart.conf','foreach my $fn (sort </etc/needrestart/conf.d/*.conf>) { }')
        p.NR.parent.mkdir(parents=True,exist_ok=True)

    def run_cmd(self,args,data=None):
        self.calls.append(args)
        if args[0]=='/usr/bin/perl':
            self.assertEqual(args,['/usr/bin/perl','-T','-'])
            return self.real_run(args,data)
        if args[0]=='/usr/bin/apt-config':
            self.assertEqual(args[1],'shell')
            self.assertEqual(args[3::2],['APT::Periodic::Enable','APT::Periodic::Update-Package-Lists','APT::Periodic::Unattended-Upgrade'])
            return "enable='0'\nlists='0'\ninstall='%d'\n"%self.bad_config
        self.assertEqual(args[0],p.CTL)
        op,name=args[1:3]
        if name.endswith('.service'):
            self.assertIn(name,('apt-daily.service','apt-daily-upgrade.service'))
            self.assertEqual(op,'show')
            if self.delays:
                self.delays-=1
                return "ActiveState=activating\n"
            return "ActiveState=inactive\n"
        self.assertIn(name,p.TIMERS)
        path=p.SYSTEM/name
        if self.fail==(op,name):
            self.fail=None
            raise RuntimeError('simulated failure')
        if op=='show':
            masked=path.is_symlink() and os.readlink(path)=='/dev/null'
            return ('LoadState='+('masked' if masked else 'loaded')+'\nUnitFileState='+
                    ('masked' if masked else self.modes[name])+'\nActiveState='+self.active[name]+'\n'+
                    ('PropagatesStopTo=unexpected.service\n' if self.dependency else ''))
        if op=='stop':self.active[name]='inactive'
        elif op=='start':self.active[name]='active'
        elif op=='mask':path.symlink_to('/dev/null')
        elif op=='unmask':path.unlink()
        else:raise AssertionError(op)
        return ''

    def writes(self):
        return [(args[1],args[2]) for args in self.calls if args[0]==p.CTL and args[1]!='show']

    def test_new(self):
        p.prepare()
        self.assertEqual(p.NR.read_bytes(),p.NRC)
        self.assertEqual(p.APT.read_bytes(),p.APTC)
        self.assertEqual(p.APT.stat().st_mode&0o777,0o644)
        self.assertEqual(p.NR.stat().st_mode&0o777,0o644)
        self.assertEqual(self.writes(),[(op,n) for n in p.TIMERS for op in ('stop','mask')])
        self.assertRaises(RuntimeError,p.verify)
        self.package()
        p.verify()
        before=[x.stat().st_ino for x in (p.NR,p.APT)]
        self.calls.clear()
        p.prepare()
        p.verify()
        self.assertEqual(self.writes(),[])
        self.assertEqual(before,[x.stat().st_ino for x in (p.NR,p.APT)])

    def test_wrong_os(self):
        self.put('/usr/lib/os-release','ID=debian\nVERSION_ID="12"\n')
        self.assertRaises(RuntimeError,p.prepare)
        self.assertEqual(self.calls,[])

    def test_existing_install(self):
        self.put('/etc/moontrader/install.json','{}')
        self.assertRaises(RuntimeError,p.prepare)
        self.assertEqual(self.calls,[])

    def test_existing_duo(self):
        self.put('/etc/moontrader/install.json','{}')
        self.assertEqual(p.apply(),[])
        self.package()
        new=p.apply()
        self.assertEqual(len(new),1)
        self.assertEqual(p.apply(),[])
        p.rollback(new)
        self.assertFalse(p.NR.exists())
        self.assertFalse(p.APT.exists())
        self.assertFalse(self.writes())

    def test_custom_apt(self):
        self.put(p.APT,'mine')
        self.assertRaises(RuntimeError,p.prepare)
        self.assertEqual(p.APT.read_text(),'mine')
        self.assertFalse(self.writes())

    def test_custom_nr(self):
        self.put(p.NR,'local')
        self.assertRaises(RuntimeError,p.prepare)
        self.assertEqual(p.NR.read_text(),'local')
        self.assertFalse(self.writes())

    def test_custom_nr_other_file(self):
        self.put(p.NR.parent/'10-manual.conf','mtguardian')
        self.assertRaises(RuntimeError,p.prepare)
        self.assertFalse(self.writes())

    def test_other_nr_inactive_comment(self):
        self.put(p.NR.parent/'10-manual.conf','# mtguardian')
        p.prepare()
        self.assertEqual(p.NR.read_bytes(),p.NRC)

    def test_include_missing(self):
        self.package()
        self.put(p.NR.parent.parent/'needrestart.conf','# conf.d/*.conf\n')
        self.assertRaises(RuntimeError,p.prepare)
        self.assertFalse(self.writes())

    def test_unsafe_dir(self):
        p.APT.parent.chmod(0o777)
        self.assertRaises(RuntimeError,p.prepare)
        self.assertFalse(self.writes())

    def test_unsafe_link(self):
        p.NR.parent.parent.symlink_to(self.root)
        self.assertRaises(RuntimeError,p.prepare)
        self.assertFalse(self.writes())

    def test_unknown_dependency(self):
        self.dependency=True
        self.assertRaises(RuntimeError,p.prepare)
        self.assertFalse(self.writes())
        self.assertFalse(p.NR.parent.parent.exists())

    def test_busy_then_idle(self):
        self.delays=2
        p.prepare()
        self.assertEqual(self.now,10)
        self.assertEqual(p.APT.read_bytes(),p.APTC)

    def test_dpkg_locked(self):
        x=self.put('/var/lib/dpkg/lock','').stat()
        self.put('/proc/locks','1: POSIX ADVISORY WRITE 555 %02x:%02x:%s 0 EOF\n'%(os.major(x.st_dev),os.minor(x.st_dev),x.st_ino))
        self.assertTrue(p.package_busy())
        self.put('/proc/locks','')
        self.assertFalse(p.package_busy())

    def test_timeout(self):
        self.delays=500
        self.assertRaises(RuntimeError,p.prepare)
        self.assertEqual(self.now,1800)
        self.assertFalse(p.NR.exists())
        self.assertFalse(p.APT.exists())
        for n in p.TIMERS:self.assertEqual(p.timer(n),('enabled','active'))

    def test_mask_failure(self):
        self.fail=('mask',p.TIMERS[1])
        self.assertRaises(RuntimeError,p.prepare)
        self.assertFalse(p.NR.exists())
        self.assertFalse(p.APT.exists())
        for n in p.TIMERS:self.assertEqual(p.timer(n),('enabled','active'))

    def test_apt_override(self):
        self.bad_config=True
        self.assertRaises(RuntimeError,p.prepare)
        self.assertFalse(p.NR.exists())
        self.assertFalse(p.APT.exists())
        for n in p.TIMERS:self.assertEqual(p.timer(n),('enabled','active'))

    def test_existing_mask_and_preexisting_rule(self):
        a,b=p.TIMERS
        (p.SYSTEM/a).symlink_to('/dev/null')
        self.active[a]='inactive'
        self.active[b]='inactive'
        self.modes[b]='disabled'
        self.put(p.NR,p.NRC.decode())
        self.bad_config=True
        self.assertRaises(RuntimeError,p.prepare)
        self.assertEqual(p.NR.read_bytes(),p.NRC)
        self.assertEqual(self.writes(),[('mask',b),('unmask',b)])
        self.assertEqual(p.timer(a),('masked','inactive'))
        self.assertEqual(p.timer(b),('disabled','inactive'))

    def test_verify_rejects_reenabled_timer(self):
        self.package()
        p.prepare()
        (p.SYSTEM/p.TIMERS[0]).unlink()
        self.calls.clear()
        self.assertRaises(RuntimeError,p.verify)
        self.assertFalse(self.writes())

    def test_changed_during_rollback(self):
        self.package()
        changes=p.apply()
        self.put(p.NR,'changed')
        p.rollback(changes)
        self.assertEqual(p.NR.read_text(),'changed')

if __name__=='__main__':unittest.main()

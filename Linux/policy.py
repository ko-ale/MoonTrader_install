"""APT and needrestart policy for fresh Ubuntu 24.04 installations. In-place upgrades leave it unchanged."""
import os, re, stat, subprocess, sys, tempfile, time
from pathlib import Path as P

NR = P('/etc/needrestart/conf.d/90-moontrader-sessions.conf')
NRC = b"""# MoonTrader: defer needrestart only. Schedule a controlled restart after security fixes.
$nrconf{override_rc}{qr(^(?:mtguardian|moontrader-session(?:-watchdog|-monitor)?)\\.service$)} = 0;
1;
"""
APT = P('/etc/apt/apt.conf.d/99zz-moontrader-manual-updates')
APTC = b"""// MoonTrader manual maintenance. Run security updates during a planned window.
APT::Periodic::Enable "0";
APT::Periodic::Update-Package-Lists "0";
APT::Periodic::Unattended-Upgrade "0";
"""
TIMERS = ('apt-daily.timer','apt-daily-upgrade.timer')
SYSTEM = P('/etc/systemd/system')
CTL = '/usr/bin/systemctl'
ENV = {'LC_ALL':'C','PATH':'/usr/sbin:/usr/bin:/sbin:/bin','HOME':'/root'}
LOCKS = ('/var/lib/dpkg/lock','/var/lib/dpkg/lock-frontend','/var/lib/apt/lists/lock',
         '/var/cache/apt/archives/lock','/run/unattended-upgrades.lock')


def check(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def trusted(p, directory=False):
    st = p.lstat()
    check(st.st_uid == 0 and not st.st_mode & 0o022 and
          (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1),
          'Check owner, type and permissions of ' + str(p))


def same(p, body):
    for d in reversed(p.parents):
        trusted(d, True)
    if not os.path.lexists(p):
        return False
    trusted(p)
    check(p.stat().st_size == len(body) and p.read_bytes() == body, 'Local file differs. Kept ' + str(p))
    return True


def run(args, data=None):
    r = subprocess.run(args, input=data or b'', stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=30, cwd='/', env=ENV)
    check(r.returncode == 0, 'Check ' + ' '.join(args[:3]))
    return r.stdout.decode('utf-8','replace')


def platform():
    check(os.geteuid() == 0, 'Root required')
    release = P('/usr/lib/os-release').read_text()
    check(re.search('^ID="?ubuntu"?$',release,re.M) and re.search(r'^VERSION_ID="?24\.04"?$',release,re.M),
          'Expected Ubuntu 24.04')


def perl_test():
    # Test the fixed rule only. Do not execute arbitrary local configuration.
    run(['/usr/bin/perl','-T','-'], b'our %nrconf;\n'+NRC+b'''
my @r=keys %{$nrconf{override_rc}};
die unless @r==1 && $nrconf{override_rc}{$r[0]}==0;
for(qw(mtguardian.service moontrader-session.service moontrader-session-watchdog.service moontrader-session-monitor.service)){die unless /$r[0]/;}
for(qw(ssh.service cron.service moontrader-session-test.service mtguardian-alt.service)){die if /$r[0]/;}
''')


def nr_files():
    available = P('/usr/sbin/needrestart').is_file()
    main = NR.parent.parent/'needrestart.conf'
    if available or os.path.lexists(main):
        trusted(main)
        check(any('conf.d/' in l and '.conf' in l and not l.lstrip().startswith('#')
                  for l in main.read_text().splitlines()),'Review needrestart.conf include')
    for f in [main,*NR.parent.glob('*.conf')]:
        if f == NR or (f == main and not os.path.lexists(main)):
            continue
        trusted(f)
        check(not any(re.search('mtguardian|moontrader',l,re.I)
                      for l in f.read_text().splitlines() if not l.lstrip().startswith('#')),
              'Existing MoonTrader policy needs review')
    perl_test()
    return available


def preflight():
    # Existing Duo upgrade branch only. It never writes APT settings or changes timers.
    platform()
    if not P('/usr/sbin/needrestart').is_file():
        return [],False
    present = same(NR,NRC)
    nr_files()
    return ([] if present else [(NR,NRC)]),True


def install(p, body):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(prefix='.mt-',dir=p.parent,delete=False) as f:
            temporary = P(f.name)
            f.write(body)
            f.flush()
            os.fchmod(f.fileno(),0o644)
            os.fsync(f.fileno())
            st = os.fstat(f.fileno())
        os.link(temporary,p,follow_symlinks=False)
        return p,st.st_dev,st.st_ino,body
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def rollback(created):
    for p,dev,ino,body in reversed(created):
        try:
            s = p.lstat()
            if (s.st_dev,s.st_ino) == (dev,ino) and same(p,body):
                p.unlink()
            else:
                print('[CHECK] Keep changed file',p)
        except Exception:
            print('[CHECK] Inspect',p)


def apply():
    created = []
    try:
        changes,available = preflight()
        for p,body in changes:
            created.append(install(p,body))
            check(same(p,body),'Failed to publish ' + str(p))
        print('[APT] Existing Duo update settings unchanged.')
        print('[NEEDRESTART]', 'MoonTrader exceptions installed.' if available else 'Package absent.')
        return created
    except BaseException:
        rollback(created)
        raise


def timer(name):
    check(name in TIMERS,'Unexpected timer')
    fields = 'LoadState,ActiveState,UnitFileState,Job,RequiredBy,BoundBy,ConsistsOf,PropagatesStopTo,RequisiteOf'
    output = run([CTL,'show',name,'-p',fields])
    d = dict(line.split('=',1) for line in output.splitlines() if '=' in line)
    enabled,active = d.get('UnitFileState'),d.get('ActiveState')
    check(enabled in ('enabled','disabled','masked') and active in ('active','inactive') and
          d.get('Job','') in ('','0') and d.get('LoadState') == ('masked' if enabled=='masked' else 'loaded'),
          'Unexpected state for '+name)
    check(not any(d.get(k) for k in ('RequiredBy','BoundBy','ConsistsOf','PropagatesStopTo','RequisiteOf')),
          'Local timer dependencies require review for ' + name)
    path = SYSTEM/name
    if enabled == 'masked':
        check(active == 'inactive' and path.is_symlink() and path.lstat().st_uid == 0 and
              os.readlink(path) == '/dev/null', 'Unexpected timer mask for '+name)
    else:
        check(not os.path.lexists(path),'Local timer unit exists for '+name)
    return enabled,active


def package_busy():
    # Check only. Never remove lock files or interrupt an in-progress transaction.
    for name in TIMERS:
        output = run([CTL,'show',name.replace('.timer','.service'),'-p','ActiveState,Job'])
        d = dict(line.split('=',1) for line in output.splitlines() if '=' in line)
        if d.get('ActiveState') not in ('inactive','failed') or d.get('Job','') not in ('','0'):
            return True
    keys = set()
    for path in LOCKS:
        try:
            s = P(path).stat()
            keys.add((os.major(s.st_dev),os.minor(s.st_dev),s.st_ino))
        except FileNotFoundError:
            continue
    for line in P('/proc/locks').read_text().splitlines():
        key = re.search(r'\s([0-9A-Fa-f]+):([0-9A-Fa-f]+):(\d+)\s',line)
        if key and (int(key[1],16),int(key[2],16),int(key[3])) in keys:
            return True
    return False


def wait_idle():
    end = time.monotonic() + 1800
    announced = False
    while package_busy():
        if not announced:
            print('[APT] Waiting for the existing package operation to finish (up to 30 minutes).',flush=True)
            announced = True
        check(time.monotonic() < end,'Package operation still running. Let it finish and retry.')
        time.sleep(5)


def verify(require_package=True):
    platform()
    check(same(APT,APTC),'Missing APT policy')
    check(same(NR,NRC),'Missing needrestart policy')
    available = nr_files()
    check(available or not require_package,'needrestart package missing after installation')
    values = run(['/usr/bin/apt-config','shell','enable','APT::Periodic::Enable',
                  'lists','APT::Periodic::Update-Package-Lists','install','APT::Periodic::Unattended-Upgrade'])
    check(sorted(values.splitlines()) == ["enable='0'","install='0'","lists='0'"],
          'APT configuration overrides the MoonTrader setting')
    for d in (*reversed(SYSTEM.parents),SYSTEM):
        trusted(d,True)
    for name in TIMERS:
        check(timer(name) == ('masked','inactive'),'Timer not disabled: '+name)
    print('[APT] Periodic tasks off. Both daily timers masked and inactive. Plan manual security updates.')
    print('[NEEDRESTART] Four MoonTrader services deferred.' if available else
          '[NEEDRESTART] Rule staged before package installation.')


def restore_timers(changed):
    for name,original in reversed(changed):
        try:
            path = SYSTEM/name
            if os.path.lexists(path):
                check(path.is_symlink() and path.lstat().st_uid == 0 and
                      os.readlink(path) == '/dev/null','Timer path changed')
                run([CTL,'unmask',name])
            now = timer(name)
            if original[1] == 'active' and now[1] == 'inactive':
                run([CTL,'start',name])
            check(timer(name) == original,'Timer state changed')
        except Exception:
            print('[CHECK] Verify original timer state', name, *original, flush=True)


def prepare():
    platform()
    check(not os.path.lexists(P('/etc/moontrader/install.json')), 'Fresh installs only')
    for d in (*reversed(SYSTEM.parents),SYSTEM):
        trusted(d,True)
    apt_present = same(APT,APTC)
    created,dirs,changed = [],[],[]
    try:
        for d in reversed(NR.parents):
            if not os.path.lexists(d):
                check(d in (NR.parent,NR.parent.parent),'Missing '+str(d))
                d.mkdir(mode=0o755)
                s = d.lstat()
                dirs.append((d,s))
                d.chmod(0o755)
            trusted(d,True)
        nr_present = same(NR,NRC)
        nr_files()
        originals = {name:timer(name) for name in TIMERS}
        # Only the timers are stopped. Leave both services and manual apt jobs alone.
        for name,original in originals.items():
            if original[0] == 'masked':
                continue
            check(timer(name) == original,'Timer changed during setup')
            changed.append((name,original))
            if original[1] == 'active':
                run([CTL,'stop',name])
            run([CTL,'mask',name])
            check(timer(name) == ('masked','inactive'),'Timer mask failed: '+name)
        wait_idle()
        if not nr_present:
            created.append(install(NR,NRC))
        if not apt_present:
            created.append(install(APT,APTC))
        verify(require_package=False)
    except BaseException:
        rollback(created)
        for d,s in reversed(dirs):
            try:
                if os.path.samestat(d.lstat(),s):
                    d.rmdir()
            except OSError:
                print('[CHECK] Kept nonempty or changed directory',d)
        restore_timers(changed)
        raise


if __name__ == '__main__':
    try:
        check(sys.argv[1:] in (['prepare'],['verify']),'Expected prepare or verify')
        if sys.argv[1] == 'prepare':
            prepare()
        else:
            verify()
    except Exception as e:
        sys.exit('[CHECK] '+(str(e) if isinstance(e,RuntimeError) else type(e).__name__))

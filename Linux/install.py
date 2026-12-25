#!/usr/bin/python3 -I
"""Interactive Linux installation, maintenance and migration."""

import fcntl
import json
import os
import platform
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import security as sec
from guardian import META, ROLES, processes

LIB = Path("/usr/local/lib/moontrader")
UNIT = Path("/etc/systemd/system/mtguardian.service")
SESSION = UNIT.with_name("moontrader-session.service")
COMMAND = Path("/usr/local/bin/MoonTrader")
LANG = 0


def tr(ru, en, uk, es):
    return [ru, en, uk, es][LANG]


def select(prompt, options, default=None):
    print("\n" + prompt)
    for i, desc in enumerate(options, 1):
        print(f"{i}. {desc}")
    while True:
        v = input(f"[{default}] > " if default else "> ").strip() or str(default)
        if v in [str(i) for i in range(1, len(options) + 1)]:
            return int(v)


def menu():
    global LANG
    LANG = select("MoonTrader • Linux", ["Русский", "English", "Українська", "Español"], 1) - 1
    return select(
        "MoonTrader",
        [
            tr(
                "Быстрая установка", "Quick installation", "Швидка інсталяція", "Instalación rápida"
            ),
            tr(
                "Своя установка",
                "Custom installation",
                "Власна інсталяція",
                "Instalación personalizada",
            ),
            tr(
                "Обновить сервер, сохранив режим",
                "Update server, preserve role",
                "Оновити сервер зі збереженням ролі",
                "Actualizar servidor y conservar rol",
            ),
            tr(
                "Обновить только Guardian",
                "Update Guardian only",
                "Оновити лише Guardian",
                "Actualizar solo Guardian",
            ),
            tr(
                "Обновить файлы программы после остановки",
                "Update stopped application",
                "Оновити зупинену програму",
                "Actualizar aplicación detenida",
            ),
            tr(
                "Настроить SSH, UFW и Fail2Ban",
                "Configure SSH, UFW and Fail2Ban",
                "Налаштувати SSH, UFW і Fail2Ban",
                "Configurar SSH, UFW y Fail2Ban",
            ),
            tr("Исправить Fail2Ban", "Repair Fail2Ban", "Відновити Fail2Ban", "Reparar Fail2Ban"),
            tr(
                "Проверить без изменений",
                "Read-only checks",
                "Перевірити без змін",
                "Verificar sin cambios",
            ),
            tr("Выход", "Exit", "Вихід", "Salir"),
        ],
    )


def pick_port(s):
    print(
        tr(
            "Сначала разреши выбранный TCP-порт и 4242/udp в облачном firewall. Оставь этот терминал открытым.",
            "Allow the selected TCP port and 4242/udp in the cloud firewall first. Keep this terminal open.",
            "Спочатку дозволь обраний TCP-порт і 4242/udp у хмарному firewall. Залиш термінал відкритим.",
            "Abre el puerto TCP elegido y 4242/udp en el firewall de la nube. Mantén abierta esta sesión.",
        )
    )
    while True:
        raw = input(
            f"SSH {s.user} → {s.port}/tcp. "
            + tr(
                "Enter оставить, либо новый порт",
                "Enter to keep, or new port",
                "Enter залишити або новий порт",
                "Intro para mantener o puerto nuevo",
            )
            + " > "
        ).strip()
        try:
            return sec.port_number(raw or s.port)
        except RuntimeError as err:
            print(err)


def apt(*args):
    subprocess.run(
        [
            "apt-get",
            "-o",
            "DPkg::Lock::Timeout=600",
            "-o",
            "Dpkg::Options::=--force-confold",
            "-y",
            "--no-remove",
            *args,
        ],
        check=True,
        stdin=subprocess.DEVNULL,
    )


def dependencies(*extra):
    apt("update")
    apt("install", "fail2ban", "python3-systemd", *extra)


def swap_if_missing():
    """Keep the original 2 GiB default on fresh servers with space to spare."""
    path = Path("/swapfile")
    fstab = Path("/etc/fstab")
    if (
        len(Path("/proc/swaps").read_text().splitlines()) > 1
        or path.exists()
        or path.is_symlink()
        or re.search(r"^\s*[^#\s]\S*\s+\S+\s+swap\s", fstab.read_text(), re.M)
        or shutil.disk_usage("/").free < 6 * 1024**3
    ):
        return
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                os.posix_fallocate(f.fileno(), 0, 2 * 1024**3)
            sec.run("mkswap", str(path))
            sec.run("swapon", str(path))
        except (OSError, subprocess.CalledProcessError):
            path.unlink()
            raise
        sec.backup([fstab])
        with fstab.open("a") as f:
            f.write("\n/swapfile none swap sw,nofail 0 0\n")
    except (OSError, subprocess.SubprocessError) as err:
        print("WARNING / verify swap manually", err)


def secure(s):
    sec.require(
        not sec.active("netfilter-persistent") and not sec.active("firewalld"),
        "Existing firewall manager. Review migration to UFW manually first.",
    )
    port = pick_port(s)
    dependencies("ufw")
    sec.harden(
        s,
        port,
        4242,
        tr(
            "В течение пяти минут войди по ключу в другом терминале и выполни команду подтверждения. Без подтверждения SSH и UFW откатятся.",
            "Within five minutes sign in by key in a second terminal and run the confirmation command. Otherwise SSH and UFW roll back.",
            "Упродовж п’яти хвилин увійди за ключем в іншому терміналі та підтвердь. Інакше SSH і UFW буде відновлено.",
            "En cinco minutos entra con clave en otra terminal y confirma. Si no, se restaurarán SSH y UFW.",
        ),
    )
    sec.fail2ban(port)


def session_unit(user):
    return (
        sec.HEADER
        + f"""[Unit]
Description=MoonTrader isolated tmux server
After=local-fs.target

[Service]
Type=oneshot
User={user}
WorkingDirectory=~
UMask=0077
RemainAfterExit=yes
ExecStart=/usr/bin/tmux -L moontrader -f /dev/null new-session -d -s base /usr/bin/sleep infinity

[Install]
WantedBy=multi-user.target
"""
    )


def guardian_unit(user):
    return (
        sec.HEADER
        + f"""[Unit]
Description=MoonTrader Guardian
Wants=network-online.target moontrader-session.service
After=network-online.target moontrader-session.service

[Service]
User={user}
WorkingDirectory=~
UMask=0077
ExecStart=/usr/bin/python3 -I -u {LIB}/guardian.py --watch
Restart=on-failure
RestartSec=10
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
"""
    )


def operator(user, opts):
    # The bootstrap directory contains verified, public code only. Secrets travel on stdin.
    cmd = ["/usr/bin/python3", "-I", str(HERE / "release.py")]
    if user != "root":
        cmd = ["/usr/sbin/runuser", "-u", user, "--", *cmd]
    return subprocess.run(
        cmd, text=True, input=json.dumps(opts), stdout=subprocess.PIPE, check=True
    ).stdout


def role():
    return list(ROLES)[select(tr("Роль", "Role", "Роль", "Rol"), list(ROLES.values())) - 1]


def settings(selected):
    name = (
        input(
            tr("Имя сервера", "Server name", "Назва сервера", "Nombre del servidor")
            + " ["
            + platform.node()
            + "] > "
        ).strip()
        or platform.node()
    )
    print(
        tr(
            "Уведомления Guardian. Enter пропустить. BotClient настраивается отдельно.",
            "Guardian alerts. Enter to skip. Configure BotClient separately.",
            "Сповіщення Guardian. Enter пропустити. BotClient налаштовується окремо.",
            "Avisos de Guardian. Intro para omitir. BotClient se configura por separado.",
        )
    )
    token = input("Telegram token > ").strip()
    chat = input("Telegram Chat ID > ").strip() if token else ""
    sec.require(
        not token
        or (re.fullmatch(r"[0-9]+:[\w-]+", token) and re.fullmatch(r"-?\d+( +-?\d+)*", chat)),
        "Invalid Telegram token or chat ID",
    )
    return dict(name=name, token=token, chat=chat, role=selected)


def read_meta():
    return json.loads(META.read_text()) if META.exists() else None


def plan(s, mode):
    current = read_meta()
    user = current["user"] if current else s.user
    sec.require(
        re.fullmatch(r"[A-Za-z_][A-Za-z_0-9.-]*", user) and pwd.getpwnam(user),
        "Invalid installation owner",
    )
    info = json.loads(operator(user, {"action": "probe"}))
    new = mode in (1, 2)
    if new:
        sec.require(
            not current and not info["settings"] and not info["binary"],
            "Existing installation. Use update.",
        )
        meta = dict(user=user, role=role(), guardian=True)
        if mode == 2:
            meta["guardian"] = select("Guardian", ["ON", "OFF"], 1) == 1
    elif current:
        sec.require(
            info["settings"] and info["role"] == current["role"],
            "Missing settings or changed role. Review manually.",
        )
        meta = current
    else:
        sec.require(info["binary"], "No installation for this SSH user")
        selected = info["role"] or role()
        meta = dict(user=user, role=selected, guardian=True)
    sec.require(meta["role"] in ROLES, "Unknown role")
    print(f"{user} / {ROLES[meta['role']]} / Guardian {'ON' if meta['guardian'] else 'OFF'}")
    opts = {"action": "binary" if new or mode == 5 else "settings", "role": meta["role"]}
    if not info["settings"]:
        if meta["guardian"]:
            opts.update(settings(meta["role"]))
        else:
            opts.update(name=platform.node(), token="", chat="")
    if mode == 2:
        opts["url"] = input("HTTPS .tar.xz [MoonTrader CDN] > ").strip().replace("?dl=0", "?dl=1")
        sec.require(not opts["url"] or opts["url"].startswith("https://"), "Use HTTPS")
    sec.require(
        not (processes() and (not current or mode == 5)),
        "Stop the application before migration or binary update. No stop performed.",
    )
    return meta, opts


def install_services(meta):
    user = meta["user"]
    legacy = UNIT.exists() and not UNIT.read_text().startswith(sec.HEADER)
    sec.require(
        not legacy or ("MTGuardian" in UNIT.read_text() and not processes()),
        "Review existing Guardian unit",
    )
    sec.require(
        not SESSION.exists() or SESSION.read_text().startswith(sec.HEADER), "Custom session unit"
    )
    sec.require(
        not COMMAND.exists() or str(LIB / "guardian.py") in COMMAND.read_text(),
        "Custom MoonTrader launcher",
    )
    files = [UNIT, SESSION, META, COMMAND, LIB / "guardian.py", LIB / "mt_health.py"]
    was_enabled = (
        sec.run("systemctl", "is-enabled", "mtguardian", check=False, stderr=subprocess.DEVNULL)
        == "enabled"
    )
    running = sec.active("mtguardian")
    backup = sec.backup(files)
    try:
        if legacy and running:
            sec.run("systemctl", "stop", "mtguardian")
        LIB.mkdir(parents=True, exist_ok=True)
        LIB.chmod(0o755)
        META.parent.mkdir(exist_ok=True)
        META.parent.chmod(0o755)
        for p in (LIB / "guardian.py", LIB / "mt_health.py"):
            sec.atomic(p, (HERE / p.name).read_text(), 0o644)
        sec.atomic(META, json.dumps(meta) + "\n", 0o644)
        sec.atomic(UNIT, guardian_unit(user), 0o644)
        sec.atomic(SESSION, session_unit(user), 0o644)
        sec.atomic(COMMAND, f'#!/bin/sh\nexec /usr/bin/python3 -I {LIB}/guardian.py "$@"\n', 0o755)
        sec.run("systemctl", "daemon-reload")
        sec.run("systemctl", "enable", "--now", SESSION.name)
        if meta["guardian"]:
            sec.run("systemctl", "enable", UNIT.name)
            sec.run("systemctl", "restart", UNIT.name)
            sec.require(sec.active(UNIT.name), "Guardian inactive")
        else:
            sec.run("systemctl", "disable", "--now", UNIT.name)
        old = Path("/usr/bin/MoonTrader")
        if old.is_symlink() and os.readlink(old) == str(
            Path(pwd.getpwnam(user).pw_dir) / "moontrader/start_mt.sh"
        ):
            # A cached /usr/bin path must not execute a user-writable legacy script as root.
            with tempfile.TemporaryDirectory(dir=old.parent) as tmp:
                link = Path(tmp) / old.name
                link.symlink_to(COMMAND)
                link.replace(old)
    except BaseException:
        for unit in (UNIT, SESSION):
            if not (backup / unit.name).exists() and unit.exists():
                sec.run("systemctl", "disable", "--now", unit.name, check=False)
        sec.restore(backup, files)
        sec.run("systemctl", "daemon-reload")
        if UNIT.exists():
            sec.run("systemctl", "enable" if was_enabled else "disable", UNIT.name, check=False)
            sec.run("systemctl", "restart" if running else "stop", UNIT.name, check=False)
        raise


def maintenance(s, mode):
    if mode == 8:
        sec.verify_ssh(s, s.port)
        sec.require(sec.fw_ok(s.port, 4242), "UFW policy or ports")
        sec.check_jail(s.port)
        current = read_meta()
        if current:
            sec.require(sec.active(SESSION.name), "tmux service inactive")
            if current["guardian"]:
                sec.require(sec.active(UNIT.name), "Guardian inactive")
            subprocess.run([COMMAND, "--status"], check=True)
        return
    if mode == 7:
        dependencies()
        sec.fail2ban(s.port)
        return
    if mode == 6:
        secure(s)
        return
    meta, opts = plan(s, mode)
    if mode in (1, 2):
        secure(s)
        swap_if_missing()
        apt(
            "install",
            "tmux",
            "libtommath1",
            "libncurses6",
            "xz-utils",
            "dmidecode",
            "psmisc",
            "ca-certificates",
            "mc",
            "screen",
            "htop",
            "p7zip-full",
            "git",
        )
        if not (sec.active("chrony") or sec.active("systemd-timesyncd") or sec.active("ntp")):
            apt("install", "chrony")
    elif mode == 3:
        # Keep the existing SSH/firewall manager and all user-owned files on updates.
        sec.verify_ssh(s, s.port)
        dependencies("tmux")
        apt("upgrade")
        sec.fail2ban(s.port)
    result = operator(meta["user"], opts)
    if result:
        print(result.strip())
    install_services(meta)
    if mode in (1, 2, 5):
        print(
            tr(
                "Первый запуск вручную",
                "First launch is manual",
                "Перший запуск вручну",
                "Primer inicio manual",
            ),
            "→ MoonTrader  |  Ctrl+B, D  |  MoonTrader --attach  |  MoonTrader --status",
        )
    else:
        subprocess.run([COMMAND, "--status"], check=True)


def main():
    sec.require(os.geteuid() == 0, "root required")
    os.environ.update(
        PATH="/usr/sbin:/usr/bin:/sbin:/bin",
        LC_ALL="C",
        DEBIAN_FRONTEND="noninteractive",
        NEEDRESTART_MODE="l",
    )
    os.umask(0o022)
    sec.require(
        platform.machine() in ("x86_64", "aarch64")
        and Path("/run/systemd/system").exists()
        and Path("/etc/debian_version").exists(),
        "Debian/Ubuntu with systemd required",
    )
    mode = menu()
    if mode == 9:
        return
    s = sec.session()
    print(f"SSH OK / {s.user} / {s.port}/tcp")
    with open("/run/moontrader-install.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        maintenance(s, mode)
    print("OK")
    if Path("/run/reboot-required").exists():
        print(
            tr(
                "Система запрашивает перезагрузку. Запланируй её вручную.",
                "System requests reboot. Schedule it manually.",
                "Система потребує перезавантаження. Заплануй його вручну.",
                "El sistema solicita reiniciar. Programa el reinicio manualmente.",
            )
        )


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit("Cancelled")
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as e:
        sys.exit("ERROR / " + str(e))

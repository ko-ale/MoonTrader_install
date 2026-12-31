#!/bin/bash
# Based on SlippingForest/MoonTrader_install 42af79d, Linux only.
# Keep the stream as one command: do not run a truncated download.
{
set +x +a
set -o pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C.UTF-8
unset BASH_ENV ENV CDPATH TMUX_TMPDIR
umask 022

MT_AUTO_CORE=0
MT_AUTO_DUO=0
MT_LIB=/usr/local/lib/moontrader
MT_ETC=/etc/moontrader
MT_COMMAND=/usr/local/bin/MoonTrader
MT_SYSTEMD=/etc/systemd/system
MT_FAIL2BAN=/etc/fail2ban

log() {
    printf '[%s] %s\n' "$1" "$2" >&2
    if [[ $1 == error ]]; then exit 1; fi
}

check_platform() {
    (( EUID == 0 )) || log error "Use root or sudo."
    [[ -t 0 && -t 1 && -z ${TMUX:-} && -z ${STY:-} ]] || log error "Use a direct SSH terminal."
    [[ -d /run/systemd/system ]] || log error "systemd is required."
    [[ -r /usr/lib/os-release ]] && source /usr/lib/os-release || log error "Cannot determine OS."
    [[ $ID == ubuntu && $VERSION_ID == 24.04 ]] || log error "Ubuntu 24.04 required."
    case "$(uname -m)" in
        x86_64) CPU_ARCH=AMD64 ;;
        aarch64) CPU_ARCH=ARM ;;
        *) log error "Use x86_64 or aarch64." ;;
    esac
    log info "Ubuntu 24.04 / $CPU_ARCH"
}

# The launcher authenticates the release. Reject incomplete or mixed local files
# before asking for secrets, downloading packages, or starting the installation.
verify_bundle() {
    local file
    [[ -f SHA256SUMS && ! -L SHA256SUMS && ./install.sh -ef ${BASH_SOURCE[0]} ]] || return 1
    for file in install.sh guardian.py firstboot.py mt_health.py policy.py; do
        [[ -f $file && ! -L $file ]] || return 1
        awk -v file="$file" 'length($1)==64 && ($2==file || $2=="./" file) {seen++}
            END {exit (seen != 1)}' SHA256SUMS || return 1
    done
    sha256sum --check --strict --quiet SHA256SUMS
}

stage_controller() {
    local file
    for file in guardian.py mt_health.py firstboot.py; do
        cp "$file" "$MT_WORK/" && cmp -s "$file" "$MT_WORK/$file" || return 1
    done
}

get_user() {
    # Never pick another account from the last-login history.
    DEFAULT_USER=${SUDO_USER:-$(id -un)}
    [[ $DEFAULT_USER =~ ^[a-zA-Z_][a-zA-Z0-9_.-]*$ ]] || return 1
    DEFAULT_USER_DIRECTORY=$(getent passwd "$DEFAULT_USER" | cut -d: -f6) || return 1
    [[ $DEFAULT_USER_DIRECTORY =~ ^/[a-zA-Z0-9_./-]+$ && -d $DEFAULT_USER_DIRECTORY ]] || return 1
    [[ $DEFAULT_USER_DIRECTORY != / && $(stat -c %u "$DEFAULT_USER_DIRECTORY") == "$(id -u "$DEFAULT_USER")" ]] || return 1
    log info "MoonTrader owner: $DEFAULT_USER ($DEFAULT_USER_DIRECTORY)"
}

get_mt_link() {
    local arch
    case "$1" in
        AMD64) arch=x86_64 ;;
        ARM) arch=arm64 ;;
        *) return 1 ;;
    esac
    printf 'https://cdn3.moontrader.com/beta/linux-%s/MoonTrader-linux-%s.tar.xz\n' "$arch" "$arch"
}

setup_automatic() {
    SETUP_TIME=1
    SETUP_FAIL2BAN=1
    SETUP_MT_GUARDIAN=1
}

# Strip known terminal markers and invisible clipboard characters only.
# Match UTF-8 byte sequences in the C locale, even on a minimal VPS.
clean_guardian_name() {
    local LC_ALL=C value=$1 marker
    # Bracketed paste, focus in/out, BOM, zero-width space/joiners, word joiner.
    for marker in $'\e[200~' $'\e[201~' $'\e[I' $'\e[O' $'\xef\xbb\xbf' \
                  $'\xe2\x80\x8b' $'\xe2\x80\x8c' $'\xe2\x80\x8d' $'\xe2\x81\xa0'; do
        value=${value//"$marker"/}
    done
    # U+2010..2014 and U+2212 are common lookalikes of the ASCII hyphen.
    value=${value//$'\xe2\x80'[$'\x90'-$'\x94']/-}
    value=${value//$'\xe2\x88\x92'/-}
    # Trim outer whitespace, retaining internal spaces for validation.
    value=${value//$'\xc2\xa0'/ }
    value=${value//$'\xe2\x80\xaf'/ }
    value=${value#"${value%%[![:space:]]*}"}
    value=${value%"${value##*[![:space:]]}"}
    printf '%s' "$value"
}

guardian_options() {
    G_SERVER_NAME=
    if (( ! MT_AUTO_CORE )); then G_SERVER_NAME=$(hostname); fi
    unset TELEGRAM_BOT_TOKEN TELEGRAM_CHAT_ID
    TELEGRAM_BOT_TOKEN=
    TELEGRAM_CHAT_ID=
    (( SETUP_MT_GUARDIAN )) || return 0
    local name
    if ((MT_AUTO_CORE)); then
        local LC_ALL=C
        while true; do
            read -r -p "Hostname / Guardian / MTCore profile (required, no default): " name || return 1
            name=$(clean_guardian_name "$name") || return 1
            name=$(printf '%s' "$name" | tr '[:upper:]' '[:lower:]') || return 1
            if [[ -z $name ]]; then
                log warning "Enter a name. The existing hostname will not be used."
                continue
            fi
            case "$name" in
                localhost|localhost4|localhost6|ip6-localhost|ip6-loopback|ip6-allnodes|ip6-allrouters|broadcasthost)
                    log warning "Reserved local name. Choose a different name."
                    continue ;;
            esac
            if [[ $name =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$ ]]; then
                G_SERVER_NAME=$name
                log info "Hostname / Guardian / MTCore profile: $G_SERVER_NAME"
                break
            fi
            log warning "Use 1-63 ASCII letters or digits, with hyphens only inside. Example: core-01"
        done
    else
        local LC_ALL=C
        local prompt="Guardian server name / Watchdog profile"
        while true; do
            read -r -p "$prompt [$G_SERVER_NAME]: " name || return 1
            name=$(clean_guardian_name "$name") || return 1
            name=${name:-$G_SERVER_NAME}
            if [[ $name =~ ^[a-zA-Z0-9_-]{1,64}$ && $name != - ]]; then
                G_SERVER_NAME=$name
                break
            fi
            log warning "Use 1-64 letters (A-Z, a-z), digits, hyphens or underscores."
        done
    fi
    # Read secrets only from this SSH terminal, never from a command argument.
    while true; do
        IFS= read -rs -p "Guardian notification bot token (hidden) > " TELEGRAM_BOT_TOKEN || return 1
        printf '\n' >&2
        [[ $TELEGRAM_BOT_TOKEN =~ ^[0-9]{5,20}:[A-Za-z0-9_-]{20,128}$ ]] && break
        log warning "Enter the full bot token in the format 123456:ABC..."
    done
    while true; do
        read -r -p "Telegram chat ID(s), space-separated: " TELEGRAM_CHAT_ID || return 1
        [[ $TELEGRAM_CHAT_ID =~ ^-?[1-9][0-9]{0,18}([[:blank:]]+-?[1-9][0-9]{0,18})*$ ]] && break
        log warning "Enter one or more numeric chat IDs."
    done
}

watchdog_input() {
    local LC_ALL=C
    unset MT_WATCHDOG_TOKEN
    if ! MT_WATCHDOG_TOKEN=$(/usr/bin/python3 -IB ./firstboot.py --watchdog-input) ||
       [[ ! $MT_WATCHDOG_TOKEN =~ ^[A-Za-z0-9]{64}$ ]]; then
        unset MT_WATCHDOG_TOKEN
        return 1
    fi
}

ssh_port() {
    local port ports
    if [[ -n ${SSH_CONNECTION:-} ]]; then
        read -r _ _ _ port <<< "$SSH_CONNECTION"
    else
        ports=$(/usr/sbin/sshd -T | awk '$1=="port"{print $2}' | sort -u) || return 1
        port=$ports
    fi
    [[ $port =~ ^[1-9][0-9]{0,4}$ ]] && ((port <= 65535)) || return 1
    printf '%s\n' "$port"
}
enable_swap() {
    local error_output exit_code

    log execution "Setting up: Swap"
    if ! free | awk '/^Swap:/ {exit !$2}'; then
        error_output=$(fallocate -l 2G /swapfile 2>&1)
        exit_code=$?
        if [ $exit_code -ne 0 ]; then
            log error "Failed to create swap file: $error_output"
            return $exit_code
        fi

        chmod 600 /swapfile || log error "Failed to set swap file permissions"

        error_output=$(mkswap /swapfile 2>&1)
        exit_code=$?
        if [ $exit_code -ne 0 ]; then
            log error "Failed to make swap: $error_output"
            return $exit_code
        fi

        error_output=$(swapon /swapfile 2>&1)
        exit_code=$?
        if [ $exit_code -ne 0 ]; then
            log error "Failed to enable swap: $error_output"
            return $exit_code
        fi

        printf '%s\n' '/swapfile none swap sw 0 0' >>/etc/fstab || return 1
        log success "Setup completed successfully: Swap"
    else
        log success "Already set up: Swap"
    fi
}

install_package() {
    local package_name=$1
    local error_output exit_code

    log execution "Installation: $package_name"

    if [[ $(dpkg-query -W -f='${Status}' "$package_name" 2>/dev/null) == "install ok installed" ]]; then
        log success "Already installed: $package_name"
        return 0
    fi

    error_output=$(DEBIAN_FRONTEND=noninteractive apt install -y "$package_name" 2>&1)
    exit_code=$?

    if [ $exit_code -eq 0 ]; then
        log success "Installation successful: $package_name"
    else
        log error "Failed to install package: $package_name (exit code: $exit_code) $error_output"
        return $exit_code
    fi

    return 0
}

# Separate configuration function for libtommath
configure_libtommath() {
    local lib_path
    local target_link

    if [ "$CPU_ARCH" == "AMD64" ]; then
        lib_path="/usr/lib/x86_64-linux-gnu"
    elif [ "$CPU_ARCH" == "ARM" ]; then
        lib_path="/usr/lib/aarch64-linux-gnu"
    else
        log error "Unknown CPU architecture: $CPU_ARCH"
        return 1
    fi

    target_link="$lib_path/libtommath.so.0"

    # Do not replace an existing ABI, even when it is a local symlink.
    [[ -e "$target_link" ]] && return 0
    [[ -f "$lib_path/libtommath.so.1" ]] || return 1
    ln -s libtommath.so.1 "$target_link"
}


# Only repair the exact malformed file emitted by the original installer.
# Other local rules (notably ignoreip) remain under the administrator's control.
check_jail() {
    local actions action p
    systemctl is-active --quiet fail2ban && systemctl is-enabled --quiet fail2ban || return 1
    fail2ban-client status sshd >/dev/null || return 1
    [[ $(fail2ban-client get sshd maxretry) == 3 &&
       $(fail2ban-client get sshd findtime) == 3600 &&
       $(fail2ban-client get sshd bantime) == 86400 ]] || return 1
    actions=$(fail2ban-client get sshd actions) || return 1
    while read -r action; do
        [[ $action =~ ^[[:alnum:]_.-]+$ ]] || continue
        p=$(fail2ban-client get sshd action "$action" port 2>/dev/null) || continue
        [[ $p == "$1" ]] && return 0
    done <<< "${actions//,/$'\n'}"
    return 1
}

configure_fail2ban() (
    local port=$1 old="$MT_FAIL2BAN/jail.local" drop="$MT_FAIL2BAN/jail.d/99-moontrader.local"
    local header="# Managed by MoonTrader_install" backup n changed=0 repair=0 live=0 enabled=0
    local broken=$'[sshd],\nport = ssh,\nfindtime = 3600,\nmaxretry = 3,\nbantime = 86400'
    [[ ! -L "$old" && ! -L "$drop" ]] || return 1
    if [[ -e "$drop" && $(head -n1 "$drop") != "$header" ]]; then
        echo "Unmanaged file: $drop" >&2
        return 1
    fi
    if [[ -f $old ]] && grep -Eq '^[[:space:]]*\[sshd\][[:space:]]*,' "$old"; then
        [[ $(cat "$old") == "$broken" ]] || { echo "Review $old manually" >&2; return 1; }
        repair=1
    fi
    systemctl is-active --quiet fail2ban && live=1
    systemctl is-enabled --quiet fail2ban && enabled=1
    backup=$(mktemp -d "$MT_FAIL2BAN/.moontrader.XXXXXXXX") || return 1
    [[ ! -f $drop ]] || cp -p "$drop" "$backup/drop" || return 1
    (( ! repair )) || cp -p "$old" "$backup/old" || return 1
    # shellcheck disable=SC2317  # Called by the EXIT trap
    rollback_jail() {
        (( changed )) || return 0
        if [[ -e $backup/drop ]]; then cp -p "$backup/drop" "$drop"; else rm -f "$drop"; fi
        (( ! repair )) || cp -p "$backup/old" "$old"
        if ((live)); then systemctl restart fail2ban; else systemctl stop fail2ban; fi
        ((enabled)) || systemctl disable fail2ban
        echo "Fail2Ban rollback attempted. Backup $backup" >&2
    }
    trap rollback_jail EXIT
    trap 'exit 1' INT TERM
    printf '%s\n' "$header" '[sshd]' 'enabled = true' 'backend = systemd' "port = $port" \
        'findtime = 3600' 'maxretry = 3' 'bantime = 86400' > "$backup/new" || return 1
    if [[ -f $drop ]]; then
        # The previous fork kept the operator allowlist in this drop-in.
        awk '/^[[:space:]]*ignoreip[[:space:]]*=/{print}' "$drop" >> "$backup/new" || return 1
    fi
    if (( !repair )) && cmp -s "$backup/new" "$drop" && check_jail "$port" 2>/dev/null; then
        rm -f "$backup/new" "$backup/drop"
        rmdir "$backup"
        log success "Fail2Ban sshd already active on $port/tcp"
        return 0
    fi
    changed=1
    if ((repair)); then
        sed 's/,$//' "$backup/old" > "$old" || return 1
    fi
    install -m 0644 "$backup/new" "$drop" || return 1
    fail2ban-client -t || return 1
    systemctl enable fail2ban && systemctl restart fail2ban || return 1
    for ((n=0; n<20; n++)); do
        if check_jail "$port" 2>/dev/null; then
            changed=0
            log success "Fail2Ban sshd active on $port/tcp. Backup $backup"
            return 0
        fi
        sleep 1
    done
    return 1
)
update_packages() {
    local error_output exit_code

    log execution "Updating packages and dependencies..."

    error_output=$(apt update 2>&1)
    exit_code=$?
    if [ $exit_code -ne 0 ]; then
        log error "Failed to update packages: Update failed (exit code: $exit_code) $error_output"
        return $exit_code
    fi

    log success "Packages and dependencies update completed"
    return 0
}

# Only these two modules implement the controller and monitoring. The installation
# itself is Bash, including wget and GNU tar. Verify helpers before system changes.
# No adoption or in-place repair during a fresh installation.
fresh_host() {
    local path rc
    for path in "$MT_LIB" "$MT_ETC" "$MT_COMMAND" /usr/bin/MoonTrader \
                "$MT_SYSTEMD"/mtguardian.service "$MT_SYSTEMD"/moontrader-*.service \
                /root/{moontrader,MoonTrader,MTGuardian,.config/moontrader-data,.config/Moontrader-data,.config/bot-client} \
                /home/*/{moontrader,MoonTrader,MTGuardian,.config/moontrader-data,.config/Moontrader-data,.config/bot-client} \
                "$DEFAULT_USER_DIRECTORY"/{moontrader,MoonTrader,MTGuardian,.config/moontrader-data,.config/Moontrader-data,.config/bot-client}; do
        if [[ -e "$path" || -L "$path" ]]; then
            echo "Existing installation or reserved path: $path" >&2
            return 1
        fi
    done
    pgrep -x 'MTCore|BotClient' >/dev/null
    rc=$?
    [[ $rc == 1 ]] || { echo "Active application or incomplete process check." >&2; return 1; }
}

fetch_archive() {
    local url=$1
    local -a redirect=()
    if [[ $url == https://cdn3.moontrader.com/* ]]; then redirect=(--max-redirect=0); fi
    log execution "Downloading MoonTrader.tar.xz with wget"
    (ulimit -f 524288 && wget --no-config "${redirect[@]}" --timeout=90 --tries=3 -q -O "$MT_WORK/MoonTrader.tar.xz" -- "$url") || return 1
    sha256sum "$MT_WORK/MoonTrader.tar.xz" || return 1
}

unpack_archive() {
    local archive=$1 dst=$2 expected f
    local -a required=()
    case "$MT_MODE" in
        core|watchdog) required=(MTCore) ;;
        monitor) required=(BotClient/BotClient) ;;
        duo) required=(MTCore BotClient/BotClient) ;;
        *) return 1 ;;
    esac
    case "$CPU_ARCH" in
        AMD64) expected="3e00" ;;
        ARM) expected="b700" ;;
        *) return 1 ;;
    esac
    # Reject links and special files before tar can create them. The generated
    # listing uses escaped names so a newline cannot hide a new record.
    LC_ALL=C tar --numeric-owner --quoting-style=escape -tvJf "$archive" |
        awk 'substr($0,1,1)!~/[d-]/ || $3 !~ /^[0-9]+$/ {bad=1}
             {total+=$3} END {exit (bad || !NR || NR>20000 || total>2147483648)}' || return 1
    mkdir -m 700 "$dst" || return 1
    tar -xJf "$archive" --keep-old-files --no-same-owner --no-same-permissions -C "$dst" || return 1
    for f in "${required[@]}"; do
        [[ -f $dst/$f && ! -L $dst/$f ]] || return 1
        [[ $(od -An -tx1 -N6 "$dst/$f" | tr -d ' \n') == 7f454c460201 &&
           $(od -An -tx1 -j18 -N2 "$dst/$f" | tr -d ' \n') == "$expected" ]] || return 1
        chmod 700 "$dst/$f" || return 1
    done
}

# One settings file for both halves of a pair. It is parsed as data, never sourced.
write_settings() {
    local args
    case "$MT_MODE" in
        core) args='--no-update ' ;;
        watchdog|duo) args='--watchdog-mode --no-update ' ;;
        monitor) args='' ;;
        *) return 1 ;;
    esac
    local server=${G_SERVER_NAME//\'/\'\\\'\'}
    printf "%s\n" "MT_ROLE=$MT_MODE" "MT_MANUAL_CORE=plain" \
        "MT_CORE_DIR=$DEFAULT_USER_DIRECTORY/moontrader" \
        "MT_DEFAULT_PROFILE_CONFIG=$DEFAULT_USER_DIRECTORY/.config/moontrader-data/data/default.profile" \
        "MT_CORE_ARGS='$args'" "BOT_CLIENT_ARGS=''" \
        "MT_CORE_SERVER_NAME='$server'" "TG_API_TOKEN=$TELEGRAM_BOT_TOKEN" "TG_CHAT_ID='$TELEGRAM_CHAT_ID'"
}

install_mt() {
    local owner=$DEFAULT_USER home=$DEFAULT_USER_DIRECTORY
    local group
    group=$(id -gn "$owner") || return 1
    # Write user files as their owner. Keep service code and launcher root-owned.
    if [[ ! -d $home/MTGuardian ]]; then
        runuser -u "$owner" -- mkdir -m 700 "$home/MTGuardian" || return 1
    fi
    # shellcheck disable=SC2016  # $1 belongs to the operator shell
    write_settings | runuser -u "$owner" -- /bin/bash -c \
        'umask 077; set -C; cat > "$1"' _ "$home/MTGuardian/MTGuardian.settings" || return 1
    printf '%s\n' '#!/bin/sh' 'exec /usr/local/bin/MoonTrader "$@"' > "$MT_WORK/new/start_mt.sh" || return 1
    chmod 700 "$MT_WORK/new/start_mt.sh" || return 1
    chown -R "$owner:$group" "$MT_WORK/new" || return 1
    mv -Tn "$MT_WORK/new" "$home/moontrader" || return 1
    [[ ! -e $MT_WORK/new ]]
}
setup_time() {
    local error_output exit_code

    log execution "Configuring: chrony"

    if ! timedatectl set-timezone Etc/UTC; then
        log warning "Failed to set timezone to UTC"
    fi

    # Enable and start the chronyd service
    error_output=$(systemctl enable chrony 2>&1)
    exit_code=$?
    if [ $exit_code -ne 0 ]; then
        log error "Failed to enable service: chrony (exit code: $exit_code) $error_output"
        return $exit_code
    fi

    # Configure the chrony service
    local chrony_config_lines=(
        '# Start of chrony configuration'
        'server 0.pool.ntp.org iburst'
        'server 1.pool.ntp.org iburst'
        'server 2.pool.ntp.org iburst'
        'server 3.pool.ntp.org iburst'
        'pool time.aws.com iburst'
        'minsources 2'
        'maxchange 1000 0 0'
        'makestep 0.1 1'
        'maxdrift 500'
        'maxslewrate 500'
        'driftfile /var/lib/chrony/drift'
        'rtcsync'
    )

    # Retain the package or administrator configuration for rollback.
    cp -p /etc/chrony/chrony.conf "/etc/chrony/chrony.conf.prev.$(date +%s)" || return 1
    if ! printf '%s\n' "${chrony_config_lines[@]}" >/etc/chrony/chrony.conf; then
        log error "Failed to write chrony configuration"
        return 1
    fi

    # Configure time sync for AWS EC2 if applicable
    if [[ $(dmidecode --string system-uuid 2>/dev/null) =~ ^[Ee][Cc]2 ]]; then
        sed -i '2i server 169.254.169.123 prefer iburst minpoll 4 maxpoll 4' /etc/chrony/chrony.conf
    fi

    error_output=$(systemctl restart chrony 2>&1)
    exit_code=$?
    if [ $exit_code -ne 0 ]; then
        log error "Failed to restart service: chronyd (exit code: $exit_code) $error_output"
        return $exit_code
    fi

    log success "Configuration completed: chrony"
    return 0
}


# tmux lives in its own systemd unit. Updating Guardian must never signal a trading process.
session_unit() {
    local suffix=$1
    cat <<UNIT
# Managed by MoonTrader_install
[Unit]
Description=MoonTrader tmux server$suffix
After=local-fs.target

[Service]
Type=forking
User=$DEFAULT_USER
WorkingDirectory=~
UMask=0077
Restart=always
RestartSec=1
OOMPolicy=continue
ExecStart=/usr/bin/tmux -L moontrader$suffix -f /dev/null new-session -d -s base /usr/bin/sleep infinity

[Install]
WantedBy=multi-user.target
UNIT
}

guardian_unit() {
    cat <<UNIT
# Managed by MoonTrader_install
[Unit]
Description=MoonTrader Guardian
Wants=network-online.target $*
After=network-online.target $*

[Service]
User=$DEFAULT_USER
WorkingDirectory=~
UMask=0077
ExecStart=/usr/bin/python3 -I -u $MT_LIB/guardian.py --watch
Restart=on-failure
RestartSec=10
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
UNIT
}

install_controller() {
    local name suffix enabled=false
    local -a suffixes=("") units=()
    if [[ $MT_MODE == duo ]]; then suffixes=(-watchdog -monitor); fi
    if ((SETUP_MT_GUARDIAN)); then enabled=true; fi
    install -d -m 755 "$MT_LIB" "$MT_ETC" || return 1
    install -m 644 "$MT_WORK/guardian.py" "$MT_WORK/mt_health.py" "$MT_LIB/" || return 1
    printf '{"user":"%s","role":"%s","guardian":%s}\n' "$DEFAULT_USER" "$MT_MODE" "$enabled" > "$MT_ETC/install.json" || return 1
    printf '%s\n' '#!/bin/sh' 'unset TMUX_TMPDIR' 'exec /usr/bin/python3 -I /usr/local/lib/moontrader/guardian.py "$@"' > "$MT_COMMAND" || return 1
    chmod 755 "$MT_COMMAND" || return 1
    for suffix in "${suffixes[@]}"; do
        name="moontrader-session$suffix.service"
        session_unit "$suffix" > "$MT_SYSTEMD/$name" || return 1
        units+=("$name")
    done
    guardian_unit "${units[@]}" > "$MT_SYSTEMD/mtguardian.service" || return 1
    systemctl daemon-reload || return 1
    systemctl enable --now "${units[@]}" || return 1
    if ((SETUP_MT_GUARDIAN)); then
        systemctl enable --now mtguardian.service || return 1
    fi
    for name in "${units[@]}"; do systemctl is-active --quiet "$name" || return 1; done
    if ((SETUP_MT_GUARDIAN)); then systemctl is-active --quiet mtguardian || return 1; fi
    local actual expected
    case "$MT_MODE" in
        core) expected="MTCore stopped" ;;
        watchdog) expected="Watchdog stopped" ;;
        monitor) expected="Telegram Bot Monitor stopped" ;;
        duo) expected=$'Watchdog stopped\nTelegram Bot Monitor stopped' ;;
        *) return 1 ;;
    esac
    actual=$("$MT_COMMAND" --status) || return 1
    printf '%s\n' "$actual"
    [[ $actual == "$expected" ]] || return 1
    log info "First launch is scheduled for the next boot."
}

# This unit never requests a reboot. Only the Termius shortcut installs it.
firstboot_unit() {
    local limit=240
    local sessions=moontrader-session.service description="MoonTrader first profile setup" option=""
    if ((MT_AUTO_DUO)); then
        sessions="moontrader-session-watchdog.service moontrader-session-monitor.service"
        description="MoonTrader first launch of Watchdog and Telegram Bot Monitor"
        option=" --duo"
        limit=360
    fi
    cat <<UNIT
[Unit]
Description=$description
Wants=network-online.target $sessions mtguardian.service
After=network-online.target $sessions mtguardian.service
ConditionPathExists=$DEFAULT_USER_DIRECTORY/MTGuardian/.pending-first-boot

[Service]
Type=oneshot
User=$DEFAULT_USER
WorkingDirectory=~
UMask=0077
StandardInput=null
ExecStart=/usr/bin/python3 -I -B -u $MT_LIB/firstboot.py$option
TimeoutStartSec=$limit
Restart=no
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
UNIT
}

prepare_firstboot() {
    local unit=moontrader-firstboot.service
    [[ $SETUP_MT_GUARDIAN == 1 ]] || return 1
    if ((MT_AUTO_DUO)); then
        [[ $MT_MODE == duo && $MT_AUTO_CORE == 0 ]] || return 1
        unit=moontrader-duo-firstboot.service
    else
        [[ $MT_MODE == core ]] || return 1
    fi
    install -m 644 "$MT_WORK/firstboot.py" "$MT_LIB/firstboot.py" || return 1
    firstboot_unit > "$MT_SYSTEMD/$unit" || return 1
    systemctl daemon-reload || return 1
    systemctl enable "$unit" || return 1
    systemctl is-enabled --quiet "$unit"
}

reboot_after_install() {
    local pending="$DEFAULT_USER_DIRECTORY/MTGuardian/.pending-first-boot" boot
    if ((MT_AUTO_CORE || MT_AUTO_DUO)); then
        read -r boot < /proc/sys/kernel/random/boot_id || return 1
        [[ $boot =~ ^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$ ]] || return 1
        # The marker contains only a boot ID, never a token or a bot name.
        # shellcheck disable=SC2016  # $1 belongs to the owner shell
        printf '%s\n' "$boot" | runuser -u "$DEFAULT_USER" -- /bin/bash -c \
            'umask 077; set -C; cat > "$1"' _ "$pending" || return 1
    fi
    if systemctl --no-ask-password reboot; then return 0; fi
    if ((MT_AUTO_CORE || MT_AUTO_DUO)); then
        runuser -u "$DEFAULT_USER" -- /bin/rm -f -- "$pending" ||
            log warning "Could not remove the first-boot marker. Check $pending."
    fi
    return 1
}

setup_jail() {
    install_package python3-systemd && install_package fail2ban &&
        configure_fail2ban "$MT_SSH_PORT"
}

set_core_hostname() {
    (( MT_AUTO_CORE == 1 && SETUP_MT_GUARDIAN == 1 )) && [[ $MT_MODE == core ]] || return 1
    /usr/bin/python3 -IB - "$G_SERVER_NAME" <<'MT_LOCAL_HOSTNAME'
"""One local Ubuntu hostname change. No service restart or reboot."""
import fcntl, json, os, re, socket, stat, subprocess, sys, tempfile
from pathlib import Path

ETC = Path('/etc')
BACKUPS = Path('/var/backups')
LOCK = Path('/run/moontrader-install.lock')
CLOUD_HEADER = '#cloud-config\n# MoonTrader local hostname\npreserve_hostname: true\n'
RESERVED = {'localhost', 'localhost4', 'localhost6', 'ip6-localhost', 'ip6-loopback', 'ip6-allnodes', 'ip6-allrouters', 'broadcasthost'}
LOOP = {'127.0.0.1', '127.0.1.1', '::1'}

def require(ok, message):
    if not ok:
        raise RuntimeError(message)

def command(*args):
    return subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          text=True, timeout=20, check=True).stdout.strip()

def read(path):
    if not os.path.lexists(path):
        return None
    s = path.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_uid == os.geteuid() and s.st_nlink == 1
            and not s.st_mode & 0o022 and path.resolve() == path, 'Check permissions on '+str(path))
    return path.read_bytes()

def write(path, data):
    if data is None:
        path.unlink(missing_ok=True)
        return
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        try:
            f.write(data)
            f.flush()
            os.fchmod(f.fileno(), mode)
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)

def hosts_update(data, old, target):
    # Only update a matching local short name. Preserve IPs, FQDNs, comments and other aliases.
    short = old.split('.')[0].lower()
    out, found = [], False
    for line in data.decode('utf-8','surrogateescape').splitlines(keepends=True):
        body, sep, comment = line.partition('#')
        fields = body.split()
        if len(fields) >= 2:
            addr = fields[0]
            names = [x.lower() for x in fields[1:]]
            if target in names:
                require(addr in LOOP or short == target or short in names,
                        'Name already mapped to a different address in /etc/hosts.')
                found = True
            if (addr in LOOP and short not in RESERVED and short != target
                    and short in names and target not in names):
                body = re.sub(r'(?<!\S)'+re.escape(short)+r'(?!\S)', target, body, flags=re.I)
                found = True
        out.append(body + sep + comment)
    if not found:
        if out and not out[-1].endswith('\n'):
            out.append('\n')
        out.append('127.0.1.1\t'+target+'\n')
    return ''.join(out).encode('utf-8','surrogateescape')

def change(target, expected=''):
    require(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', target)
            and target not in RESERVED, 'Invalid hostname.')
    old = socket.gethostname()
    if expected:
        require(old.lower().split('.')[0] in (expected, target), 'Wrong host. Current hostname is '+old)
        meta = json.loads(read(ETC/'moontrader/install.json') or b'{}')
        require(meta.get('role') == 'core' and meta.get('guardian') is True, 'Expected installed MTCore with Guardian.')
    hosts, hostname = ETC/'hosts', ETC/'hostname'
    before = {hosts:read(hosts), hostname:read(hostname)}
    require(before[hosts] is not None, 'Missing /etc/hosts.')
    updated = {hosts:hosts_update(before[hosts], old, target)}
    cloud_dir = ETC/'cloud/cloud.cfg.d'
    if cloud_dir.is_dir():
        st = cloud_dir.stat()
        require(cloud_dir.resolve() == cloud_dir and st.st_uid == os.geteuid() and not st.st_mode & 0o022,
                'Unexpected cloud-init directory.')
        cfg = cloud_dir/'99-zz-moontrader-hostname.cfg'
        before[cfg] = read(cfg)
        desired = (CLOUD_HEADER+"hostname: '"+target+"'\n").encode()
        require(before[cfg] in (None, desired), 'Existing cloud-init override differs. Check '+str(cfg))
        updated[cfg] = desired
    changed = [p for p in updated if updated[p] != before[p]]
    ctl = ('/usr/bin/hostnamectl','--no-ask-password')
    static = (before[hostname] or b'').strip()
    rename = old != target or static != target.encode()
    if changed or rename:
        BACKUPS.mkdir(mode=0o755, exist_ok=True)
        require(BACKUPS.resolve() == BACKUPS and BACKUPS.stat().st_uid == os.geteuid()
                and not BACKUPS.stat().st_mode & 0o022, 'Check '+str(BACKUPS))
        folder = Path(tempfile.mkdtemp(prefix='mt-hostname-', dir=BACKUPS))
        (folder/'previous-runtime').write_text(old+'\n')
        for p, data in before.items():
            if data is not None:
                (folder/p.name).write_bytes(data)
            else:
                (folder/(p.name+'.absent')).touch()
        print('Backup:', folder, flush=True)
    done, attempted = [], False
    try:
        for p in changed:
            require(read(p) == before[p], 'File changed during setup: '+str(p))
            write(p, updated[p])
            done.append(p)
        if rename:
            require(socket.gethostname() == old and read(hostname) == before[hostname], 'Hostname changed during setup.')
            attempted = True
            command(*ctl, '--static', '--transient', 'set-hostname', target)
        require(socket.gethostname() == target and (read(hostname) or b'').strip() == target.encode(),
                'Runtime and static hostnames do not match.')
        require(all(read(p) == updated[p] for p in updated), 'Hostname files changed during setup.')
        require(command('/usr/bin/getent','-s','files','hosts',target), 'Local hostname lookup failed.')
    except (Exception, KeyboardInterrupt):
        failures = []
        if attempted:
            try:
                if socket.gethostname() != old or read(hostname) != before[hostname]:
                    command(*ctl, '--static', '--transient', 'set-hostname', old)
            except Exception:
                failures.append('runtime')
            try:
                if read(hostname) != before[hostname]:
                    write(hostname, before[hostname])
                require(socket.gethostname() == old, 'Check previous hostname.')
            except Exception:
                failures.append('hostname')
        for p in reversed(done):
            try:
                require(read(p) == updated[p], 'Changed during rollback.')
                write(p, before[p])
            except Exception:
                failures.append(str(p))
        if failures:
            print('Check rollback:', ', '.join(failures), '| backup:', folder, file=sys.stderr)
        raise
    print('HOSTNAME OK | '+old+' -> '+target+' | runtime, static and local lookup verified', flush=True)

if __name__ == '__main__':
    os.umask(0o077)
    try:
        require(os.geteuid() == 0, 'Use root or sudo.')
        if len(sys.argv) == 3:
            fd = os.open(LOCK, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        change(*sys.argv[1:])
    except (Exception, KeyboardInterrupt) as exc:
        sys.exit('STOP | '+(str(exc) or type(exc).__name__))
MT_LOCAL_HOSTNAME
}

main() {
    if (( $# != 1 )); then
        echo "Use a complete release and specify --core-setup or --duo-setup." >&2
        return 2
    fi
    case "$1" in
        --help)
            echo "Fresh Ubuntu 24.04 only. Run ./install.sh --core-setup or ./install.sh --duo-setup."
            echo "Disables periodic APT updates, defers MoonTrader service restarts and reboots once."
            return 0 ;;
        --core-setup) MT_AUTO_CORE=1; MT_AUTO_DUO=0; MT_MODE=core ;;
        --duo-setup) MT_AUTO_CORE=0; MT_AUTO_DUO=1; MT_MODE=duo ;;
        *) echo "Unsupported installer operation. Use --help." >&2; return 2 ;;
    esac
    check_platform || exit 1
    verify_bundle || log error "Run from a complete, verified Linux release directory."
    exec 9>/run/moontrader-install.lock || exit 1
    flock -n 9 || log error "Installer is already running"
    MT_WORK=$(mktemp -d /tmp/moontrader-install.XXXXXXXX) || exit 1
    trap 'rm -rf -- "$MT_WORK"' EXIT
    trap 'exit 1' INT TERM
    get_user || log error "Cannot determine installation owner"
    fresh_host || log error "Fresh install only. Existing files left in place."
    setup_automatic
    stage_controller || log error "Controller staging failed."
    if ((MT_AUTO_DUO)); then
        log info "Watchdog + BotClient / Guardian. Use the notification bot and the control bot separately."
    else
        log info "One name for the VPS hostname, Guardian and MTCore profile."
    fi
    log warning "A successful installation reboots this VPS once."
    log warning "APT updates become manual before package installation. Schedule security updates."
    log info "The needrestart exception covers Guardian and the three MoonTrader session units."
    if ((SETUP_FAIL2BAN)); then
        MT_SSH_PORT=$(ssh_port) || log error "Cannot identify a single SSH port. Check SSH_CONNECTION."
        log info "Fail2Ban sshd on $MT_SSH_PORT/tcp"
    fi
    guardian_options || log error "Invalid Guardian configuration"
    if ((MT_AUTO_DUO)); then
        watchdog_input || log error "Watchdog setup cancelled."
        unset MT_CONTROL_TOKEN MT_CONTROL_CHAT
        while true; do
            IFS= read -rs -p "BotClient control token (hidden) > " MT_CONTROL_TOKEN || exit 1
            printf '\n' >&2
            if [[ $MT_CONTROL_TOKEN =~ ^[0-9]{5,20}:[A-Za-z0-9_-]{20,128}$ ]]; then break; fi
            log warning "Check the format of the BotClient token."
        done
        while true; do
            IFS= read -rs -p "BotClient personal Chat ID (positive, hidden) > " MT_CONTROL_CHAT || exit 1
            printf '\n' >&2
            [[ $MT_CONTROL_CHAT =~ ^[1-9][0-9]{0,18}$ ]] && break
            log warning "Enter one positive personal Telegram Chat ID."
        done
    fi

    local package
    SETUP_MT_LINK=$(get_mt_link "$CPU_ARCH") || log error "Invalid archive URL"
    verify_bundle || log error "Release changed during setup. Installation cancelled."
    /usr/bin/python3 -IB ./policy.py prepare || log error "APT policy not verified. Installation stopped."
    if ! command -v wget >/dev/null || [[ ! -s /etc/ssl/certs/ca-certificates.crt ]]; then
        update_packages || log error "Cannot update package list"
        install_package ca-certificates || log error "Cannot install CA certificates"
        install_package wget || log error "Cannot install wget"
    fi
    fetch_archive "$SETUP_MT_LINK" || log error "Archive download failed. Manual update policy remains in effect."
    if ! command -v xz >/dev/null; then
        update_packages || log error "Package index update failed"
        install_package xz-utils || log error "xz-utils required"
    fi
    unpack_archive "$MT_WORK/MoonTrader.tar.xz" "$MT_WORK/new" || log error "Archive or selected executable is invalid"
    rm -f "$MT_WORK/MoonTrader.tar.xz" || log error "Cannot remove temporary download."

    log title "Installing MoonTrader ($MT_MODE)"
    if ((MT_AUTO_DUO)); then
        log info "SSH and firewall rules are managed separately."
    else
        log info "SSH and firewall rules are managed separately. Check UDP 4242 if needed."
    fi
    update_packages || log error "Package index update failed"
    local required_packages=(
        needrestart apt-transport-https dmidecode htop mc screen tmux psmisc
        libncurses6 libtommath1 p7zip-full git ca-certificates python3
    )
    for package in "${required_packages[@]}"; do
        install_package "$package" || log error "Failed to install $package"
    done
    configure_libtommath || log error "Check libtommath.so.0"
    /usr/bin/python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 8))' ||
        log error "Guardian requires Python 3.8+"
    if [[ ! -e /swapfile && ! -L /swapfile ]]; then
        enable_swap || log error "Swap setup failed"
    fi
    if ((SETUP_TIME)) && ! systemctl is-active --quiet chrony; then
        install_package chrony || log error "Cannot install chrony"
        setup_time || log error "chrony setup failed"
    fi
    if ((SETUP_FAIL2BAN)); then
        setup_jail || log error "Fail2Ban configuration or live sshd check failed"
    fi
    fresh_host || log error "Installation state changed. No application files replaced."
    /usr/bin/python3 -IB ./policy.py verify || log error "APT or needrestart verification failed. No application installed."
    if ((MT_AUTO_CORE)); then
        set_core_hostname || log error "Cannot set and verify the VPS hostname. Installation stopped before MTCore and reboot."
    fi
    install_mt || log error "Cannot install MoonTrader"
    unset TELEGRAM_BOT_TOKEN TELEGRAM_CHAT_ID
    if ((MT_AUTO_DUO)); then
        builtin printf '%s\n' "$MT_WATCHDOG_TOKEN" |
            runuser -u "$DEFAULT_USER" -- /bin/bash -c \
            'umask 077; set -C; cat > "$1"' _ "$DEFAULT_USER_DIRECTORY/MTGuardian/.watchdog-setup" ||
            log error "Cannot stage Watchdog input. No reboot."
        unset MT_WATCHDOG_TOKEN
        builtin printf '%s\n' "$MT_CONTROL_TOKEN" "$MT_CONTROL_CHAT" |
            runuser -u "$DEFAULT_USER" -- /bin/bash -c \
            'umask 077; set -C; cat > "$1"' _ "$DEFAULT_USER_DIRECTORY/MTGuardian/.duo-setup" ||
            log error "Cannot stage BotClient inputs. No reboot."
        unset MT_CONTROL_TOKEN MT_CONTROL_CHAT
    fi
    install_controller || log error "Inspect systemctl status moontrader-session* mtguardian"
    prepare_firstboot || log error "Could not set up the first launch. Reboot cancelled."
    log title "First boot prepared"
    log info "$DEFAULT_USER / $DEFAULT_USER_DIRECTORY/moontrader / $MT_MODE"
    if ((MT_AUTO_DUO)); then
        log hint "After reboot, the setup helper starts both roles. Allow up to six minutes, then check the status."
        log hint "MoonTrader watchdog --attach  |  Ctrl+B, D  |  MoonTrader monitor --attach"
    else
        log success "Hostname / Guardian / MTCore profile: $G_SERVER_NAME"
        log hint "After reboot, reconnect and run MoonTrader --attach"
    fi
    log hint "MoonTrader --status"
    if ((MT_AUTO_DUO)); then
        log hint "Check the Watchdog links and the private BotClient /help reply after first boot."
    fi
    /usr/bin/python3 -IB ./policy.py verify || log error "Check update policy. Reboot cancelled."
    log warning "Reboot requested. Reconnect via SSH."
    reboot_after_install || log error "Reboot request failed. Check the server manually."
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    main "$@"
fi
}

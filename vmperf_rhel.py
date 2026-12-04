#!/usr/bin/env python3
"""Run vmperf over SSH: interactive Rocky Linux 10 setup or scripted RHEL 9 runs."""
import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
from functools import partial
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
import re
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

from vmperf import paint, terminal_colors


RUNNER = Path(__file__).resolve().with_name('vmperf.py')
PRIVATE_NETWORKS = tuple(map(IPv4Network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))
PROFILE_FLAGS = ('size-mib', 'reps', 'storage-seconds', 'storage-warmup',
                 'network-seconds', 'network-warmup')
RHEL = '. /etc/os-release; [[ $ID == rhel && ${VERSION_ID%%.*} == 9 ]]'
ROCKY = '. /etc/os-release; [[ $ID == rocky && ${VERSION_ID%%.*} == 10 ]]'
SSH_OPTIONS = ['-o', 'ConnectTimeout=5', '-o', 'ServerAliveInterval=5',
               '-o', 'ServerAliveCountMax=2']
SSH_TARGET = re.compile(r'(?:[\w.-]+@)?[a-zA-Z0-9_][\w.-]*')
INSTALL = '''
set -eu
missing=()
for package; do
    rpm -q "$package" >/dev/null || missing+=("$package")
done
((${#missing[@]})) || exit 0
printf 'Missing packages: %s\\n' "${missing[*]}"
if ((EUID)); then exec sudo dnf install "${missing[@]}"; fi
exec dnf install "${missing[@]}"
'''
PEER = r'''
set -eu
ip -o -4 addr show | awk -v ip="$1" '{split($4,a,"/"); if(a[1]==ip) found=1} END{exit !found}' ||
    { echo 'Peer IP is not assigned to this host' >&2; exit 1; }
[[ -z $(ss -H -ltn "sport = :$2") ]] || { echo 'Peer port already in use' >&2; exit 1; }
"$3" -s -B "$1" -p "$2" &
pid=$!
trap 'kill "$pid" 2>/dev/null || :; wait "$pid" 2>/dev/null || :' EXIT
trap 'exit 1' HUP INT TERM
for ((n=0; n<50; n++)); do
    kill -0 "$pid"
    if [[ $(ss -H -ltnp "src $1 and sport = :$2") == *"pid=$pid,"* ]]; then
        printf 'VMPERF_READY:%s\n' "$4"
        read -r _ || :
        exit
    fi
    sleep .1
done
echo 'Peer listener did not become ready' >&2
exit 1
'''


def ssh(host, script, *args, interactive=False, control=None):
    options = ['-t'] if interactive else ['-o', 'BatchMode=yes']
    if control:
        options.extend(('-o', f'ControlPath={control}'))
    return ['ssh', *SSH_OPTIONS, *options, host,
            shlex.join(['bash', '-c', script, 'vmperf', *map(str, args)])]


def remote(host, script, *args, interactive=False, control=None, **kwargs):
    return subprocess.run(ssh(host, script, *args, interactive=interactive, control=control),
                          check=True, **kwargs)


def capture(host, script, *args, control=None):
    return remote(host, script, *args, control=control, stdout=subprocess.PIPE, text=True).stdout


def stage_env(path, guest):
    if not path:
        return ''
    root = shlex.quote(path)
    bin_path = '$tools/bin:$tools/usr/bin' if guest else '$tools'
    lib_path = '$tools/usr/lib64' if guest else '$tools'
    return f'tools={root}; export PATH="{bin_path}:$PATH" LD_LIBRARY_PATH="{lib_path}"; '


def scp(*args, control=None):
    options = ['-o', f'ControlPath={control}'] if control else []
    subprocess.run(['scp', '-q', '-o', 'BatchMode=yes', *SSH_OPTIONS, *options, *map(str, args)], check=True)


def host_label(host, sgr='1;36'):
    return paint(host, sgr) if terminal_colors() else host


def check_iperf(ssh_cmd, guest, peer, peer_ip, port, prefix):
    colored = terminal_colors()
    for reverse, sgr in ((False, '36'), (True, '35')):
        source, destination = (peer, guest) if reverse else (guest, peer)
        heading = f'iperf3 check: {source} → {destination}'
        print(paint(heading, f'1;{sgr}') if colored else heading, flush=True)
        script = prefix + 'exec timeout 15s iperf3 --forceflush -c "$1" -p "$2" -t 3'
        if reverse:
            script += ' -R'
        command = ssh_cmd(guest, script, peer_ip, port)
        if not colored:
            subprocess.run(command, check=True)
            continue
        with subprocess.Popen(command, stdout=subprocess.PIPE, text=True, errors='replace') as process:
            for line in process.stdout:
                print(paint(line.rstrip('\n'), sgr), flush=True)
            if process.wait():
                raise subprocess.CalledProcessError(process.returncode, command)


def run(args, control=None, cleanup=None):
    guest, peer = args.guest, args.peer
    rocky = control is not None
    ssh_cmd = partial(ssh, control=control)
    execute = partial(remote, control=control)
    read_remote = partial(capture, control=control)
    copy = partial(scp, control=control)
    prefix = stage_env(args.guest_tools, True)
    peer_env = stage_env(args.peer_tools, False)
    peer_bin = str(Path(args.peer_tools) / 'iperf3') if args.peer_tools else '/usr/bin/iperf3'
    identities = []
    for host in (guest, peer):
        distro, label = (ROCKY, 'Rocky Linux 10') if rocky else (RHEL, 'RHEL 9')
        # Cloned VMs can share a machine-id; their running kernels have distinct boot IDs.
        output = read_remote(host, distro + f' || {{ echo "{label} required" >&2; exit 1; }}; '
                             'printf "VMPERF_HOST %s %s\\n" "$(cat /proc/sys/kernel/random/boot_id)" "$(systemd-detect-virt)"')
        identity = re.search(r'^VMPERF_HOST ([a-f0-9-]{36}) ([\w-]+)$', output, re.M)
        if not identity:
            raise ValueError(f'Cannot identify {host}')
        identities.append(identity.groups())
    if identities[0][0] == identities[1][0]:
        raise ValueError('Guest and peer must be different hosts')
    peer_virt = identities[1][1]
    if peer_virt != 'none':
        if not args.allow_virtual_peer:
            raise ValueError(f'Peer reports {peer_virt}; choose an off-platform peer or explicitly allow a smoke test')
        print(f'Warning: peer reports {peer_virt}; treat this as a smoke test.', file=sys.stderr)
    if rocky:
        for host, packages in (
            (guest, ('python3', 'fio', 'fio-engine-libaio', 'iperf3', 'util-linux', 'iproute')),
            (peer, ('iperf3', 'iproute')),
        ):
            print(f'{host_label(host, "1;36" if host == guest else "1;35")}: '
                  'checking packages; sudo may prompt if installation is needed.', flush=True)
            execute(host, INSTALL, *packages, interactive=True)
    elif args.install:
        execute(guest, 'sudo dnf install python3 fio fio-engine-libaio iperf3 util-linux iproute', interactive=True)
        execute(peer, 'sudo dnf install iperf3 lksctp-tools iproute', interactive=True)

    engine = '"$tools/usr/lib64/fio/fio-libaio.so"' if args.guest_tools else 'libaio'
    guest_info = read_remote(guest, 'set -eu; ' + prefix +
                          'python3 --version; fio --version | grep "^fio-"; fio --enghelp=' + engine +
                          '; iperf3 --version; [[ -d $1 && -w $1 ]]; '
                          'read -r target fs < <(findmnt -rn -T "$1" -o TARGET,FSTYPE); '
                          '[[ $fs != tmpfs && $fs != ramfs && ( $target != / || $2 == yes ) ]] || '
                          '{ echo "Use dedicated disk-backed scratch (root requires --allow-root-volume)" >&2; exit 1; }; '
                          'free=$(df -Pm -- "$1" | awk \'NR==2 {print $4}\'); '
                          '((free >= $3 + 1024)) || { echo "Insufficient scratch space" >&2; exit 1; }; '
                          'findmnt -T "$1"; df -h -- "$1"; ip -o -4 route get "$4"',
                          args.scratch, 'yes' if args.allow_root_volume else 'no', args.size_mib or 4096, args.peer_ip)
    peer_info = read_remote(peer, 'set -eu; ' + peer_env + '"$1" --version', peer_bin)
    if rocky:
        open_peer_firewall(args, guest_info, execute, cleanup)
    token = uuid4().hex[:12]
    run_id = f'{args.phase}-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{token}'
    local_dir = Path('results') / run_id
    local_dir.mkdir(parents=True, mode=0o700)
    (local_dir / 'preflight.txt').write_text(f'Guest: {guest} ({identities[0][1]})\n{guest_info}\n'
                                            f'Peer: {peer} ({peer_virt})\n{peer_info}')
    print(f'Local results: {local_dir}', flush=True)
    work = f'vmperf-{run_id}'
    execute(guest, 'umask 077; mkdir -- "$1"', work)
    copy(RUNNER, f'{guest}:{work}/')
    log = local_dir / 'peer.log'
    result = 1
    with log.open('wb') as out:
        server = subprocess.Popen(ssh_cmd(peer, peer_env + PEER, args.peer_ip, args.port, peer_bin, token),
                                  stdin=subprocess.PIPE, stdout=out, stderr=subprocess.STDOUT)
        try:
            for _ in range(150):
                if server.poll() is not None:
                    raise ValueError(f'Peer failed to start; see {log}')
                if f'VMPERF_READY:{token}\n'.encode() in log.read_bytes():
                    break
                time.sleep(.1)
            else:
                raise ValueError(f'Peer readiness timed out; see {log}')
            check_iperf(ssh_cmd, guest, peer, args.peer_ip, args.port, prefix)
            flags = []
            for flag in PROFILE_FLAGS:
                value = getattr(args, flag.replace('-', '_'))
                if value is not None:
                    flags.extend((f'--{flag}', str(value)))
            if args.allow_root_volume:
                flags.append('--allow-root-volume')
            color_env = 'VMPERF_COLOR=1 ' if terminal_colors() else 'VMPERF_COLOR=0 '
            result = subprocess.run(ssh_cmd(guest, 'set -eu; umask 077; ' + prefix +
                                       'cd -- "$1"; shift; ' + color_env + 'python3 vmperf.py run "$@"', work,
                                       '--vm', args.vm, '--phase', args.phase, '--scratch', args.scratch,
                                       '--peer', args.peer_ip, '--port', args.port, '--out', 'results', *flags)).returncode
        finally:
            server.stdin.close()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
                print(f'Peer SSH did not exit cleanly; check {peer}:{args.port}', file=sys.stderr)
            if result == 0 and server.returncode:
                result = 1
    copy('-r', f'{guest}:{work}/results', local_dir / 'raw')
    with (local_dir / 'report.txt').open('w') as report:
        rendered = subprocess.run([sys.executable, RUNNER, 'report', '--baseline', local_dir / 'raw'], stdout=report)
    return result or rendered.returncode


def open_peer_firewall(args, guest_info, execute, cleanup):
    status = execute(args.peer, 'if systemctl is-active --quiet firewalld; then echo active; fi',
                     stdout=subprocess.PIPE, text=True).stdout
    if status.strip() != 'active':
        return
    match = re.search(r'\bsrc\s+(\S+)', guest_info.splitlines()[-1])
    if not match:
        raise ValueError('Cannot determine the guest IPv4 source for the peer firewall')
    source = IPv4Address(match[1])
    rule = f'rule family="ipv4" source address="{source}/32" destination address="{args.peer_ip}/32" port port="{args.port}" protocol="tcp" accept'
    firewall = r'''
set -eu
fw=(firewall-cmd)
((EUID == 0)) || fw=(sudo firewall-cmd)
iface=$(ip -o -4 addr show | awk -v ip="$1" '{split($4,a,"/"); if(a[1]==ip){print $2; exit}}')
[[ -n $iface ]] || { echo "Peer IP is not assigned to this host" >&2; exit 1; }
zone=$("${fw[@]}" --get-zone-of-interface="$iface") || zone=$("${fw[@]}" --get-default-zone)
if [[ $3 == remove ]]; then
    "${fw[@]}" --zone="$zone" --remove-rich-rule="$2"
else
    if "${fw[@]}" --zone="$zone" --query-rich-rule="$2" >/dev/null; then exit 42; fi
    "${fw[@]}" --zone="$zone" --add-rich-rule="$2" --timeout=3600
fi
'''
    peer_label = host_label(args.peer, '1;35')
    print(f'{peer_label}: allowing {source} to reach TCP {args.port} for this run; sudo may prompt.', flush=True)
    try:
        execute(args.peer, firewall, args.peer_ip, rule, 'add', interactive=True)
    except subprocess.CalledProcessError as exc:
        if exc.returncode != 42:
            raise
    else:
        def remove_rule():
            print(f'{peer_label}: removing the temporary iperf3 firewall rule for TCP {args.port}; '
                  'sudo on the peer may prompt for your password.', flush=True)
            execute(args.peer, firewall, args.peer_ip, rule, 'remove', interactive=True)

        cleanup.callback(remove_rule)


def prompt(label, default=''):
    return input(f'{label}' + (f' [{default}]' if default else '') + ': ').strip() or default


def interactive(parser):
    guest = prompt('Test VM SSH hostname (or user@host)')
    peer = prompt('External iperf target SSH hostname (or user@host)')
    hosts = []
    for host, sgr in ((guest, '1;36'), (peer, '1;35')):
        if not SSH_TARGET.fullmatch(host):
            raise ValueError('Enter a hostname or user@host for both VMs')
        if '@' not in host:
            user = prompt(f'SSH user for {host_label(host, sgr)} (Enter to use SSH config/default)')
            if user:
                host = f'{user}@{host}'
        hosts.append(host)
    flags = ['--guest', hosts[0], '--peer', hosts[1],
             '--vm', prompt('VM name for results', guest.split('@')[-1]),
             '--phase', prompt('Phase (vmware or openshift)', 'vmware'),
             '--port', prompt('iperf TCP port', '5201'), '--allow-virtual-peer']
    if not all(SSH_TARGET.fullmatch(host) for host in hosts):
        raise ValueError('Invalid SSH user or hostname')
    if prompt('Use short smoke-test profiles? (y/N)').lower() in ('y', 'yes'):
        flags.extend(('--size-mib', '64', '--reps', '1',
                      '--storage-seconds', '2', '--storage-warmup', '0',
                      '--network-seconds', '2', '--network-warmup', '0'))
    with TemporaryDirectory(prefix='vp-') as directory, ExitStack() as cleanup:
        control = str(Path(directory) / '%C')
        options = ['ssh', *SSH_OPTIONS, '-o', f'ControlPath={control}']
        for host in dict.fromkeys(hosts):
            label = host_label(host, '1;36' if host == hosts[0] else '1;35')
            print(f'Connecting to {label}; OpenSSH may prompt for a password or key passphrase.', flush=True)
            subprocess.run([*options, '-o', 'BatchMode=no', '-M', '-f', '-N', host], check=True)
            cleanup.callback(subprocess.run, [*options, '-O', 'exit', host], stderr=subprocess.DEVNULL)
        address = capture(hosts[1], 'set -- $SSH_CONNECTION; printf "%s\\n" "$3"', control=control).strip()
        flags.extend(('--peer-ip', prompt('Peer bind IPv4 (RFC 1918)', address)))
        home = capture(hosts[0], 'printf "%s\\n" "$HOME"', control=control).strip()
        flags.extend(('--scratch', prompt('Existing writable guest scratch directory', home)))
        if prompt('Allow testing the guest root filesystem? (y/N)').lower() in ('y', 'yes'):
            flags.append('--allow-root-volume')
        return run(parse_args(parser, flags), control=control, cleanup=cleanup)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--guest', required=True, help='SSH host or user@host')
    parser.add_argument('--peer', required=True, help='SSH host or user@host')
    parser.add_argument('--peer-ip', required=True, type=IPv4Address, help='Approved private peer bind address')
    parser.add_argument('--port', type=int, default=5201)
    parser.add_argument('--vm', required=True)
    parser.add_argument('--phase', required=True, choices=('vmware', 'openshift'))
    parser.add_argument('--scratch', required=True, help='Absolute writable guest scratch directory')
    parser.add_argument('--install', action='store_true', help='Interactively install system packages using sudo dnf')
    parser.add_argument('--allow-root-volume', action='store_true')
    parser.add_argument('--allow-virtual-peer', action='store_true', help='Allow a virtualized peer for a smoke test')
    parser.add_argument('--guest-tools', help='Absolute path to an extracted EL9 guest tool tree')
    parser.add_argument('--peer-tools', help='Absolute path to a directory containing iperf3 and its shared libraries')
    for flag in PROFILE_FLAGS:
        parser.add_argument(f'--{flag}', type=int, help='Override the corresponding vmperf.py default')
    try:
        if len(sys.argv) == 1:
            return interactive(parser)
        return run(parse_args(parser))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(2, f'vmperf: {exc}\n')
    except (KeyboardInterrupt, EOFError):
        parser.exit(130, 'vmperf: interrupted\n')


def parse_args(parser, flags=None):
    args = parser.parse_args(flags)
    for host in (args.guest, args.peer):
        if not SSH_TARGET.fullmatch(host):
            parser.error('SSH targets must be host aliases or user@host')
    if not any(args.peer_ip in network for network in PRIVATE_NETWORKS):
        parser.error('--peer-ip must be an RFC 1918 IPv4 address')
    if not 1 <= args.port <= 65535:
        parser.error('--port must be between 1 and 65535')
    for path in (args.scratch, args.guest_tools, args.peer_tools):
        if path is not None and not Path(path).is_absolute():
            parser.error('Scratch and tool paths must be absolute')
    if args.install and (args.guest_tools or args.peer_tools):
        parser.error('--install cannot be used with staged tools')
    for flag in PROFILE_FLAGS:
        value = getattr(args, flag.replace('-', '_'))
        if value is not None and value < (0 if flag.endswith('warmup') else 1):
            parser.error(f'invalid --{flag}')
    return args


if __name__ == '__main__':
    sys.exit(main())

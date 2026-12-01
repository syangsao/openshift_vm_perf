#!/usr/bin/env python3
"""Run vmperf between two RHEL SSH targets and collect the artifacts locally."""
import argparse
from datetime import datetime, timezone
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time
from uuid import uuid4


RUNNER = Path(__file__).resolve().with_name('vmperf.py')
PRIVATE_NETWORKS = tuple(map(IPv4Network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))
PROFILE_FLAGS = ('size-mib', 'reps', 'storage-seconds', 'storage-warmup',
                 'network-seconds', 'network-warmup')
RHEL = '. /etc/os-release; [[ $ID == rhel && ${VERSION_ID%%.*} == 9 ]]'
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


def ssh(host, script, *args, interactive=False, **kwargs):
    options = ['-t'] if interactive else ['-o', 'BatchMode=yes']
    return ['ssh', *options, '-o', 'ConnectTimeout=5', '-o', 'ServerAliveInterval=5',
            '-o', 'ServerAliveCountMax=2', host, shlex.join(['bash', '-c', script, 'vmperf', *map(str, args)])]


def remote(host, script, *args, interactive=False, **kwargs):
    return subprocess.run(ssh(host, script, *args, interactive=interactive), check=True, **kwargs)


def capture(host, script, *args):
    return remote(host, script, *args, stdout=subprocess.PIPE, text=True).stdout


def stage_env(path, guest):
    if not path:
        return ''
    root = shlex.quote(path)
    bin_path = '$tools/bin:$tools/usr/bin' if guest else '$tools'
    lib_path = '$tools/usr/lib64' if guest else '$tools'
    return f'tools={root}; export PATH="{bin_path}:$PATH" LD_LIBRARY_PATH="{lib_path}"; '


def scp(*args):
    subprocess.run(['scp', '-q', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', *map(str, args)], check=True)


def run(args):
    guest, peer = args.guest, args.peer
    prefix = stage_env(args.guest_tools, True)
    peer_env = stage_env(args.peer_tools, False)
    peer_bin = str(Path(args.peer_tools) / 'iperf3') if args.peer_tools else '/usr/bin/iperf3'
    identities = []
    for host in (guest, peer):
        output = capture(host, RHEL + ' || { echo "RHEL 9 required" >&2; exit 1; }; '
                         'printf "VMPERF_HOST %s %s\n" "$(cat /etc/machine-id)" "$(systemd-detect-virt)"')
        identity = re.search(r'^VMPERF_HOST ([a-f0-9]{32}) ([\w-]+)$', output, re.M)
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
    if args.install:
        remote(guest, 'sudo dnf install python3 fio fio-engine-libaio iperf3 util-linux iproute', interactive=True)
        remote(peer, 'sudo dnf install iperf3 lksctp-tools iproute', interactive=True)

    engine = '"$tools/usr/lib64/fio/fio-libaio.so"' if args.guest_tools else 'libaio'
    guest_info = capture(guest, 'set -eu; ' + prefix +
                          'python3 --version; fio --version | grep "^fio-"; fio --enghelp=' + engine +
                          '; iperf3 --version; [[ -d $1 && -w $1 ]]; '
                          'read -r target fs < <(findmnt -rn -T "$1" -o TARGET,FSTYPE); '
                          '[[ $fs != tmpfs && $fs != ramfs && ( $target != / || $2 == yes ) ]] || '
                          '{ echo "Use dedicated disk-backed scratch (root requires --allow-root-volume)" >&2; exit 1; }; '
                          'free=$(df -Pm -- "$1" | awk \'NR==2 {print $4}\'); '
                          '((free >= $3 + 1024)) || { echo "Insufficient scratch space" >&2; exit 1; }; '
                          'findmnt -T "$1"; df -h -- "$1"; ip route get "$4"',
                          args.scratch, 'yes' if args.allow_root_volume else 'no', args.size_mib or 4096, args.peer_ip)
    peer_info = capture(peer, 'set -eu; ' + peer_env + '"$1" --version', peer_bin)
    token = uuid4().hex[:12]
    run_id = f'{args.phase}-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{token}'
    local_dir = Path('results') / run_id
    local_dir.mkdir(parents=True, mode=0o700)
    (local_dir / 'preflight.txt').write_text(f'Guest: {guest} ({identities[0][1]})\n{guest_info}\n'
                                            f'Peer: {peer} ({peer_virt})\n{peer_info}')
    print(f'Local results: {local_dir}', flush=True)
    work = f'vmperf-{run_id}'
    remote(guest, 'umask 077; mkdir -- "$1"', work)
    scp(RUNNER, f'{guest}:{work}/')
    log = local_dir / 'peer.log'
    result = 1
    with log.open('wb') as out:
        server = subprocess.Popen(ssh(peer, peer_env + PEER, args.peer_ip, args.port, peer_bin, token),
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
            remote(guest, 'set -eu; ' + prefix + 'timeout 15s iperf3 -c "$1" -p "$2" -t 3; '
                   'timeout 15s iperf3 -c "$1" -p "$2" -t 3 -R', args.peer_ip, args.port)
            flags = []
            for flag in PROFILE_FLAGS:
                value = getattr(args, flag.replace('-', '_'))
                if value is not None:
                    flags.extend((f'--{flag}', str(value)))
            if args.allow_root_volume:
                flags.append('--allow-root-volume')
            result = subprocess.run(ssh(guest, 'set -eu; umask 077; ' + prefix +
                                       'cd -- "$1"; shift; exec python3 vmperf.py run "$@"', work,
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
    scp('-r', f'{guest}:{work}/results', local_dir / 'raw')
    with (local_dir / 'report.txt').open('w') as report:
        rendered = subprocess.run([sys.executable, RUNNER, 'report', '--baseline', local_dir / 'raw'], stdout=report)
    return result or rendered.returncode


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
    args = parser.parse_args()
    for host in (args.guest, args.peer):
        if not re.fullmatch(r'(?:[\w.-]+@)?[a-zA-Z0-9_][\w.-]*', host):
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
    try:
        return run(args)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(2, f'vmperf-rhel: {exc}\n')
    except KeyboardInterrupt:
        parser.exit(130, 'vmperf-rhel: interrupted\n')


if __name__ == '__main__':
    sys.exit(main())

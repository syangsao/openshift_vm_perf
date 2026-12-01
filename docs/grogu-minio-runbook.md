# Grogu → MinIO benchmark runbook

This run exercises the repository's short VMware profile, not a migration. Grogu (`grogu.syangsao.lab`) was the guest under test; MinIO (`minio.syangsao.net`) was the separate Linux endpoint. **Both returned `vmware` from `systemd-detect-virt`.** MinIO is not an off-platform reference for a VMware-to-OpenShift comparison. For a migration baseline, use a wired peer outside both platforms and repeat the VMware run before migrating. No VM was moved.

The commands use private LAN addresses and existing SSH access. Do not expose the listener publicly. Run only during a quiet window: fio intentionally measures Grogu's XFS root volume, and TCP sends uncapped traffic. This does not measure dedicated VM storage or MinIO object storage.

## 1. Preflight from the workstation

Run from the repository root. OpenSSH (`ssh`, `scp`) and Python 3 are needed on the workstation; no Python packages are required. The runner tested was from commit `975fed7099072cc4a0dd64d9c2ad7ea8d77b7577`.

```bash
git rev-parse HEAD
getent ahostsv4 grogu.syangsao.lab
getent ahostsv4 minio.syangsao.net
ssh -o BatchMode=yes grogu.syangsao.lab 'hostname -f; cat /etc/os-release; systemd-detect-virt; nproc; free -h; findmnt -T "$HOME"; df -h "$HOME"; ip route get 192.168.40.30; ip link show ens192; uptime; rpm -q python3 git fio fio-engine-libaio iperf3 libaio liburing util-linux iproute openssh-clients lksctp-tools'
ssh -o BatchMode=yes minio.syangsao.net 'hostname -f; cat /etc/os-release; systemd-detect-virt; ip -br addr; ss -ltn "sport = :55201"; rpm -q iperf3 lksctp-tools; firewall-cmd --state'
```

Grogu: RHEL 9.7, 2 vCPUs, 7.5 GiB RAM, XFS `/` with 7.5 GiB free at preflight. `ens192`, MTU 1500, source `192.168.40.4`. The 1 GiB test requires at least 2 GiB free. MinIO: RHEL 9.4, `192.168.40.30` on `ens192`; TCP 55201 was unused and firewalld reported `not running`. That does not establish the absence of other firewall rules. On other hosts, verify that only approved clients can reach the bound address and port. No firewall rules or services were changed for this run.

## 2. Prepare tools without system installs

No RPMs were installed during this run. Grogu already had Python 3.9.25, Git, `util-linux`, `iproute`, OpenSSH and `lksctp-tools-1.0.19-3.el9_4.x86_64`. The existing `$HOME/vmperf-tools.XbroUL` tree held these unpacked x86-64 RPMs:

- `fio-3.35-1.el9.x86_64.rpm`
- `fio-engine-libaio-3.35-1.el9.x86_64.rpm`
- `iperf3-3.9-17.el9_8.1.x86_64.rpm`
- `libaio-0.3.112-1.el9.x86_64.rpm`
- `liburing-2.12-1.el9.x86_64.rpm`

For a fresh EL9 guest, use `sudo dnf install python3 git fio fio-engine-libaio iperf3 util-linux iproute openssh-clients` with approved repositories, or follow the [RPM extraction and wrapper procedure](setup-runbook.md#el9-without-sudo-the-pilot-workaround). The wrapper already on Grogu translated `--ioengine=libaio` but not `--enghelp=libaio`, so the original help probe failed. Verify the plugin directly with its full path for that wrapper:

```bash
ssh -o BatchMode=yes grogu.syangsao.lab 't=$HOME/vmperf-tools.XbroUL; export PATH="$t/bin:$t/usr/bin:$PATH" LD_LIBRARY_PATH="$t/usr/lib64"; python3 --version; fio --version; "$t/usr/bin/fio" --enghelp="$t/usr/lib64/fio/fio-libaio.so"; iperf3 --version; ldd "$t/usr/bin/iperf3"'
```

MinIO did not have `iperf3` or `lksctp-tools`; noninteractive sudo required a password. Instead of installing system packages, copy the already staged EL9 binary and its two missing libraries into a private user directory via the workstation. `scp` follows the source library symlinks, leaving files with the SONAMEs the loader expects. The peer's system glibc, OpenSSL and zlib provided the remaining dependencies. If `ldd` reports any `not found`, stop; use a matching, trusted build. On a fresh EL9 peer with admin access, prefer `sudo dnf install iperf3` from approved repositories (not run here).

```bash
peer=minio.syangsao.net
guest=grogu.syangsao.lab
stage=$(mktemp -d)
scp -q -o BatchMode=yes "$guest:vmperf-tools.XbroUL/usr/bin/iperf3" \
  "$guest:vmperf-tools.XbroUL/usr/lib64/libiperf.so.0" \
  "$guest:/lib64/libsctp.so.1" "$stage/"
peer_stage=vmperf-peer-$(date -u +%Y%m%dT%H%M%SZ)
scp -qr -o BatchMode=yes "$stage" "$peer:$peer_stage"
printf '%s\n' "$peer_stage"
ssh -o BatchMode=yes "$peer" "cd '$peer_stage' && LD_LIBRARY_PATH=\$PWD ldd ./iperf3 && LD_LIBRARY_PATH=\$PWD ./iperf3 --version"
rm -r -- "$stage"
```

The run used `vmperf-peer-20261201T172808Z`. The client and server both reported iperf3 3.9.

## 3. Start the peer, run all profiles, copy the artifacts

In the same workstation Bash shell, start only if the preflight confirms the port is unused. The listener binds only to the peer's private IP; a 240-second timeout bounds the short run. Use a fresh staging directory if repeating the procedure. Start the block from the repository root.

```bash
(
set -e
mkdir -p results
run=vmware-grogu-minio-$(date -u +%Y%m%dT%H%M%SZ)
printf '%s\n' "$run"
ssh -o BatchMode=yes "$guest" "mkdir -p '$run'"
scp -q -o BatchMode=yes vmperf.py "$guest:$run/"
ssh -o BatchMode=yes "$peer" "cd '$peer_stage' && echo \$\$ > server.pid && export LD_LIBRARY_PATH=\$PWD && exec timeout 240s ./iperf3 -s -B 192.168.40.30 -p 55201" > "results/$run-peer.log" 2>&1 &
listener=$!
cleanup() {
  ssh -o BatchMode=yes "$peer" "cd '$peer_stage' && kill -TERM \$(cat server.pid)" >/dev/null 2>&1 || true
  wait "$listener" || true
}
trap cleanup EXIT
for ((i=0; i<10; i++)); do
  if ssh -o BatchMode=yes "$peer" 'ss -H -ltn "src 192.168.40.30 and sport = :55201"' | grep -q '^LISTEN'; then break; fi
  sleep 1
done
test "$i" -lt 10
ssh -o BatchMode=yes "$guest" "bash -se -- '$run'" <<'EOF'
t=$HOME/vmperf-tools.XbroUL
export PATH="$t/bin:$t/usr/bin:$PATH" LD_LIBRARY_PATH="$t/usr/lib64"
cd "$HOME/$1"
sha256sum vmperf.py
ip route get 192.168.40.30
iperf3 -c 192.168.40.30 -p 55201 -t 3
iperf3 -c 192.168.40.30 -p 55201 -t 3 -R
python3 vmperf.py run --vm grogu --phase vmware --scratch "$HOME" --allow-root-volume --peer 192.168.40.30 --port 55201 --out results --size-mib 1024 --reps 3 --storage-seconds 10 --storage-warmup 2 --network-seconds 5 --network-warmup 2
EOF
scp -qr -o BatchMode=yes "$guest:$run/results" "results/$run"
python3 vmperf.py report --baseline "results/$run" --verbose
)
ssh -o BatchMode=yes "$peer" 'ss -H -ltn "sport = :55201"'
```

The final `ss` should show no listener. If a preflight or profile fails, check the workstation's `results/<run>-peer.log` and the guest's `~/<run>/results/` for `run.json`, `prepare.stderr`, and per-profile JSON and stderr files. Retain the complete directory and rerun into a new one. Keep raw files local.

## 4. Observed results

Run `vmware-grogu-minio-20261201T172824Z` completed all 15 measurements. The two connectivity probes also passed. The copied runner's SHA-256 was `b6affac2c719196d1639284762f81736dc1d3008c51d249a31734def14f8d904`. The workstation report exited successfully after reading the copied artifacts.

| Profile | Unit | Run 1 | Run 2 | Run 3 | Median |
|---|---|---:|---:|---:|---:|
| Sequential read | MiB/s | 405.25 | 1,548.86 | 1,533.62 | 1,533.62 |
| Sequential write | MiB/s | 295.18 | 212.68 | 252.78 | 252.78 |
| Random read | IOPS | 1,898.36 | 1,036.55 | 835.06 | 1,036.55 |
| Random read p95 completion latency | ms | 0.23 | 0.46 | 1.22 | 0.46 |
| Random read p99 completion latency | ms | 14.61 | 22.15 | 28.97 | 22.15 |
| TCP Grogu → MinIO | Mbps | 1,254.80 | 1,230.83 | 1,248.79 | 1,248.79 |
| TCP MinIO → Grogu | Mbps | 1,363.91 | 1,367.82 | 1,233.50 | 1,363.91 |

Sequential read ranged from 405 to 1,549 MiB/s. Treat these numbers as evidence that the procedure ran, not as acceptance thresholds.

For an actual migration comparison, see [Repeat on OpenShift Virtualization](setup-runbook.md#5-repeat-on-openshift-virtualization). Record the source datastore policy and candidate StorageClass; neither was measured by the guest preflight. Use the same revision, client and server versions, off-platform peer IP/port, VM label, volume type, and flags in both phases. Do not compare this smoke run against an OpenShift run using a different peer.

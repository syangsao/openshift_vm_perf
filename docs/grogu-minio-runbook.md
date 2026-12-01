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

## 2. Prepare Grogu's tools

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

## 3. Install the MinIO peer packages

From the workstation, open **terminal A** and log in interactively so `sudo` can prompt for a password:

```bash
ssh -t minio.syangsao.net
```

On **MinIO**, install the packages from your approved RHEL repositories:

```bash
sudo dnf install iperf3 lksctp-tools
```

If DNF cannot find the packages, check which repositories are enabled before proceeding:

```bash
sudo dnf repolist --enabled
```

Verify the installed RPM versions:

```bash
rpm -q iperf3 lksctp-tools
```

Verify the server executable and record its version. Use the same peer version for both phases of a migration comparison.

```bash
/usr/bin/iperf3 --version
```

## 4. Start the peer, one command at a time

Stay in **terminal A** on MinIO.

1. Confirm `192.168.40.30` is assigned to `ens192`. Stop if it isn't.

   ```bash
   ip -br -4 addr show dev ens192
   ```

2. Check that nothing is listening on TCP 55201. Stop if this prints a listener.

   ```bash
   ss -H -ltn 'sport = :55201'
   ```

3. Check whether firewalld is running. Before starting the listener, verify that TCP 55201 on the lab interface is reachable only by the approved client. If a firewall change is needed, use the site's approved procedure to permit TCP 55201 from `192.168.40.4` only. Do not disable the firewall or expose the port publicly.

   ```bash
   firewall-cmd --state
   ```

4. Start the server in the foreground, bound to the private LAN address. No `sudo` is needed. Wait for `Server listening on 55201`; if startup fails, stop here.

   ```bash
   /usr/bin/iperf3 -s -B 192.168.40.30 -p 55201
   ```

   Leave terminal A open while the guest runs. Stop the server with **Ctrl+C** as soon as the benchmark finishes or fails.

## 5. Run the guest benchmark and retrieve artifacts

In **terminal B** on the workstation, start from the repository root. Run one command per line; stop on any failure. Keep this terminal open so `$run` remains available after the guest session.

```bash
run=vmware-grogu-minio-$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p results
ssh -o BatchMode=yes grogu.syangsao.lab "mkdir '$run'"
scp -q -o BatchMode=yes vmperf.py "grogu.syangsao.lab:$run/"
ssh -t grogu.syangsao.lab "cd '$run' && exec bash"
```

On **Grogu**, load the staged tools, confirm the route, and test both directions. The route should use `ens192` with source `192.168.40.4`. Do not start the benchmark unless both probes succeed.

```bash
t=$HOME/vmperf-tools.XbroUL
export PATH="$t/bin:$t/usr/bin:$PATH" LD_LIBRARY_PATH="$t/usr/lib64"
sha256sum vmperf.py
ip route get 192.168.40.30
iperf3 -c 192.168.40.30 -p 55201 -t 3
iperf3 -c 192.168.40.30 -p 55201 -t 3 -R
```

Run all five short profiles:

```bash
python3 vmperf.py run --vm grogu --phase vmware --scratch "$HOME" --allow-root-volume \
  --peer 192.168.40.30 --port 55201 --out results --size-mib 1024 --reps 3 \
  --storage-seconds 10 --storage-warmup 2 --network-seconds 5 --network-warmup 2
```

Back in **terminal A** on MinIO, press **Ctrl+C** and verify the port is clear. This command should print nothing:

```bash
ss -H -ltn 'sport = :55201'
```

In **terminal B**, exit the Grogu shell:

```bash
exit
```

From the workstation shell, copy the complete result directory and print the report:

```bash
scp -qr -o BatchMode=yes "grogu.syangsao.lab:$run/results" "results/$run"
python3 vmperf.py report --baseline "results/$run" --verbose
```

If a preflight or profile fails, check MinIO's terminal output and the guest's `~/<run>/results/` for `run.json`, `prepare.stderr`, and per-profile JSON and stderr files. Retain partial artifacts and use a new run directory for a retry. Keep raw files local.

## 6. Observed results

Run `vmware-grogu-minio-20261201T172824Z` completed all 15 measurements, and both connectivity probes passed. That run used user-local iperf3 3.9 on both hosts: MinIO lacked the RPMs and noninteractive sudo required a password, so the binary, `libiperf.so.0`, and `libsctp.so.1` were staged in its user directory. No system RPMs were installed during the recorded run; the DNF procedure above replaces that workaround for future runs. The copied runner's SHA-256 was `b6affac2c719196d1639284762f81736dc1d3008c51d249a31734def14f8d904`. The workstation report exited successfully after reading the copied artifacts.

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

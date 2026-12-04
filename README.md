# Linux VM migration benchmarks

## Quick start: Rocky Linux 10 over SSH

Run from a workstation with Python 3 and OpenSSH access to both Rocky Linux 10 VMs. The test VM runs fio and the iperf3 client; the external target runs the iperf3 server outside the OpenShift cluster. No pip packages are needed.

```sh
git clone https://github.com/syangsao/openshift_vm_perf.git
cd openshift_vm_perf
python3 vmperf_rhel.py
```

Already cloned? Run `git pull` from the repository, then `python3 vmperf_rhel.py`.

| Prompt | Lab answer |
| --- | --- |
| Test VM SSH hostname | `test-vm2.syangsao.net` |
| External iperf target SSH hostname | `test-vm1.syangsao.net` |
| SSH user for each host | Enter the VM account, or type `user@host` at the hostname prompt. Press Enter to use your SSH configuration. |
| VM name for results | Enter to accept `test-vm2.syangsao.net`. |
| Phase | `vmware` for the baseline; `openshift` after migration. |
| iperf TCP port | Enter for `5201`. |
| Use short smoke-test profiles? | **Enter or `n` for three runs per profile.** Enter `y` for a quick, one-run smoke test. |
| Peer bind IPv4 | Accept the detected private IPv4 if reachable from the test VM. Otherwise use the peer's benchmark-interface IPv4. The lab used `192.168.40.170`. |
| Existing writable guest scratch directory | Use a disk-backed directory with at least 5 GiB free for the three-run profile, or 1,088 MiB for the smoke test. |
| Allow testing the guest root filesystem? | Leave off for dedicated scratch. The lab used the guest home directory on its XFS root volume and answered `y`. |

Verify unknown SSH host keys against the VM consoles. Enter passwords only at OpenSSH or sudo prompts and review DNF transactions before approving them. The script installs missing packages from the enabled Rocky repositories (`fio`, `fio-engine-libaio`, `iperf3`, and supporting tools on the test VM; `iperf3` and `iproute` on the peer). If firewalld is active on the peer, the script adds a temporary TCP rule scoped to the test VM's source address and removes it after the run. Other network firewalls must already allow the flow.

See [benchmark profiles](#benchmark-profiles) for the workload settings and timings. Results go to `results/<run-id>/`: open `report.txt` for individual runs and the median, and keep `raw/`, `preflight.txt`, and `peer.log` for troubleshooting. A complete report shows `Measured` on every row.

On a color-capable terminal, the test VM and peer are highlighted, the iperf3 checks use a different color for each direction, and the report highlights its headings and status. Set `NO_COLOR=1` for plain terminal output. Saved reports and raw artifacts remain plain.

### Example: three-run lab results

Run `vmware-20261204T122020Z-06b0d94280be` completed in 15m 15s with exit status 0. This measures the lab's XFS root volume and VMware peer, not a before/after migration comparison.

| Profile | Unit | Run 1 | Run 2 | Run 3 | Median |
| --- | --- | ---: | ---: | ---: | ---: |
| Sequential read | MiB/s | 934.11 | 973.52 | 945.74 | 945.74 |
| Sequential write | MiB/s | 358.76 | 316.08 | 323.96 | 323.96 |
| Random read | IOPS | 2,559.62 | 2,410.29 | 3,341.73 | 2,559.62 |
| Random read completion latency, p95 | ms | 0.38 | 0.33 | 0.32 | 0.33 |
| Random read completion latency, p99 | ms | 1.48 | 6.59 | 0.62 | 1.48 |
| TCP send (test VM → peer) | Mbps | 1,259.71 | 1,248.46 | 1,306.34 | 1,259.71 |
| TCP receive (peer → test VM) | Mbps | 1,208.56 | 1,270.41 | 1,168.67 | 1,208.56 |

See the [Rocky Linux 10.2 smoke-test report](docs/rocky10-smoke-test.md) for initial installation and repeat-run checks.

## Migration workflow

Run `vmperf.py` inside the Linux VM before and after migration. Run the report on your workstation. No Python packages required.

For a standalone checklist covering guest packages, scratch storage, peer connectivity, and result collection, see the [setup runbook](docs/setup-runbook.md).

For a worked EL9 example with exact commands, user-local dependencies, and a peer platform check, see the [Grogu → MinIO runbook](docs/grogu-minio-runbook.md).

```mermaid
flowchart TD
    A["Prepare Linux guest tools and scratch volume"] --> B["Run VMware baseline inside the guest"]
    P["Fixed external iperf3 peer"] -. "same endpoint" .-> B
    B --> C["Copy VMware results to workstation"]
    C --> D["Migrate VM to OpenShift Virtualization"]
    D --> E["Verify scratch mount and rerun the same profiles"]
    P -. "same endpoint" .-> E
    E --> F["Copy OpenShift results to workstation"]
    C --> G["Compare both result directories in the terminal"]
    F --> G
```

## Automated RHEL-to-RHEL runs

Run [`vmperf_rhel.py`](vmperf_rhel.py) from a workstation to prepare a separate RHEL 9 peer, run the benchmark over SSH, and save the raw artifacts and boxed report under `./results/`. The [RHEL automation runbook](docs/rhel-automation.md) covers package installation, prerequisites, and comparison.

## Manual procedure

## 1. Install and verify the guest tools

Use your distro's package manager on the VMware guest:

```sh
# RHEL 9: requires access to the enabled RHEL repositories.
sudo dnf install python3 git fio fio-engine-libaio iperf3 util-linux iproute

# Ubuntu/Debian: use this instead of dnf.
sudo apt-get update
sudo apt-get install python3 git fio iperf3 util-linux iproute2
```

```sh
python3 --version
fio --version                 # Must identify itself as fio-<version>.
fio --enghelp=libaio           # Must list engine options, not an engine error.
iperf3 --version
git clone https://github.com/syangsao/openshift_vm_perf.git
cd openshift_vm_perf
git rev-parse HEAD             # Record this; use the same revision after migration.
```

The runner does not require root. If `fio --version` identifies a Python GIS tool instead, use the distro's Flexible I/O Tester executable and fix the guest's `PATH`.

## 2. Prepare a writable scratch directory

Attach and mount a scratch volume using your normal provisioning process. Pick a storage policy representative of the disk you want to measure. On the guest, check the mount **before** creating the benchmark directory:

```sh
mountpoint /mnt/benchmark      # Stop if this is not a mount point.
sudo install -d -o "$(id -u)" -g "$(id -g)" /mnt/benchmark/vmperf
findmnt -T /mnt/benchmark/vmperf
df -h /mnt/benchmark/vmperf
test -w /mnt/benchmark/vmperf
```

Confirm `findmnt` shows the intended filesystem and that `df` shows at least 5 GiB available for the default run (4 GiB file plus 1 GiB reserved). The runner fills and removes its own temporary file. Do not point it at a block device. If you intentionally want to measure the root volume, use `--scratch "$HOME" --allow-root-volume` and record that choice.

## 3. Start a fixed network peer

Pick a wired Linux host outside both virtualization platforms that both versions of the guest can reach. Install `iperf3` there and record its version. Run the server in a dedicated terminal; replace the example IP with the peer's actual address:

```sh
PEER_IP=192.0.2.10
iperf3 -s -B "$PEER_IP" -p 5201
```

Allow inbound **TCP 5201 from the test guest** on the peer firewall. Use the same host, address, port, and server version in both phases. From the guest, set `PEER_IP` again (it is a different shell) and check both directions before collecting results:

```sh
PEER_IP=192.0.2.10             # Replace with the same actual peer address.
ip route get "$PEER_IP"         # Confirm the intended guest interface and source IP.
iperf3 -c "$PEER_IP" -p 5201 -t 3
iperf3 -c "$PEER_IP" -p 5201 -t 3 -R
```

If either check fails, verify server binding, firewall rules, and routing before starting the suite. Stop the server with Ctrl+C when finished; restart it with the same settings for the next phase.

## 4. Collect the VMware baseline and copy it off the VM

Run during a quiet window, away from backups and migration activity. The tests are uncapped. Defaults are three repetitions, 60 seconds of measured storage I/O after 15 seconds of warm-up, and 30 seconds of measured TCP throughput after 5 seconds of warm-up.

```sh
# VMware guest, from the repository directory:
python3 vmperf.py run --vm linux-vm --phase vmware \
  --scratch /mnt/benchmark/vmperf --peer "$PEER_IP" --out results/vmware
```

The output directory must not already exist. If the runner reports an incomplete profile, inspect its `.stderr` and `.json` files; use a new output directory for a rerun. Record vCPU, RAM, the VMware datastore policy, guest NIC/MTU, and any unusual background load.

```sh
# Workstation, from its own clone of the repository:
mkdir -p results
scp -r vm-user@vmware-guest:openshift_vm_perf/results/vmware results/
python3 vmperf.py report --baseline results/vmware --verbose
```

Keep the entire result directory, including `run.json`. Replace the example SSH login and adjust the remote path if you cloned somewhere other than the guest home directory.

## 5. Rerun after migration and compare

After the migrated VM is stable, verify the mount, available space, guest tooling, and network path again. Use the same script revision, VM ID, tool versions, peer, repetitions, file size, and timings. Record the OpenShift StorageClass and any changes to the guest NIC or network path. Change only the phase and output directory in the command below; use the new scratch path if its mount point differs.

```sh
# OpenShift guest, from the repository directory:
PEER_IP=192.0.2.10             # Replace with the same actual peer address.
python3 vmperf.py run --vm linux-vm --phase openshift \
  --scratch /mnt/benchmark/vmperf --peer "$PEER_IP" --out results/openshift

# Workstation, from its own clone:
scp -r vm-user@openshift-guest:openshift_vm_perf/results/openshift results/
python3 vmperf.py report --baseline results/vmware --candidate results/openshift --verbose
```

The boxed terminal report shows medians, individual runs, and `(candidate / baseline) - 1` for comparisons. Use `report --no-verbose` to hide individual runs. Higher throughput and IOPS are better; lower latency is better. Latency is the median of per-run fio completion-latency percentiles. Incomplete runs or mismatched settings cause a nonzero exit; no performance thresholds are assumed.

## Benchmark profiles

### Storage: fio

Block size is the amount of data requested by one fio operation. I/O depth is the maximum number of outstanding operations for the single fio job; it is not a thread count or a guarantee that the queue stays full.

| Profile | fio settings | What it measures |
| --- | --- | --- |
| Sequential read (`seq-read`) | `--rw=read --bs=1m --iodepth=8` | Reads consecutive **1 MiB** blocks with up to eight reads in flight. Reports bulk read throughput in **MiB/s**. |
| Sequential write (`seq-write`) | `--rw=write --bs=1m --iodepth=8` | Overwrites consecutive **1 MiB** blocks with up to eight writes in flight. Reports bulk write throughput in **MiB/s**. There is no `fsync` per write, so this is not a durable-write latency test. |
| Random read (`rand-read`) | `--rw=randread --bs=4k --iodepth=1` | Reads **4 KiB** blocks at random offsets, one request at a time. Reports **IOPS** (operations per second) and **p95/p99 completion latency** in milliseconds: 95% or 99% of requests completed within the corresponding time. |

All three use one `libaio` job with direct I/O (`--direct=1`) to bypass the guest page cache; caches below the guest filesystem can still affect results. The runner first fills a temporary file using sequential 1 MiB writes at depth 8 and syncs it once at the end (`--end_fsync=1`). That preparation is not scored. The measured workloads reuse the file and run for the configured time, not just one pass over the file. The suite does not test random writes or mixed reads and writes.

### Network: iperf3

| Profile | iperf3 mode | What it measures |
| --- | --- | --- |
| TCP send (`tcp-send`) | Client on the test VM, normal direction | The **test VM sends** and the peer receives. Reports throughput observed by the peer in **Mbps**. |
| TCP receive (`tcp-receive`) | Same client and peer, reverse mode (`-R`) | The **peer sends** and the test VM receives. Reports throughput observed by the test VM in **Mbps**. |

Each direction runs separately using one TCP stream (`-P 1`). The script sets neither a TCP payload buffer length (`-l`) nor a rate limit; iperf3 uses its defaults. Unlike fio block sizes, TCP write buffers do not determine wire packet sizes. The report uses receiver throughput, not sender throughput, for both directions.

### Timing and results

| Mode | Repetitions per profile | Scratch file | fio measured / warm-up | iperf3 measured / warm-up |
| --- | ---: | ---: | --- | --- |
| Default | 3 | 4 GiB | 60 s / 15 s | 30 s / 5 s |
| Short smoke test | 1 | 64 MiB | 2 s / none | 2 s / none |

The report shows each repetition and its median across repetitions. For p95 and p99, it takes the median of the per-run percentiles; it does not pool individual I/O latencies. For exact commands and raw tool output, see `run.json` and the per-profile `.json` files (`raw/` in SSH runs). The [VMware pilot](docs/vmware-pilot.md) used these same workloads with shorter durations and a 1 GiB file.

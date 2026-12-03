# Rocky Linux 10.2 two-VM smoke test

**Result:** Initial setup and repeat run both passed on 2026-12-03.

| Run | Run ID |
| --- | --- |
| Initial setup and benchmark | `vmware-20261203T185051Z-a6a0a1f16cf6` |
| Repeat with packages already installed | `vmware-20261203T185934Z-04d195566fa8` |

| Role | VM | Workload |
| --- | --- | --- |
| Test guest | `test-vm2.syangsao.net` | fio 3.36 (`libaio`) and iperf3 3.21 client |
| External peer | `test-vm1.syangsao.net` | iperf3 3.21 server on TCP 5201 |

Both VMs were Rocky Linux 10.2 minimal installations on VMware. The peer was outside the OpenShift cluster. This checks setup and execution; the virtual peer, root-volume scratch, and short single repetition do not establish a migration baseline.

## Reproduce

From a workstation with SSH access to both VMs, open a terminal in your clone:

```bash
git pull
python3 vmperf_rhel.py
```

Use these answers for the lab. For a different lab, substitute your own hosts, SSH users, and peer IPv4.

| Prompt | Answer |
| --- | --- |
| Test VM SSH hostname | `test-vm2.syangsao.net` |
| External iperf target SSH hostname | `test-vm1.syangsao.net` |
| SSH user for each host | Your VM account, or Enter to use your SSH configuration. `user@host` skips the separate user prompt. |
| VM name for results | Enter (`test-vm2.syangsao.net`) |
| Phase | Enter (`vmware`) |
| iperf TCP port | Enter (`5201`) |
| Use short smoke-test profiles? | `y` (64 MiB, one repetition, two seconds per profile, no warm-up) |
| Peer bind IPv4 | Enter if the detected address is reachable from the guest; the lab used `192.168.40.170`. |
| Existing writable guest scratch directory | Enter for the guest home directory, or specify an existing writable directory on a scratch disk. |
| Allow testing the guest root filesystem? | `y` for this lab's home-directory smoke test on XFS; leave it off when using a dedicated scratch volume. |

Verify any unknown SSH host key against the VM console before accepting it. Enter passwords only at the OpenSSH or sudo prompts and review DNF transactions before approving them. If the packages are already installed, the script skips DNF.

After exit, open `results/<run-id>/report.txt`. Expect `Measured` on every row. Keep `raw/`, `preflight.txt`, and `peer.log` with the report if investigating a failure.

## Observed checks

| Check | Result |
| --- | --- |
| SSH password authentication | Succeeded on both hosts after host-key verification. |
| Missing packages | Initial run installed `fio`, `fio-engine-libaio`, and `iperf3` on the guest and `iperf3` on the peer. The repeat run skipped DNF on both hosts. |
| Peer startup and cleanup | Both runs added the runtime firewalld rule, waited for the listener, and passed the three-second TCP checks in both directions. The listener exited and firewalld reported successful rule removal. |
| Benchmarks and artifacts | All five profiles completed in both runs; raw artifacts copied back and both reports rendered with exit status 0. |
| Same-host guard | Naming the guest as its own peer exited 2. Distinct running VMs were accepted even though their machine IDs matched. |
| Scratch guard | Declining root-volume use with the guest home directory selected exited 2 before benchmarking. |

## Recorded measurements

| Profile | Metric | Initial run | Repeat run |
| --- | --- | ---: | ---: |
| Sequential read | MiB/s | 932.30 | 979.58 |
| Sequential write | MiB/s | 1,027.93 | 990.53 |
| Random read | IOPS | 4,413.29 | 4,664.34 |
| Random read | p95 completion latency (ms) | 0.32 | 0.31 |
| Random read | p99 completion latency (ms) | 0.54 | 0.45 |
| TCP send | Mbps | 1,374.22 | 1,354.06 |
| TCP receive | Mbps | 1,392.29 | 1,338.85 |

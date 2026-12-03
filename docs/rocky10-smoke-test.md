# Rocky Linux 10.2 two-VM smoke test

**Result:** Passed on 2026-12-03. Run ID: `vmware-20261203T185051Z-a6a0a1f16cf6`.

| Role | VM | Workload |
| --- | --- | --- |
| Test guest | `test-vm2.syangsao.net` | fio 3.36 (`libaio`) and iperf3 3.21 client |
| External peer | `test-vm1.syangsao.net` | iperf3 3.21 server on TCP 5201 |

Both VMs were Rocky Linux 10.2 minimal installations on VMware. The peer was outside the OpenShift cluster. This checks setup and execution; the virtual peer, root-volume scratch, and short single repetition do not establish a migration baseline.

## Reproduce

1. From a workstation with SSH access to both VMs, run `python3 vmperf_rhel.py` from the repository. Enter the test guest first, then the external peer; provide the appropriate SSH account for each. Verify any unknown SSH host key against the console before accepting it.
2. Accept the guest hostname as the run label and `vmware` as the phase. Choose the short smoke profile (64 MiB, one repetition, two seconds per profile, no warm-up). Accept TCP 5201 and the peer IPv4 detected from SSH if that address is also reachable from the guest.
3. For this lab, accept the guest home directory and explicitly allow its XFS root volume. Otherwise use existing writable disk-backed scratch. Approve required DNF transactions and enter sudo credentials only at the terminal prompts.
4. Open `results/<run-id>/report.txt`. Expect `Measured` on every row. Keep `raw/`, `preflight.txt`, and `peer.log` with the report if investigating a failure.

## Observed checks

| Check | Result |
| --- | --- |
| SSH password authentication | Succeeded on both hosts after host-key verification. |
| Missing packages | Installed `fio`, `fio-engine-libaio`, and `iperf3` on the guest; installed `iperf3` on the peer. A subsequent attempt skipped DNF on both. |
| Peer startup and cleanup | The runtime firewalld rule was added, the listener became ready, and the three-second TCP checks passed in both directions. The listener exited and firewalld reported successful rule removal. |
| Benchmarks and artifacts | All five profiles completed; raw artifacts copied back and the report rendered with exit status 0. |
| Same-host guard | Naming the guest as its own peer exited 2. Distinct running VMs were accepted even though their machine IDs matched. |
| Scratch guard | Declining root-volume use with the guest home directory selected exited 2 before benchmarking. |

## Recorded measurements

| Profile | Metric | Single run |
| --- | --- | ---: |
| Sequential read | MiB/s | 932.30 |
| Sequential write | MiB/s | 1,027.93 |
| Random read | IOPS | 4,413.29 |
| Random read | p95 completion latency (ms) | 0.32 |
| Random read | p99 completion latency (ms) | 0.54 |
| TCP send | Mbps | 1,374.22 |
| TCP receive | Mbps | 1,392.29 |

# Automate a benchmark between two RHEL 9 hosts

[`vmperf_rhel.py`](../vmperf_rhel.py) runs from a Linux workstation with Python 3.9+, OpenSSH (`ssh`, `scp`), and a checkout of this repository. It checks both hosts, runs the existing `vmperf.py` over SSH, stops the peer listener, and copies the complete results back. It does not migrate a VM or modify firewall rules.

## 1. Prepare the hosts

- **Guest:** RHEL 9 and a writable disk-backed scratch directory. The default 4 GiB test needs at least 5 GiB free. Run in a quiet window; tests are uncapped. A root-volume run requires explicit `--allow-root-volume` and is not representative of dedicated VM storage.
- **Peer:** A separate RHEL 9 host with a private IPv4 address reachable from the guest. For a migration comparison, confirm the peer is outside both platforms in inventory. The wrapper rejects a virtualized peer unless you pass `--allow-virtual-peer` for a smoke test.
- **Access:** Configure SSH keys and verify host keys for both targets. Permit inbound TCP on the benchmark port only from the approved guest IP. Do not expose the listener publicly. The workstation must be able to open SSH sessions to both hosts.

If needed, add `--install` to the command below. This opens two interactive SSH sessions and runs these commands, prompting for sudo credentials as needed. Use approved RHEL repositories. Skip the flag if packages are already present.

```bash
# Guest
sudo dnf install python3 fio fio-engine-libaio iperf3 util-linux iproute

# Peer
sudo dnf install iperf3 lksctp-tools iproute
```

## 2. Run from the workstation

Replace the SSH targets, peer IP, VM label, and scratch path. The default TCP port is 5201; pass `--port` to change it on both ends.

```bash
python3 vmperf_rhel.py \
  --guest bench@guest.example.net --peer bench@peer.example.net \
  --peer-ip 192.168.40.30 --vm linux-vm --phase vmware \
  --scratch /mnt/benchmark/vmperf
```

The wrapper checks access, packages, the fio engine, scratch space, and the guest route. It starts `iperf3` bound only to the requested peer address, confirms that its own process owns the listener, and runs forward and reverse probes (three seconds each) before the benchmark. The listener is tied to the SSH control session and is stopped on normal exit, probe or benchmark failure, or Ctrl+C. If SSH cleanup reports an error, verify the port on the peer with `ss -H -ltn 'sport = :5201'` (substitute the selected port).

To run a minimal smoke test rather than the default benchmark, add:

```text
--size-mib 64 --reps 1 --storage-seconds 1 --storage-warmup 0 --network-seconds 1 --network-warmup 0
```

For an existing no-sudo setup, `--guest-tools /absolute/path` selects the extracted guest tool tree described in the [setup runbook](setup-runbook.md#el9-without-sudo-the-pilot-workaround). `--peer-tools /absolute/path` selects a directory containing the peer's `iperf3` executable and its user-local shared libraries. Use only trusted builds; neither option installs packages. These options cannot be combined with `--install`.

## 3. Read the local artifacts

The wrapper prints the new `results/<phase>-<UTC timestamp>-<id>/` path relative to the workstation's current directory. It contains `preflight.txt`, `peer.log`, `raw/` (including `run.json` and per-run JSON and stderr files), and `report.txt` (boxed repetitions and medians). If the run fails before `run.json` exists, inspect the terminal and `peer.log`; if it produces partial measurements, the wrapper copies them and exits nonzero. The guest's private `~/vmperf-<run-id>/` directory is retained for recovery. Raw results are not committed to GitHub.

To compare a real pre-migration baseline with a post-migration run, rerun the wrapper with `--phase openshift` and the migrated guest's SSH target, keeping the VM label, workload, peer address/port, and tool versions unchanged. Use the two `raw/` directories:

```bash
python3 vmperf.py report --baseline results/BASELINE_ID/raw --candidate results/CANDIDATE_ID/raw
```

See the [Grogu → MinIO walkthrough](grogu-minio-runbook.md) for the manual procedure. Both lab endpoints are VMware guests, so those smoke results are not a migration baseline.

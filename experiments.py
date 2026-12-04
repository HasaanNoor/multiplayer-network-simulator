"""Run repeatable localhost UDP experiments without opening game windows."""
import argparse
import csv
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import select
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import time

from network_impairment import OutgoingPackets, nonnegative_number
from server import HOST

SCENARIOS = {
    "Baseline": (0, 0, 0),
    "Low latency": (50, 0, 0),
    "Medium latency": (100, 0, 0),
    "High latency": (200, 0, 0),
    "Low jitter": (100, 20, 0),
    "High jitter": (100, 50, 0),
    "Low packet loss": (0, 0, 5),
    "High packet loss": (0, 0, 10),
    "Combined": (100, 30, 5),
}
MOVE_INTERVAL = 0.1
PROBE_INTERVAL = 0.2
SAMPLE_INTERVAL = 0.05
RESPONSE_TIMEOUT = 1.0
RAW_FIELDS = (
    "scenario", "trial", "client_id", "measurement_type", "sequence",
    "timestamp_s", "submitted_s", "value", "unit", "status", "subject_player_id",
    "server_x", "server_y", "client_x", "client_y",
)
SUMMARY_FIELDS = (
    "scenario", "trial", "latency_ms", "jitter_ms", "loss_percent",
    "server_seed", "client_1_seed", "client_2_seed", "mean_rtt_ms",
    "median_rtt_ms", "p95_rtt_ms", "mean_rtt_variation_ms", "probe_failure_percent",
    "mean_movement_response_ms", "movement_confirmation_percent",
    "mean_sync_error_px", "max_sync_error_px", "probes_submitted", "rtt_samples",
    "probe_timeouts", "rtt_variation_samples", "moves_submitted", "movement_samples",
    "movement_timeouts", "sync_samples", "server_dropped", "client_1_dropped",
    "client_2_dropped",
)
# A separate process runs the normal server loop. Its local log is only used
# for readiness and instrumentation, never as input to a headless client.
SERVER_PROGRAM = """
import json
import sys
from server import run_server

def observe(event, **data):
    print('@' + json.dumps(dict(event=event, **data)), flush=True)

run_server(port=0, observe=observe, **json.loads(sys.argv[1]))
"""


class HeadlessClient:
    def __init__(self, udp_socket, address, impairments):
        self.socket = udp_socket
        self.socket.setblocking(False)
        self.address = address
        self.outgoing = OutgoingPackets(udp_socket, **impairments)
        self.player_id = None
        self.tick = -1
        self.players = {}
        self.measurements = {"rtt": {}, "movement_response": {}}

    def send(self, message):
        self.outgoing.send_json(self.address, message)

    def submit(self, kind, sequence, message):
        self.measurements[kind][sequence] = [time.monotonic(), None]
        self.send(message)

    def confirm(self, kind, sequence, received):
        measurement = self.measurements[kind].get(sequence)
        if measurement is not None:
            submitted, previous = measurement
            if previous is None and received < submitted + RESPONSE_TIMEOUT:
                measurement[1] = received

    def receive(self):
        while True:
            try:
                data, address = self.socket.recvfrom(4096)
            except BlockingIOError:
                return
            received = time.monotonic()
            if address != self.address:
                continue
            message = json.loads(data)
            kind = message["type"]
            if kind == "registered":
                self.player_id = message["player_id"]
            if kind == "pong":
                self.confirm("rtt", message["probe"], received)
            movement = message.get("movement")
            if kind == "state" and movement and movement["player_id"] == self.player_id:
                self.confirm("movement_response", movement["sequence"], received)
            if kind in {"state", "registered"} and message["tick"] >= self.tick:
                self.tick = message["tick"]
                self.players = message["players"]


def service_clients(clients, until):
    """Service UDP until the next scheduled experiment action."""
    while True:
        for client in clients:
            client.outgoing.send_due()
        remaining = until - time.monotonic()
        if remaining <= 0:
            return
        for client in clients:
            timeout = client.outgoing.next_timeout()
            if timeout is not None:
                remaining = min(remaining, timeout)
        readable, _, _ = select.select([client.socket for client in clients], [], [], remaining)
        for client in clients:
            if client.socket in readable:
                client.receive()


def register(clients, process):
    for client in clients:
        deadline = time.monotonic() + 5
        while client.player_id is None:
            if process.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError("UDP registration failed within five seconds")
            client.send({"type": "register"})
            service_clients(clients, min(deadline, time.monotonic() + 0.65))
    if [client.player_id for client in clients] != [1, 2]:
        raise RuntimeError("Unexpected player IDs during registration")


def measure(clients, duration):
    observations = []
    start = time.monotonic()
    # Build a fixed schedule relative to the trial start, avoiding accumulated drift.
    actions = []
    for kind, interval, offset in (
        ("move", MOVE_INTERVAL, 0), ("ping", PROBE_INTERVAL, 0),
        ("sample", SAMPLE_INTERVAL, SAMPLE_INTERVAL / 2),
    ):
        for sequence in range(math.ceil(duration / interval)):
            elapsed = sequence * interval + offset
            if elapsed < duration:
                actions.append((elapsed, kind, sequence))

    for elapsed, kind, sequence in sorted(actions):
        service_clients(clients, start + elapsed)
        if kind == "sample":
            observed = time.monotonic()
            for client in clients:
                observations.append((observed, client.player_id, client.players))
        elif kind == "move":
            for client, directions in zip(clients, (("right", "left"), ("down", "up"))):
                client.submit("movement_response", sequence, {
                    "type": "move", "sequence": sequence, "direction": directions[sequence % 2],
                })
        else:
            for client in clients:
                client.submit("rtt", sequence, {"type": "ping", "probe": sequence})

    last_submission = max(
        submitted for client in clients for group in client.measurements.values()
        for submitted, _ in group.values()
    )
    service_clients(clients, max(start + duration, last_submission + RESPONSE_TIMEOUT))
    return start, observations


def server_records(content):
    return [json.loads(line[1:]) for line in content.splitlines()
            if line.startswith("@")]


def stop_server(process):
    if process.poll() is None:
        process.send_signal(signal.SIGINT)
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3)
        raise RuntimeError("Server shutdown exceeded three seconds")


def collect_rows(start, observations, clients, records):
    rows = []
    for client in clients:
        for kind, group in client.measurements.items():
            for sequence, (submitted, received) in group.items():
                succeeded = received is not None
                completed = received if succeeded else submitted + RESPONSE_TIMEOUT
                rows.append(dict(
                    client_id=client.player_id, measurement_type=kind, sequence=sequence,
                    timestamp_s=completed - start, submitted_s=submitted - start,
                    value=(received - submitted) * 1000 if succeeded else None,
                    unit="ms", status="success" if succeeded else "timeout",
                ))

    positions = [event for event in records if event["event"] in {"ready", "positions"}]
    index = 0
    for observed, observer, players in observations:
        while index + 1 < len(positions) and positions[index + 1]["timestamp"] <= observed:
            index += 1
        for subject, authoritative in positions[index]["players"].items():
            perceived = players.get(subject)
            rows.append(dict(
                client_id=observer, subject_player_id=subject, measurement_type="sync_error",
                timestamp_s=observed - start, unit="px",
                value=math.dist(authoritative, perceived) if perceived is not None else None,
                status="success" if perceived is not None else "missing",
                server_x=authoritative[0], server_y=authoritative[1],
                client_x=perceived[0] if perceived is not None else None,
                client_y=perceived[1] if perceived is not None else None,
            ))

    shutdown = records[-1]
    if shutdown["event"] != "shutdown":
        raise RuntimeError("Server telemetry did not include a shutdown record")
    for endpoint, dropped in [("server", shutdown["dropped"])] + [
        (client.player_id, client.outgoing.dropped) for client in clients
    ]:
        rows.append(dict(
            client_id=endpoint, measurement_type="scheduler_drops",
            timestamp_s=shutdown["timestamp"] - start, value=dropped,
            unit="packets", status="success",
        ))
    return rows


def run_trial(impairments, seeds, duration):
    with ExitStack() as stack:
        log = stack.enter_context(tempfile.TemporaryFile(mode="w+", encoding="utf-8"))
        process = subprocess.Popen(
            [sys.executable, "-u", "-c", SERVER_PROGRAM,
             json.dumps(dict(impairments, seed=seeds[0]))],
            cwd=Path(__file__).resolve().parent, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            # The child and parent share a file offset. Read readiness without
            # moving it so concurrent server writes always append.
            deadline = time.monotonic() + 5
            while True:
                content = log_snapshot(log)
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError(f"Server failed to start. Server log:\n{log_snapshot(log)}")
                ready = next((record for record in server_records(content[:content.rfind("\n") + 1])
                              if record["event"] == "ready"), None)
                if ready is not None:
                    address = (HOST, ready["port"])
                    break
                time.sleep(0.01)

            clients = [
                HeadlessClient(stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM)),
                               address, dict(impairments, seed=seed))
                for seed in seeds[1:]
            ]
            register(clients, process)
            start, observations = measure(clients, duration)
            if process.poll() is not None:
                raise RuntimeError("Server exited during measurement")
        finally:
            stop_server(process)
        if process.returncode != 0:
            raise RuntimeError(f"Server exited with code {process.returncode}")
        return collect_rows(start, observations, clients, server_records(log_snapshot(log)))


def log_snapshot(log):
    return os.pread(log.fileno(), os.fstat(log.fileno()).st_size, 0).decode("utf-8")


def summarize(rows):
    probes = [row for row in rows if row["measurement_type"] == "rtt"]
    moves = [row for row in rows if row["measurement_type"] == "movement_response"]

    def values(entries):
        return [row["value"] for row in entries if row["status"] == "success"]

    rtts = values(probes)
    movement = values(moves)
    sync = values([row for row in rows if row["measurement_type"] == "sync_error"])
    variation = []
    for client_id in (1, 2):
        ordered = values(sorted(
            (row for row in probes if row["client_id"] == client_id),
            key=lambda row: row["sequence"],
        ))
        variation.extend(abs(right - left) for left, right in zip(ordered, ordered[1:]))
    drops = {row["client_id"]: row["value"] for row in rows
             if row["measurement_type"] == "scheduler_drops"}

    def mean(samples):
        return statistics.mean(samples) if samples else None

    return dict(
        mean_rtt_ms=mean(rtts), median_rtt_ms=statistics.median(rtts) if rtts else None,
        p95_rtt_ms=sorted(rtts)[math.ceil(0.95 * len(rtts)) - 1] if rtts else None,
        mean_rtt_variation_ms=mean(variation),
        probe_failure_percent=100 * (len(probes) - len(rtts)) / len(probes),
        mean_movement_response_ms=mean(movement),
        movement_confirmation_percent=100 * len(movement) / len(moves),
        mean_sync_error_px=mean(sync), max_sync_error_px=max(sync) if sync else None,
        probes_submitted=len(probes), rtt_samples=len(rtts), probe_timeouts=len(probes) - len(rtts),
        rtt_variation_samples=len(variation), moves_submitted=len(moves),
        movement_samples=len(movement), movement_timeouts=len(moves) - len(movement),
        sync_samples=len(sync), server_dropped=drops["server"],
        client_1_dropped=drops[1], client_2_dropped=drops[2],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--duration", type=nonnegative_number, default=20,
                        help="measurement seconds per trial (default: 20)")
    parser.add_argument("--results-dir", type=Path, default=Path("results"))
    args = parser.parse_args()
    if args.trials < 1 or args.duration <= 0:
        parser.error("trial count and duration must be positive")

    args.results_dir.mkdir(parents=True, exist_ok=True)
    with (
        (args.results_dir / "raw_measurements.csv").open("w", newline="", encoding="utf-8") as raw,
        (args.results_dir / "experiment_summary.csv").open("w", newline="", encoding="utf-8") as summary,
    ):
        raw_writer = csv.DictWriter(raw, RAW_FIELDS, lineterminator="\n")
        summary_writer = csv.DictWriter(summary, SUMMARY_FIELDS, lineterminator="\n")
        raw_writer.writeheader()
        summary_writer.writeheader()
        for scenario_index, (scenario, settings) in enumerate(SCENARIOS.items()):
            impairments = dict(zip(("latency_ms", "jitter_ms", "loss_percent"), settings))
            for trial in range(1, args.trials + 1):
                print(f"{scenario}, trial {trial}/{args.trials}", flush=True)
                seed_base = 6000 + 3 * (len(SCENARIOS) * (trial - 1) + scenario_index)
                seeds = (seed_base, seed_base + 1, seed_base + 2)
                try:
                    rows = run_trial(impairments, seeds, args.duration)
                except (OSError, RuntimeError, ValueError) as error:
                    parser.exit(1, f"{scenario}, trial {trial} failed: {error}\n")
                identity = dict(scenario=scenario, trial=trial)
                raw_writer.writerows(dict(identity, **row) for row in rows)
                summary_writer.writerow(dict(
                    identity, **impairments, server_seed=seeds[0], client_1_seed=seeds[1],
                    client_2_seed=seeds[2], **summarize(rows),
                ))
                raw.flush()
                summary.flush()


if __name__ == "__main__":
    main()

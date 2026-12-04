import argparse
import heapq
import itertools
import json
import math
import random
import time


def nonnegative_number(value):
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError("must be a finite nonnegative number")
    return number


def loss_percentage(value):
    number = nonnegative_number(value)
    if number > 100:
        raise argparse.ArgumentTypeError("must be between 0 and 100")
    return number


def parse_impairment_args():
    parser = argparse.ArgumentParser(description="UDP multiplayer simulator")
    parser.add_argument("--latency-ms", type=nonnegative_number, default=0,
                        help="fixed outgoing delay in milliseconds (default: 0)")
    parser.add_argument("--jitter-ms", type=nonnegative_number, default=0,
                        help="maximum outgoing delay variation in milliseconds (default: 0)")
    parser.add_argument("--loss-percent", type=loss_percentage, default=0,
                        help="percentage of outgoing packets to drop (default: 0)")
    parser.add_argument("--seed", type=int, help="seed for outgoing impairment decisions")
    return parser.parse_args()


class OutgoingPackets:
    def __init__(self, udp_socket, latency_ms=0, jitter_ms=0, loss_percent=0, seed=None):
        self.socket = udp_socket
        self.latency = latency_ms / 1000
        self.jitter = jitter_ms / 1000
        self.loss_probability = loss_percent / 100
        self.random = random.Random(seed)
        self.pending = []
        self.order = itertools.count()
        self.dropped = 0

    def send_json(self, address, message):
        if self.random.random() < self.loss_probability:
            self.dropped += 1
            return

        delay = max(0, self.latency + self.random.uniform(-self.jitter, self.jitter))
        deadline = time.monotonic() + delay
        payload = json.dumps(message).encode("utf-8")
        heapq.heappush(self.pending, (deadline, next(self.order), payload, address))

    def send_due(self):
        while self.pending and self.pending[0][0] <= time.monotonic():
            _, _, payload, address = heapq.heappop(self.pending)
            self.socket.sendto(payload, address)

    def next_timeout(self):
        if self.pending:
            # Cap the select timeout so even very large delays fit the OS timer.
            return min(60, max(0, self.pending[0][0] - time.monotonic()))
        return None

    def discard_pending(self):
        self.pending.clear()

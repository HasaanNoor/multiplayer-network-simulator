# UDP Multiplayer Simulator

Install Pygame with `python -m pip install 'pygame>=2.5,<3'`. Start the
server, then start up to two clients in separate terminals. Use W, A, S, and D
to move and Escape or the window close button to exit.

| Scenario | Server command | Client command |
| --- | --- | --- |
| Baseline | `python server.py` | `python client.py` |
| 100 ms on server replies only | `python server.py --latency-ms 100` | `python client.py` |
| Latency, jitter, and loss in both directions | `python server.py --latency-ms 100 --jitter-ms 20 --loss-percent 5 --seed 42` | `python client.py --latency-ms 100 --jitter-ms 20 --loss-percent 5 --seed 43` |
| Drop every client datagram | `python server.py` | `python client.py --loss-percent 100` |

Each endpoint applies its settings to outgoing UDP datagrams. Configuring both
endpoints impairs both communication directions. Latency and jitter are
nonnegative milliseconds, and loss is a percentage from 0 through 100. All
three default to zero. For each datagram that survives loss, the simulator adds
uniform jitter between the negative and positive bounds to the fixed latency
and clamps the resulting delay to zero. Jitter can reorder packets. A seed
repeats the random decisions for an identical sequence of outgoing datagrams.
Live traffic and registration retries can change that sequence.

The server waits for incoming packets or the next outgoing deadline. The
client sends due packets during its 60 FPS loop, so client send times are
quantized by frame timing. The server ignores stale movement sequences, and
the client ignores state snapshots older than its current server tick.

On graceful exit, the client closes the window, discards unsent game messages,
and attempts to send one disconnect with the configured delay and loss. Large
delays can keep the process alive after the window closes. When the server
receives the disconnect, it frees the slot and resets the player's position.
UDP disconnect messages can be lost, and an abrupt exit can leave a slot
occupied. Restarting the server reliably resets an experiment.

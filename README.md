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

## Phase 6 experiments

Run the headless suite on macOS or Linux with Python 3.10 or later. It uses the
standard library and localhost UDP sockets. Each trial starts a fresh server
on an OS-assigned port and registers two clients before collecting measurements.

```sh
python3 experiments.py --trials 1 --duration 1.5 --results-dir /tmp/multiplayer-smoke
python3 experiments.py --trials 3 --duration 20 --results-dir results
```

The second command is equivalent to running without arguments. It takes about
ten minutes. Every run replaces the two CSVs in its output directory. Completed
trials are flushed to disk as the run progresses.

| Scenario | One-way latency (ms) | One-way jitter bound (ms) | One-way loss (%) |
| --- | ---: | ---: | ---: |
| Baseline | 0 | 0 | 0 |
| Low latency | 50 | 0 | 0 |
| Medium latency | 100 | 0 | 0 |
| High latency | 200 | 0 | 0 |
| Low jitter | 100 | 20 | 0 |
| High jitter | 100 | 50 | 0 |
| Low packet loss | 0 | 0 | 5 |
| High packet loss | 0 | 0 | 10 |
| Combined | 100 | 30 | 5 |

The server and both clients use the same impairment settings with distinct,
deterministic seeds recorded in the summary. Each player alternates directions
every 100 ms, with one moving horizontally and the other vertically. Each
client submits a probe every 200 ms. The runner continues servicing UDP
through the last response deadline. Seeds reproduce random streams. OS timing
and packet arrival order can change which datagram gets each random draw.

### Measurement definitions

- **RTT (ms)** measures elapsed monotonic time from ping scheduler submission
  to the first corresponding pong received before the one-second deadline.
  Both legs use the outgoing impairment scheduler. The trial reports mean,
  median, and nearest-rank p95 across both clients.
- **Observed RTT variation (ms)** is the mean absolute difference between
  consecutive successful RTTs in probe sequence order, computed within each
  client and pooled across clients. The configured jitter column is the
  one-way scheduler's uniform jitter bound in milliseconds.
- **Round-trip probe failure (%)** is 100 times unanswered probes divided by
  submitted probes. Scheduler drop counts cover deliberate outgoing datagram
  drops at each endpoint over the whole trial, including registration traffic.
- **Movement response (ms)** is the elapsed time from submitting a command to
  receiving the state broadcast tagged with its player ID and movement sequence,
  within one second. A matching broadcast counts even if its tick is already
  older than the client's displayed state. Confirmation rate is the percentage
  of submitted moves observed this way. Loss, reordering, and stale-command
  rejection can all affect confirmation.
- **Synchronization error (px)** is the Euclidean distance between the server
  position and the client-visible position at a common observation time.
  Every 50 ms, starting 25 ms into the trial, each client contributes a sample
  for each player. Clients keep only the newest state tick. A local telemetry
  log records the initial server positions and each authoritative position
  change on the same host's monotonic clock. The runner looks up the latest
  server position as of each observation time. The trial mean and maximum pool
  both observers and both subjects.

`raw_measurements.csv` has a row per probe, movement command, synchronization
observation, and endpoint drop total. Client IDs identify the observer and
subject IDs identify the player whose position is compared. Timestamps are
seconds relative to the measurement start. Probe and movement timestamps mark
receipt or deadline, with a separate submission timestamp. Synchronization rows
include both sets of coordinates. Timeout and missing values are blank.

`experiment_summary.csv` has one row per trial with the settings, seeds,
metrics, and sample counts. Statistics with no samples are blank. Results
reflect the localhost headless client, including UDP and process scheduling
overhead. Pygame frame timing is outside the measured path.
The movement pattern revisits positions every 200 ms, so delayed snapshots
can show the same coordinates as the server. Read position error alongside
movement response time when interpreting these trials.

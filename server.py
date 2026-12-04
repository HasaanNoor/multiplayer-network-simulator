import json
import select
import socket
import time

from network_impairment import OutgoingPackets, parse_impairment_args

HOST = "127.0.0.1"
PORT = 5000
MAX_CLIENTS = 2
GAME_WIDTH = 640
GAME_HEIGHT = 480
MOVE_DISTANCE = 10
INITIAL_POSITIONS = {1: [100, 100], 2: [300, 100]}


def register_client(outgoing, address, clients, positions, tick):
    if address in clients:
        player_id = clients[address]
    elif len(clients) < MAX_CLIENTS:
        player_id = next(number for number in INITIAL_POSITIONS if number not in clients.values())
        clients[address] = player_id
        print(f"Registered {address} as Player {player_id}")
    else:
        outgoing.send_json(address, {"type": "server_full", "message": "Server is full."})
        print(f"Rejected {address}: server full")
        return

    outgoing.send_json(address, {
        "type": "registered",
        "player_id": player_id,
        "tick": tick,
        "players": positions,
    })


def move_player(player_id, direction, positions):
    x, y = positions[player_id]
    if direction == "up":
        y -= MOVE_DISTANCE
    elif direction == "down":
        y += MOVE_DISTANCE
    elif direction == "left":
        x -= MOVE_DISTANCE
    else:
        x += MOVE_DISTANCE

    positions[player_id] = [
        min(max(x, 0), GAME_WIDTH - 1),
        min(max(y, 0), GAME_HEIGHT - 1),
    ]


def broadcast_state(outgoing, clients, positions, tick, movement=None):
    message = {"type": "state", "tick": tick, "players": positions}
    if movement is not None:
        message["movement"] = movement
    for address in clients:
        outgoing.send_json(address, message)


def send_error(outgoing, address, message):
    outgoing.send_json(address, {"type": "error", "message": message})


def run_server(port=PORT, observe=None, **impairments):
    clients = {}
    positions = {player_id: position.copy() for player_id, position in INITIAL_POSITIONS.items()}
    last_sequences = {}
    tick = 0
    server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    outgoing = OutgoingPackets(server, **impairments)

    try:
        server.bind((HOST, port))
        bound_port = server.getsockname()[1]
        print(f"Server listening on {HOST}:{bound_port}")
        if observe is not None:
            observe("ready", port=bound_port, timestamp=time.monotonic(), players=positions)

        while True:
            outgoing.send_due()
            readable, _, _ = select.select([server], [], [], outgoing.next_timeout())
            if not readable:
                continue

            data, address = server.recvfrom(4096)
            try:
                message = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                send_error(outgoing, address, "Malformed JSON.")
                continue

            if not isinstance(message, dict) or not isinstance(message.get("type"), str):
                send_error(outgoing, address, "Message must be a JSON object with a type.")
                continue

            if message["type"] == "register":
                register_client(outgoing, address, clients, positions, tick)
                continue

            if address not in clients:
                send_error(outgoing, address, "Register before sending commands.")
                continue

            if message["type"] == "disconnect":
                player_id = clients.pop(address)
                last_sequences.pop(player_id, None)
                positions[player_id] = INITIAL_POSITIONS[player_id].copy()
                tick += 1
                if observe is not None:
                    observe("positions", timestamp=time.monotonic(), players=positions)
                print(f"Player {player_id} disconnected; tick {tick}")
                broadcast_state(outgoing, clients, positions, tick)
                continue

            if message["type"] == "ping":
                probe = message.get("probe")
                if type(probe) is int and probe >= 0:
                    outgoing.send_json(address, {"type": "pong", "probe": probe})
                else:
                    send_error(outgoing, address, "Probe must be a nonnegative integer.")
                continue

            if message["type"] != "move":
                send_error(outgoing, address, "Unsupported message type.")
                continue

            direction = message.get("direction")
            sequence = message.get("sequence")
            if direction not in {"up", "down", "left", "right"}:
                send_error(outgoing, address, "Invalid movement direction.")
                continue
            if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 0:
                send_error(outgoing, address, "Sequence must be a nonnegative integer.")
                continue

            player_id = clients[address]
            if sequence <= last_sequences.get(player_id, -1):
                outgoing.send_json(address, {
                    "type": "ignored",
                    "message": "Stale or duplicate sequence.",
                    "tick": tick,
                })
                continue

            last_sequences[player_id] = sequence
            move_player(player_id, direction, positions)
            if observe is not None:
                observe("positions", timestamp=time.monotonic(), players=positions)
            tick += 1
            print(f"Player {player_id} moved {direction}; tick {tick}")
            broadcast_state(outgoing, clients, positions, tick,
                            {"player_id": player_id, "sequence": sequence})
    except KeyboardInterrupt:
        print("\nServer shutting down.")
    finally:
        server.close()
        if observe is not None:
            observe("shutdown", timestamp=time.monotonic(), dropped=outgoing.dropped)


if __name__ == "__main__":
    run_server(**vars(parse_impairment_args()))

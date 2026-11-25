import json
import socket
import time

import pygame

SERVER_ADDRESS = ("127.0.0.1", 5000)
WINDOW_SIZE = (640, 480)
FPS = 60
PLAYER_SIZE = 20
REGISTRATION_TIMEOUT = 5
DIRECTIONS = {
    pygame.K_w: "up",
    pygame.K_a: "left",
    pygame.K_s: "down",
    pygame.K_d: "right",
}
PLAYER_COLORS = {1: (50, 120, 255), 2: (230, 60, 60)}


def send_json(client, message):
    client.sendto(json.dumps(message).encode("utf-8"), SERVER_ADDRESS)


def receive_json(client):
    data, _ = client.recvfrom(4096)
    return json.loads(data.decode("utf-8"))


def receive_messages(client, player_id, players, tick):
    status = None

    while True:
        try:
            message = receive_json(client)
        except BlockingIOError:
            break
        except (UnicodeDecodeError, json.JSONDecodeError):
            status = "Received an invalid server response."
            continue

        message_type = message.get("type")
        message_tick = message.get("tick")
        if message_type in {"registered", "state"}:
            if message_type == "registered":
                received_player_id = message.get("player_id")
                if received_player_id in PLAYER_COLORS:
                    player_id = received_player_id
                    status = f"Connected as Player {player_id}"
            if not isinstance(message_tick, int) or message_tick < tick:
                continue
            message_players = message.get("players")
            if not isinstance(message_players, dict):
                continue
            tick = message_tick
            players = message_players
        elif message_type in {"error", "ignored", "server_full"}:
            status = message.get("message", message_type)
            if message_type == "server_full":
                return player_id, players, tick, status, True

    return player_id, players, tick, status, False


def handle_events(client, player_id, sequence):
    running = True

    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            running = False
        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                running = False
            elif player_id is not None and event.key in DIRECTIONS:
                send_json(client, {
                    "type": "move",
                    "direction": DIRECTIONS[event.key],
                    "sequence": sequence,
                })
                sequence += 1

    return running, sequence


def draw_player(screen, font, player_number, position, controlled):
    try:
        x, y = position
    except (TypeError, ValueError):
        return

    color = PLAYER_COLORS.get(player_number, (180, 180, 180))
    rect = pygame.Rect(x, y, PLAYER_SIZE, PLAYER_SIZE)
    pygame.draw.rect(screen, color, rect)
    if controlled:
        pygame.draw.rect(screen, (255, 255, 255), rect.inflate(6, 6), 2)
    label = font.render(f"P{player_number}", True, (240, 240, 240))
    screen.blit(label, (x, y - 20))


def render(screen, font, player_id, players, tick, status):
    screen.fill((25, 25, 30))
    for player_number in (1, 2):
        position = players.get(str(player_number), players.get(player_number))
        if position is not None:
            draw_player(screen, font, player_number, position, player_id == player_number)

    player_text = f"Player: {player_id if player_id is not None else '--'}"
    heading = font.render(f"{player_text}    Server tick: {tick}", True, (235, 235, 235))
    screen.blit(heading, (10, 10))
    status_text = font.render(status, True, (210, 210, 210))
    screen.blit(status_text, (10, WINDOW_SIZE[1] - 28))
    pygame.display.flip()


def run_client():
    pygame.init()
    screen = pygame.display.set_mode(WINDOW_SIZE)
    pygame.display.set_caption("UDP Multiplayer Simulator")
    font = pygame.font.Font(None, 24)
    clock = pygame.time.Clock()
    client = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    client.setblocking(False)

    player_id = None
    players = {}
    tick = -1
    sequence = 0
    running = True
    registration_started = time.monotonic()
    last_registration_send = 0.0
    registration_allowed = True
    status = "Connecting to server..."

    try:
        while running:
            now = time.monotonic()
            if (
                player_id is None
                and registration_allowed
                and now - last_registration_send >= 1
            ):
                send_json(client, {"type": "register"})
                last_registration_send = now
            if (
                player_id is None
                and registration_allowed
                and now - registration_started >= REGISTRATION_TIMEOUT
            ):
                status = "Server unavailable. Press Escape to exit."

            running, sequence = handle_events(client, player_id, sequence)
            player_id, players, tick, new_status, rejected = receive_messages(
                client, player_id, players, tick
            )
            if new_status:
                status = new_status
            if rejected:
                registration_allowed = False

            render(screen, font, player_id, players, tick, status)
            clock.tick(FPS)
    except KeyboardInterrupt:
        pass
    except OSError as error:
        print(f"Network error: {error}")
    finally:
        client.close()
        pygame.quit()


if __name__ == "__main__":
    run_client()

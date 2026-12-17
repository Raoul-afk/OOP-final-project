# Dungeon Escape

**Public GitHub URL:** [Insert Public GitHub URL]

## 1. Overview & Pitch

Dungeon Escape is a two-player, turn-based game played on a 12 × 12 dungeon
board. One player is the Survivor, who must collect three keys and reach the
exit; the other is the Monster, who controls the Vampire and tries to catch
the Survivor. Both players use a Tkinter desktop client, while a TCP server
authoritatively assigns roles, validates turns, updates the shared board,
relays chat, and records completed results in SQLite. The server is needed
because two clients must see the same game state and agree on whose turn it is.

The project uses Python's standard library: sockets and threads for networking,
newline-delimited JSON for messages, Tkinter for the interface, and SQLite for
the leaderboard. The GUI also needs the included PNG files in `client/assets`.
No third-party Python packages are declared or required by the source.

### Project structure

```text
client/
    gui.py                 Tkinter window, input, Canvas rendering and animation
    network.py             TCP client and receive thread
    viewmodel.py           Client state, actions, connection retry
    assets/                PNG sprites used by the GUI
server/
    server.py              Threaded TCP server and message dispatch
    board.py               Board rules, GameSession and MultiplayerMatch
    entities.py            Entity hierarchy and BFS movement helper
    database.py            DatabaseManager compatibility facade
    repository.py          MatchRepository and SQLite implementation
shared/
    protocol.py            Shared JSON-line framing and message constants
tests/
    test_game.py           Game, protocol, network, GUI and server tests
    test_multiplayer.py    Multiplayer, repository and client/server tests
game_data.db               SQLite database used by the default server
README.md                  This document
```

## 2. Specification & Design

### From specification to implementation

The implemented design turns the game requirements into five cooperating
components:

| Component | Responsibility | Main implementation |
|---|---|---|
| Server | Accept TCP clients, pair players, assign roles, validate actions, publish authoritative state, relay chat and manage disconnects | `server/server.py`: `GameServer`; `server/board.py`: `MultiplayerMatch` |
| Client | Connect, send player actions, receive server messages and request reconnects after failures | `client/network.py`: `NetworkClient`; `client/viewmodel.py`: `GameViewModel` |
| DB & DB Connectivity | Persist a result for each player and return ordered leaderboard rows | `server/repository.py`: `MatchRepository`, `SQLiteMatchRepository`; `server/database.py`: `DatabaseManager` |
| GUI | Collect connection details and input, show game state, chat and leaderboard, and render the board | `client/gui.py`: `GameGUI` |
| Testing & Documentation | Verify rules and interfaces, including stub, socket-pair and localhost TCP cases; document use and implementation | `tests/test_game.py`, `tests/test_multiplayer.py`, `README.md` |

This table describes the implemented design; it does not claim a separate
historical development sequence.

### Architecture

```mermaid
flowchart LR
    subgraph ClientA["Player 1 process"]
        GUIA["GameGUI<br/>Tkinter"]
        VMA["GameViewModel"]
        NETA["NetworkClient"]
        GUIA -->|"input / on_change updates"| VMA
        VMA -->|"connect, send, receive callbacks"| NETA
    end

    subgraph ServerProcess["Server process"]
        SERVER["GameServer<br/>client handler threads"]
        MATCH["MultiplayerMatch<br/>authoritative board and turns"]
        DBM["DatabaseManager"]
        REPO["SQLiteMatchRepository"]
        SERVER --> MATCH
        SERVER --> DBM
        DBM --> REPO
    end

    subgraph ClientB["Player 2 process"]
        GUIB["GameGUI<br/>Tkinter"]
        VMB["GameViewModel"]
        NETB["NetworkClient"]
        GUIB -->|"input / on_change updates"| VMB
        VMB -->|"connect, send, receive callbacks"| NETB
    end

    NETA <-->|"TCP: newline-delimited JSON"| SERVER
    NETB <-->|"TCP: newline-delimited JSON"| SERVER
    REPO --> SQLITE[("game_data.db<br/>SQLite")]
```

The server binds to `0.0.0.0:50505` by default, so it listens on its network
interfaces. The clients connect to a specific server address. The first two
clients to join are paired; the first is the Survivor and the second is the
Monster. Further clients wait to be paired in arrival order.

`GameServer.serve_forever` accepts clients and starts one daemon handler
thread per connection. Re-entrant locks protect the client registries, match
updates and SQLite operations. The board and turn rules live on the server,
not in the client GUI.

### Boundary 1: Client ↔ Server protocol

`shared/protocol.py` defines compact UTF-8 JSON messages, one per line. Each
message is a JSON object with a string `type` property. `send_msg` appends a
newline and rejects an encoded JSON body larger than 4096 bytes. The socket
receiver accepts bodies up to 4096 bytes; the server's file-backed receiver
also counts the line terminator in its 4096-byte check (at most 4095 body
bytes with LF, or 4094 with CRLF). The GUI's chat text is limited to 500
characters by the server, well below this bound.

The receiver accepts LF and strips an optional CR immediately before LF.
Empty lines return `None`. A peer that closes in the middle of a non-empty
message raises `ConnectionError`. Invalid UTF-8, invalid JSON, a non-object
JSON value, a missing `type`, or a non-string `type` raises `ValueError`.
Oversized lines are discarded through their newline before the size error is
reported, allowing the stream to continue at the next message.

| Direction | `type` | Relevant fields | Purpose |
|---|---|---|---|
| Client → Server | `JOIN` | `username` | Join the waiting queue or start a match |
| Client → Server | `MOVE` | `direction` | Request a move (`UP`, `DOWN`, `LEFT`, `RIGHT`, or WASD) |
| Client → Server | `USE_HOLY_WATER` | — | Use an inventory flask on the Survivor's turn |
| Client → Server | `CHAT` | `message` (or `text`) | Send chat text |
| Client → Server | `LEADERBOARD` | — | Request leaderboard entries |
| Client → Server | `RESTART` | — | Request a rematch after the match ends |
| Client → Server | `DISCONNECT` | — | End the client's connection intentionally |
| Server → Client | `STATE` | `state` | Send waiting, current, or rematch state |
| Server → Client | `GAME_OVER` | `result`, `role`, `score`, `turns` | Report a completed match |
| Server → Client | `ERROR` | `message` | Report invalid input or an action the server rejects |
| Server → Client | `LEADERBOARD` | `entries` | Return ordered match results |
| Server → Client | `CHAT_BROADCAST` | `username`, `role`, `message`, `text` | Relay chat to match participants |
| Server → Client | `OPPONENT_LEFT` | `username` | Notify a player that their opponent disconnected |

The server handles malformed protocol lines by sending `ERROR` and continuing
to read. Unknown message types and invalid actions also produce `ERROR`.
The server strips usernames, limits them to 24 characters, and uses `Player`
when the resulting name is empty.
`NetworkClient` ignores malformed lines after `recv_msg` raises `ValueError`
and continues receiving. An active `STATE` includes board dimensions, entity
positions, keys, defenses, walls, portals, exit state, current role, phase,
turn count, result, score and waiting flags; `MultiplayerMatch.to_dict`
assembles it. The initial waiting state is made from `GameSession.to_dict`
and then augmented with waiting and role fields by `GameServer`.

### Boundary 2: Server ↔ Database

`GameServer` uses `DatabaseManager`, which delegates to a repository. The
`MatchRepository` contract exposes:

| Method | Contract |
|---|---|
| `save_match(username, role, result, turns, score)` | Store one player's result for a completed match |
| `leaderboard(limit=10)` | Return match rows ordered by score descending, turns ascending, then timestamp ascending |
| `close()` | Release the persistence resource |

`SQLiteMatchRepository` opens the configured SQLite database with
`check_same_thread=False` and protects operations with a re-entrant lock.
It creates `players` and `matches` tables if absent and adds the `role` column
to an older `matches` table when needed. Saving a result inserts the username
in `players` if it is new, then inserts a row in `matches`. The `players`
table is not used as a foreign-key constraint by the current schema.

Each completed match creates one result row for each of its two players.
Results are stored as `WIN` or `LOSS`, with the player's role. A winner's
score is `max(1000 - turns * 10, 100)`; a loser's score is 0. The leaderboard
returns dictionaries containing `username`, `role`, `result`, `turns`,
`score` and `timestamp`. The default database path, `game_data.db`, is
relative to the server's working directory; run the server from the project
root to use the database file there.

`DatabaseManager.save_match(username, result, turns, score, role="Survivor")`
is a compatibility facade that forwards arguments to the repository.

### Boundary 3: Client ↔ GUI

`GameViewModel` isolates client actions and network state from Tkinter. Its
public actions are:

| Method | Effect |
|---|---|
| `connect(host, port, username)` | Start a connection attempt on a daemon thread and join with the supplied username |
| `send_move(direction)` | Request a movement |
| `use_holy_water()` | Request a Holy Water action |
| `send_chat(text)` | Send non-empty trimmed chat text |
| `request_leaderboard()` | Request leaderboard data |
| `restart()` | Request a rematch |
| `disconnect()` | Cancel retry work and close the current network client |

The ViewModel calls its `on_change(kind, payload)` callback. For `kind ==
"connection"`, the payload is `(status, message, error)`; for `kind ==
"message"`, the payload is the received protocol dictionary. `GameGUI` passes
updates to `root.after` through `_queue_update`, so network-thread callbacks
are handled by the Tkinter event loop. The GUI updates its view from `STATE`,
`CHAT_BROADCAST`, `LEADERBOARD`, `GAME_OVER`, `OPPONENT_LEFT` and `ERROR`
messages.

### Protocol and match flow

```mermaid
sequenceDiagram
    participant S1 as Survivor client
    participant SV as GameServer
    participant M as MultiplayerMatch
    participant S2 as Monster client
    participant DB as SQLite repository

    S1->>SV: JOIN(username)
    SV-->>S1: STATE(waiting=true)
    S2->>SV: JOIN(username)
    SV->>M: Create match; first join is Survivor
    SV-->>S1: STATE(role=Survivor, your_turn=true)
    SV-->>S2: STATE(role=Monster)

    loop Day: six rounds
        S1->>SV: MOVE(direction) or USE_HOLY_WATER
        SV->>M: Validate role/turn and update board
        SV-->>S1: STATE
        SV-->>S2: STATE
        S1->>SV: MOVE(direction) or USE_HOLY_WATER
        SV->>M: Validate role/turn and update board
        SV-->>S1: STATE
        SV-->>S2: STATE
        S2->>SV: MOVE(direction)
        SV->>M: Validate role/turn and update board
        SV-->>S1: STATE
        SV-->>S2: STATE
    end
    Note over M: Day changes to Night after six completed rounds; a Hellhound spawns if a free adjacent tile exists.

    loop Night: six rounds; Survivor, Monster actions per round
        S1->>SV: MOVE(direction) or USE_HOLY_WATER
        SV->>M: Validate and update; resolve keys, portals, collisions and flask effects
        SV-->>S1: STATE
        SV-->>S2: STATE
        S2->>SV: MOVE(direction)
        SV->>M: Move Vampire; Hellhound follows up to two BFS steps
        SV-->>S1: STATE
        SV-->>S2: STATE
    end
    Note over M: After six Night rounds, return to Day and clear the Hellhound.

    S1->>SV: CHAT(message)
    SV-->>S1: CHAT_BROADCAST
    SV-->>S2: CHAT_BROADCAST

    alt Survivor escapes or Monster catches Survivor
        SV->>M: Mark result and stop actions
        SV->>DB: Save WIN/LOSS row for both players
        SV-->>S1: STATE then GAME_OVER
        SV-->>S2: STATE then GAME_OVER
        S1->>SV: RESTART
        S2->>SV: RESTART
        Note over SV,M: Once both request, swap roles and reset the board.
    else A client disconnects
        S1--xSV: DISCONNECT, EOF, or socket failure
        SV-->>S2: OPPONENT_LEFT then waiting STATE
    end
```

Chat is available to joined clients and is broadcast to both players in the
match. An unpaired client can also chat with itself through the server.
`LEADERBOARD` can be requested by any connected client.

### Object model

`Survivor` is a multiplayer role string, not a Python class. Its board entity
is `Player`. The Monster role controls a `Vampire` entity. `GameSession` is a
separate single-player rules model used by tests and to produce the initial
waiting state; live multiplayer matches are handled by `MultiplayerMatch`.

```mermaid
classDiagram
    class Entity {
        +x
        +y
        +position
        +move_to(position)
        +move(dx, dy, board)
        +kind
    }
    class Player {
        +keys_collected
        +holy_water
        +alive
        +escaped
        +portal_cooldown
    }
    class Enemy {
        +decide_move(board, target_pos)
        +_bfs_move(board, target_pos)
    }
    class Vampire {
        +summon_cooldown
        +stun_turns
        +decide_move(board, target_pos)
        +can_summon()
        +summon_hound(position)
    }
    class Hellhound {
        +remaining_turns
        +decide_move(board, target_pos)
        +tick()
        +is_expired()
    }
    class GameBoard {
        +WIDTH
        +HEIGHT
        +player
        +vampire
        +hounds
        +keys
        +defenses
        +portals
        +exit_gate
        +is_walkable(position)
    }
    class GameSession {
        +move(direction)
        +restart()
        +to_dict()
        +score
    }
    class MultiplayerMatch {
        +role_for(client)
        +move(client, direction)
        +use_holy_water(client)
        +restart()
        +to_dict(client, waiting, waiting_rematch)
    }
    class GameServer {
        +serve_forever()
        +stop()
        +_handle_client(client, address)
    }
    class DatabaseManager {
        +save_match(username, result, turns, score, role)
        +leaderboard()
        +close()
    }
    class MatchRepository {
        <<abstract>>
        +save_match(username, role, result, turns, score)
        +leaderboard(limit)
        +close()
    }
    class SQLiteMatchRepository {
        +save_match(username, role, result, turns, score)
        +leaderboard(limit)
        +close()
    }
    class NetworkClient {
        +connect(host, port)
        +send(message)
        +disconnect()
        +_receive()
    }
    class GameViewModel {
        +connect(host, port, username)
        +send_move(direction)
        +use_holy_water()
        +send_chat(text)
        +request_leaderboard()
        +restart()
        +disconnect()
    }
    class GameGUI {
        +_connect()
        +_render()
        +_send_chat(event)
        +_close()
    }

    Player --|> Entity
    Enemy --|> Entity
    Vampire --|> Enemy
    Hellhound --|> Enemy
    GameBoard *-- Player
    GameBoard *-- Vampire
    GameBoard o-- Hellhound
    GameSession *-- GameBoard
    MultiplayerMatch *-- GameBoard
    GameServer --> MultiplayerMatch
    GameServer --> DatabaseManager
    DatabaseManager --> MatchRepository
    SQLiteMatchRepository ..|> MatchRepository
    GameViewModel --> NetworkClient
    GameGUI --> GameViewModel
```

The diagram omits helper functions and private fields that do not change these
main ownership and dependency relationships. `shared.protocol` supplies
functions and constants; it is not a class.

## 3. Implementation & Product Documentation

### Game mechanics

`GameBoard` defines a 12 × 12 grid, walls, a starting position for each
entity, three keys, one Holy Water pickup, two portals and an exit gate.
Movement is orthogonal. `GameBoard.is_walkable` checks bounds and walls;
`Entity.move` uses that check before changing position. The server's
`MultiplayerMatch` is authoritative and also validates whose turn it is.

The Survivor starts at `(1, 1)`, and the Vampire starts at `(10, 10)`. The
keys are at `(5, 1)`, `(9, 4)` and `(5, 10)`. Holy Water starts at `(2, 1)`;
the portals are `(1, 10)` and `(10, 1)`; the exit is `(11, 11)`. The exit
opens after all three keys are collected. Entering a portal moves the
Survivor to its pair and sets a two-turn cooldown.

**Turn and phase schedule**

- In Day, each of six rounds has two Survivor actions followed by one Monster
  action.
- In Night, each of six rounds has one Survivor action followed by one Monster
  action.
- After six rounds, Day changes to Night and Night changes back to Day. A
  Night Hellhound is cleared at the return to Day.
- Invalid-turn requests are rejected by the server with an `ERROR` message.
- A wall or boundary blocks movement. The turn action still advances through
  the turn scheduler because the requested action itself was valid.
- The Survivor wins by reaching the exit with all keys. The Monster wins when
  the Vampire or Hellhound occupies the Survivor's tile.

The implemented turn scheduler is equivalent to:

```text
validate match is active
validate the acting client's role is current_role
validate direction
apply Survivor or Monster action
resolve pickups, portals, enemy movement and collisions
if match ended: stop
advance action index in the current Day/Night schedule
after six phase rounds: change phase and spawn/clear Hellhound
publish new STATE to both clients
```

**Hellhound pathfinding**

`MultiplayerMatch._bfs_step` performs breadth-first search over walkable
orthogonal tiles and returns the first step of a shortest route. During Night,
the Hellhound makes up to two such steps toward the Survivor after each
Monster action. The Vampire tile is treated as blocked by the Hellhound
search. At the Day-to-Night transition, `_spawn_hound` chooses the first
available walkable, unoccupied tile adjacent to the Vampire (checking up,
right, down, left). The spawned Hellhound has six turns of life, matching the
six Night rounds. If no adjacent tile is available, no Hellhound spawns.

`server/entities.py` also defines a separate `Enemy._bfs_move` helper. The
single-player `GameSession` uses it for its automated enemies; the live
multiplayer Vampire is controlled by the Monster player.

**Holy Water**

The Survivor collects Holy Water by moving onto its pickup tile; collection
does not automatically use it. A flask can be used only by the Survivor on
their turn and is consumed on use, even when no enemy is in range. If the
Vampire is within Manhattan distance 3, the server searches walkable tiles
up to two steps from its current position and, when possible, moves it to a
candidate farther from the Survivor. The Vampire is stunned for two turns.
An active Hellhound within Manhattan distance 3 is removed. If used to remove
the Hellhound at Night, the server suppresses another spawn until Day begins.
The Survivor can activate the action with Space or the HUD button. Using Holy
Water does not increment the turn counter or advance the turn schedule; it is
resolved during the Survivor's current turn.

**Chat and persistence**

The server trims chat text, limits it to 500 characters, rejects non-string
or empty messages, and broadcasts accepted text to both match clients. The
GUI keeps the input text when a send fails; after a successful send it clears
the text when it receives its own broadcast.

At game over, the server saves one result for each role through
`DatabaseManager`. The leaderboard query sorts by score descending, then
turns ascending, then timestamp ascending, and returns at most ten entries
by default. The `players` table enforces unique usernames; match history is
stored as separate rows.

**Tkinter rendering and animation**

`GameGUI` renders the board with a Tkinter `Canvas` using 48-pixel tiles,
sprite images from `client/assets`, a Night overlay, a phase/turn HUD, chat
and a leaderboard. It interpolates entity movement over eight scheduled
steps at 15 ms intervals, and cycles four-frame sprites every 180 ms. These
are configured timings, not measured frame-rate results. Canvas updates and
network callbacks are routed through Tkinter's event loop.

### Fault handling and disconnects

**Server unavailable or connection lost**

- `NetworkClient.connect` uses a 5-second connection timeout. Its socket
  timeout is 5 seconds; the server sets a 120-second timeout on each client
  socket.
- `GameViewModel` retries failed connections after 1, 2 and 4 seconds. Each
  reconnect opens a new connection and sends `JOIN` again. After the initial
  attempt and three retries fail, the GUI shows `Unavailable` and a clear
  server-unreachable message.
- When the client is not connected, the GUI does not accept movement actions
  as the player's turn and disables the chat-send button. The chat entry text
  is retained; a failed send also leaves it in the entry.
- `NetworkClient` closes its socket after send/receive failures and notifies
  the ViewModel. The ViewModel clears its local game state while retrying.
- An `ERROR` response clears the pending-action indicator and shows the
  server's message in the GUI.

**Client exits or loses its socket**

- Closing the GUI calls `GameViewModel.disconnect`; `NetworkClient.disconnect`
  attempts to send `DISCONNECT` before closing the socket.
- On the server, `_handle_client` handles EOF, disconnect messages and socket
  errors through a `finally` cleanup path. It removes the client from its
  queue or match and closes the reader and socket.
- If a paired client leaves, the remaining client receives `OPPONENT_LEFT`
  and a waiting `STATE`; the remaining connection is returned to the waiting
  queue.
- `GameServer.stop` closes the listening socket and connected client
  sockets, joins client threads for up to two seconds, and closes the
  database once.

Malformed input is not treated as a successful action: the server sends
`ERROR` for malformed protocol lines and invalid actions, then continues
reading where the stream remains usable. A client-side malformed line is
ignored by `NetworkClient` after the framing layer reports `ValueError`.

### Screenshots

Add current screenshots in place of these placeholders:

- `[Insert Screenshot: Day mode]`
- `[Insert Screenshot: Night mode / Hellhound]`
- `[Insert Screenshot: Holy Water / chat]`
- `[Insert Screenshot: Leaderboard]`
- `[Insert Screenshot: Disconnect alert]`

### User guide

1. Start the server and connect two game clients to its address and port.
2. The first client to join the pair plays the Survivor; the second plays the
   Monster. A client that joins before an opponent sees a waiting state.
3. Use **Arrow keys** or **WASD** to move one tile on your turn.
4. As Survivor, collect all three keys and reach the exit. Collect the Holy
   Water pickup and use **Space** or the **Use Holy Water** button when useful.
5. As Monster, move the Vampire to catch the Survivor. During Night, the
   Hellhound also pursues the Survivor.
6. Enter a message in **Live chat** and press Enter or **Send**. Use
   **Refresh leaderboard** to request stored results.
7. After a match, both players must select **Request rematch**. The server
   swaps their roles and resets the board after both requests arrive.

Movement and Holy Water are accepted only on the current role's turn. The
server decides the actual outcome; the GUI displays the state it receives.

### Installation and run guide

**Requirements**

- Python 3 with Tkinter available.
- The project folders and the included assets. Keep the `client`, `server`,
  and `shared` packages together.
- No `pip install` step is needed; the application imports only Python
  standard-library modules.

Run commands from the project root (the directory containing `client`,
`server`, and `shared`), not from inside one of those packages.

**Windows PowerShell**

```powershell
cd "C:\path\to\FinalProjectProgrammation"
py -m server.server
```

In another PowerShell window, from the same project root:

```powershell
py -m client.gui
```

Open a second client window with the same command. If the `py` launcher is
not available, use `python` instead.

**macOS or Linux**

```bash
cd "/path/to/FinalProjectProgrammation"
python3 -m server.server
```

In two other terminals, from the project root:

```bash
python3 -m client.gui
```

If the operating system uses `python` for Python 3, that command can be used
instead of `python3`.

**Two clients on one computer**

Run the server once, then start two clients. Both clients use server IP
`127.0.0.1`, port `50505`, and different usernames.

**Two computers on one LAN/Wi-Fi**

1. Start the server on one computer using the command above and keep its
   terminal open. It listens on port `50505` and binds to `0.0.0.0`.
2. On the server computer, find its private IPv4 address with `ipconfig`
   (Windows) or an equivalent network-configuration command.
3. Start one client on each computer. The client on the server computer may
   use `127.0.0.1`; the other computer must enter the server computer's
   private IPv4 address in **Server IP**. Keep port `50505`.
4. Ensure both computers are on the same local network and that the server
   computer's firewall allows Python on private networks.

`127.0.0.1` always means the computer where that client is running; it does
not refer to a different server computer. This setup is for a trusted local
network. Do not expose port `50505` directly to the public internet.

### Troubleshooting

| Symptom | Likely cause | What to check |
|---|---|---|
| `No module named client` or `No module named server` | Command was run outside the project root, or the shared copy is missing a package | Change directory to the folder containing `client`, `server` and `shared`; confirm each package contains its `__init__.py` |
| GUI status shows `Unavailable` | Connection failed initially and after the configured retries | Start `python -m server.server`; check Server IP and port; for two computers, use the server computer's LAN IPv4 address, not `127.0.0.1` |
| Connection refused | No server is listening at that IP and port, or the address/port is wrong | Start the server, leave it running, and check port `50505` |
| Server reports address already in use | Another process is already bound to port `50505` | Stop the old Dungeon Escape server with Ctrl+C in its terminal, then start one server instance |
| Works locally but not across two computers | Firewall blocks the port, the devices are on different networks, or a loopback address was used | Use the server's private IPv4 address; allow Python through the private-network firewall; confirm both devices share a LAN |
| `ERROR: Invalid JSON protocol message` | A peer sent a non-JSON line or malformed UTF-8/JSON | Use a JSON object with a string `type`, UTF-8 encoding, and a newline terminator |
| `Protocol message exceeds 4096 bytes` | The encoded protocol line exceeds the receiver's limit | Shorten the message; keep JSON bodies sent to the server at or below 4095 bytes when using LF |
| `Unknown message type` or `It is not your turn` | A client sent an unsupported request or acted outside its turn | Use a supported client action and wait for the server to assign your turn |
| Game window opens but assets fail to load | The `client/assets` directory was not copied completely | Copy the entire project including `client/assets` and `client/assets/dungeon` |
| `No module named tkinter` | Python was installed without Tk support | Install/enable the operating system's Tkinter component for that Python installation |

## 4. Analysis & Evaluation

### Test plan and interface coverage

The tests are standard-library `unittest` cases grouped across
`tests/test_game.py` and `tests/test_multiplayer.py`.

| Test approach | What the repository verifies |
|---|---|
| Unit tests | Board dimensions and walls, key/exit behavior, portals, pickups, enemy movement and hound lifetime |
| Protocol tests | JSON-line round trip, malformed-line recovery and oversized-line recovery |
| Stub-based tests | Client/server interaction using fake network clients, a fake server, and fake retry timers |
| Socket-pair tests | Server handlers, chat broadcast, disconnect notification and isolation between client threads |
| Local TCP integration | Two ViewModels connect to an ephemeral localhost server, exchange state and chat, and observe opponent disconnect |
| Persistence tests | SQLite repository results, role/score storage and per-player match rows |
| GUI-facing test | Connection status updates without requiring a running Tk window |

The tests do not create a real graphical display or establish a connection
between two physical computers.

Run the complete suite from the project root:

```text
python -m unittest discover -s tests
```

**Actual test run in this repository**

```text
..................................
----------------------------------------------------------------------
Ran 34 tests in 0.150s

OK
```

The test command exited successfully. The elapsed time is the duration of
this test-suite run on the machine where it was executed; it is not a game
performance benchmark.

### Two-computer LAN test record

The automated integration test uses localhost, not two physical machines.
Complete this record only after manually testing on a shared local network:

| Field | Manual result |
|---|---|
| Test date | [Insert date] |
| Server computer / OS | [Insert machine and OS] |
| Client computer / OS | [Insert machine and OS] |
| Network type | [Insert shared LAN/Wi-Fi details] |
| Server address and port | [Insert private IPv4 address]:50505 |
| Survivor joined and received state | [Insert result] |
| Monster joined and received state | [Insert result] |
| Turn updates visible on both clients | [Insert result] |
| Chat received on both clients | [Insert result] |
| Disconnect notification | [Insert result] |
| Notes / errors | [Insert manual run notes] |

### Performance criteria

No dedicated performance benchmark is included. The timings below are code
configuration values, not measured throughput or responsiveness results.

| Criterion | Current evidence |
|---|---|
| Test-suite execution time | 0.150 seconds for the recorded 34-test run; machine-specific |
| Entity movement animation | Eight steps at 15 ms intervals are configured; measured duration: [Insert Measured Value] |
| Sprite animation | Four frames are scheduled at 180 ms intervals; measured frame timing: [Insert Measured Value] |
| Client/server round-trip latency on localhost | [Insert Measured Value] |
| Client/server round-trip latency across LAN | [Insert Measured Value] |
| Sustained concurrent matches / client capacity | [Insert Measured Value] |
| Memory use during a match | [Insert Measured Value] |

The test suite verifies behavior, not a target frame rate, network capacity,
or maximum number of concurrent matches.

## 5. Conclusion

Dungeon Escape implements a complete two-client, server-authoritative game
loop with role assignment, validated turns, day/night phases, enemy
pathfinding, Holy Water, chat, disconnect handling, and SQLite match history.
The design separates board rules, network framing, server coordination,
persistence, client state, and Tkinter presentation. The tests exercise the
main rule and interface boundaries, including localhost TCP communication and
failure cases.

Current limitations include the fixed default port, plain TCP without
encryption or authentication, no internet matchmaking, no automated
cross-machine test, and no dedicated performance benchmark. A disconnect
returns the remaining player to the waiting queue rather than restoring an
in-progress match. Possible next steps are to add measured LAN testing,
automated UI tests, configurable deployment settings, and a secure hosted
networking design before supporting play outside a trusted local network.

# Dungeon Escape

Dungeon Escape is a multiplayer dungeon game for two players. The first player
takes the role of the **Survivor**, and the second plays as the **Monster**.
The game takes place on a 12 × 12 board, and players take turns.

## Objective

- **Survivor:** collect all three keys, then reach the exit.
- **Monster:** move the Vampire to catch the Survivor. At night, a Hellhound
  also helps pursue them.

The Survivor can collect holy water and use it to repel the Vampire or
eliminate a nearby Hellhound. Portals make it possible to travel through the
dungeon more quickly.

## How to Play

1. Connect two players to the same server. The first player to join plays as
   the Survivor; the second plays as the Monster.
2. Move using the **arrow keys** or **W, A, S, D**.
3. The Survivor collects items by moving over them. They must find all three
   keys before they can escape.
4. Use holy water with **Space** or the **Use Holy Water** button when it is
   the Survivor's turn.
5. The Monster controls the Vampire and must move onto the Survivor's tile.
6. The game alternates between day and night. During the day, the Survivor
   takes two actions, then the Monster takes one. At night, each player takes
   one action in turn. Each phase lasts six turns.

The game ends when the Survivor reaches the exit with all three keys, or when
the Vampire or Hellhound catches them. Use the chat to communicate during the
game: type a message and press **Enter** or click **Send**.

## Running the Game

### Requirements

- Python 3 with **Tkinter** available.
- All project files, including the `client/assets` directory.
- No external Python packages are required.

Open a terminal at the project root (the directory containing `client`,
`server`, and `shared`).

### Two Players on the Same Computer

Open three terminals at the project root.

1. In the first terminal, start the server:

   ```bash
   python -m server.server
   ```

2. In each of the other two terminals, launch a game window:

   ```bash
   python -m client.gui
   ```

3. In both windows, leave the address as `127.0.0.1` and the port as `50505`,
   enter a name, then click **Connect**.

On Windows, you can use `py` instead of `python`. On some Linux or macOS
systems, use `python3` instead.

### Two Players on Different Computers

1. On the computer hosting the game, start the server:

   ```bash
   python -m server.server
   ```

2. If necessary, allow incoming connections on TCP port `50505` in that
   computer's firewall.
3. On each player's computer, launch the client:

   ```bash
   python -m client.gui
   ```

4. In each window, enter the local IPv4 address of the computer hosting the
   server, keep port `50505`, enter a name, and click **Connect**. Do not use
   `127.0.0.1` from another computer: that address refers to the computer
   currently in use.

Both players must be on the same network or have a network connection
configured to reach the server.

### Different Address or Port

By default, the server listens on all interfaces at `0.0.0.0` and uses port
`50505`. The client lets you enter the server address and port. If you change
the default port, update the server setup in `server/server.py`, then enter
the same port in each client.

## Troubleshooting

- **The connection fails:** make sure the server is running, the address and
  port are correct, and the firewall allows TCP port `50505`.
- **Tkinter cannot be found:** install or enable the Tkinter component for
  your Python installation.
- **The port is already in use:** stop the other server or configure a
  different port, using the same port for the server and all clients.

## Running the Tests

From the project root, run:

```bash
python -m unittest discover -s tests
```

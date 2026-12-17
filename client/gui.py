"""Tkinter graphical client for Dungeon Escape."""

from pathlib import Path
import tkinter as tk
from tkinter import ttk

from client.viewmodel import GameViewModel


class GameGUI:
    TILE = 48
    ANIMATION_STEPS = 8
    ANIMATION_DELAY_MS = 15
    SPRITE_ANIMATION_DELAY_MS = 180
    DIRECTIONS = {
        "Up": (0, -1), "Right": (1, 0), "Down": (0, 1), "Left": (-1, 0),
        "w": (0, -1), "d": (1, 0), "s": (0, 1), "a": (-1, 0),
    }

    def __init__(self, root):
        self.root = root
        self.root.title("Dungeon Escape")
        self.root.resizable(False, False)
        self.sprites = self._load_sprites()
        self.dungeon_sprites = self._load_dungeon_sprites()
        self.view_model = GameViewModel(self._queue_update)
        self.network = None
        self.state = None
        self.connected = False
        self._map_ready = False
        self._key_items = {}
        self._defense_items = {}
        self._defense_kinds = {}
        self._portal_items = []
        self._dynamic_items = {}
        self._last_positions = {}
        self._animation_jobs = {}
        self._animation_frame = 0
        self._sprite_animation_job = None
        self._pending_chat = []
        self._pending_action = False
        self._pending_holy_water = False
        self._build_login()
        self._build_game()
        self._schedule_sprite_animation()
        self.root.bind("<KeyPress>", self._key_pressed)
        self.root.protocol("WM_DELETE_WINDOW", self._close)

    def _load_sprites(self):
        asset_dir = Path(__file__).with_name("assets")
        sprite_files = {
            "floor_1": ("floor_1.png", 3),
            "floor_2": ("floor_2.png", 3),
            "wall": ("wall_mid.png", 3),
            "gate_locked": ("doors_leaf_closed.png", 1),
            "gate_unlocked": ("doors_leaf_open.png", 1),
        }
        sprites = {}
        for name, (filename, scale) in sprite_files.items():
            image = tk.PhotoImage(master=self.root, file=str(asset_dir / filename))
            sprites[name] = image.zoom(scale, scale)
        return sprites

    def _load_dungeon_sprites(self):
        asset_dir = Path(__file__).with_name("assets") / "dungeon"
        frame_sets = {
            "vampire": ("vampire_f{}.png", True),
            "hound": ("monster_f{}.png", True),
            "keys": ("key_f{}.png", False),
            "holy_water": ("holy_water_f{}.png", False),
            "portal_a": ("portal_a_f{}.png", False),
            "portal_b": ("portal_b_f{}.png", False),
        }
        animations = {}
        for name, (pattern, remove_backdrop) in frame_sets.items():
            frames = []
            for index in range(4):
                image = tk.PhotoImage(
                    master=self.root, file=str(asset_dir / pattern.format(index)))
                if remove_backdrop:
                    self._remove_corner_color(image)
                frames.append(image.zoom(3, 3))
            animations[name] = frames

        player_frames = []
        for index in range(4):
            image = tk.PhotoImage(
                master=self.root,
                file=str(asset_dir.parent / "knight_m_idle_anim_f{}.png".format(index)))
            player_frames.append(image.zoom(2, 2))
        animations["player"] = player_frames
        return animations

    @staticmethod
    def _remove_corner_color(image):
        background = image.get(0, 0)
        if image.transparency_get(0, 0):
            return

        width, height = image.width(), image.height()
        border = set()
        for x in range(width):
            border.add((x, 0))
            border.add((x, height - 1))
        for y in range(height):
            border.add((0, y))
            border.add((width - 1, y))

        pending = [point for point in border if image.get(*point) == background]
        transparent = set(pending)
        while pending:
            x, y = pending.pop()
            for neighbor in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                nx, ny = neighbor
                if (0 <= nx < width and 0 <= ny < height
                        and neighbor not in transparent
                        and image.get(nx, ny) == background):
                    transparent.add(neighbor)
                    pending.append(neighbor)
        for x, y in transparent:
            image.transparency_set(x, y, True)

    def _build_login(self):
        self.login = ttk.Frame(self.root, padding=(10, 8))
        self.login.pack(fill="x")
        ttk.Label(self.login, text="DUNGEON ESCAPE",
                  font=("TkDefaultFont", 15, "bold")).pack(side="left", padx=(0, 12))

        self.host_var = tk.StringVar(value="127.0.0.1")
        self.port_var = tk.StringVar(value="50505")
        self.username_var = tk.StringVar(value="Player")
        for label, variable, width in (
                ("Server IP", self.host_var, 13),
                ("Port", self.port_var, 6),
                ("Username", self.username_var, 12)):
            ttk.Label(self.login, text=label).pack(side="left", padx=(4, 2))
            ttk.Entry(self.login, textvariable=variable, width=width).pack(side="left")

        self.connect_button = ttk.Button(self.login, text="Connect", command=self._connect)
        self.connect_button.pack(side="left", padx=8)
        self.status_dot = tk.Canvas(self.login, width=16, height=16,
                                    highlightthickness=0, borderwidth=0)
        self.status_dot.pack(side="left", padx=(5, 2))
        self.status_dot_id = self.status_dot.create_oval(
            3, 3, 13, 13, fill="#d64c4c", outline="")
        self.status_var = tk.StringVar(value="Disconnected")
        self.status_label = ttk.Label(self.login, textvariable=self.status_var)
        self.status_label.pack(side="left")

    def _build_game(self):
        self.container = ttk.Frame(self.root, padding=(10, 0, 10, 10))
        self.container.pack()
        self.canvas = tk.Canvas(
            self.container, width=12 * self.TILE, height=12 * self.TILE,
            highlightthickness=0, bg="#11131b")
        self.canvas.grid(row=0, column=0, sticky="n")

        self.hud = ttk.Frame(self.container, padding=(14, 0, 0, 0), width=300)
        self.hud.grid(row=0, column=1, sticky="n")
        self.hud.grid_propagate(False)

        self.role_var = tk.StringVar(value="Not connected")
        self.phase_var = tk.StringVar(value="Connect to begin")
        self.keys_var = tk.StringVar(value="Keys: 0/3")
        self.turns_var = tk.StringVar(value="Turn: 0")
        self.holy_water_var = tk.StringVar(value="Holy Water: 0")
        self.monster_var = tk.StringVar(value="Night monster: none")
        self.game_status_var = tk.StringVar(value="Connect to a game server to begin.")

        for variable, font in (
                (self.role_var, ("TkDefaultFont", 11, "bold")),
                (self.phase_var, ("TkDefaultFont", 11, "bold")),
                (self.keys_var, ("TkDefaultFont", 10, "bold")),
                (self.turns_var, ("TkDefaultFont", 10)),
                (self.holy_water_var, ("TkDefaultFont", 10)),
                (self.monster_var, ("TkDefaultFont", 10))):
            ttk.Label(self.hud, textvariable=variable, font=font).pack(
                anchor="w", pady=2)
        ttk.Label(self.hud, textvariable=self.game_status_var,
                  wraplength=275, foreground="#8b5a16").pack(anchor="w", pady=(5, 4))

        self.use_water_button = ttk.Button(
            self.hud, text="Use Holy Water [Space]", command=self._use_holy_water)
        self.use_water_button.pack(fill="x", pady=(4, 2))
        self.rematch_button = ttk.Button(
            self.hud, text="Request rematch", command=self._restart)
        self.rematch_button.pack(fill="x", pady=2)
        ttk.Button(self.hud, text="Refresh leaderboard",
                   command=self._leaderboard).pack(fill="x", pady=2)

        ttk.Label(self.hud, text="Legend", font=("TkDefaultFont", 10, "bold")).pack(
            anchor="w", pady=(7, 1))
        legend = ttk.Frame(self.hud)
        legend.pack(fill="x")
        for sprite_name, label in (
                ("keys", "Key"), ("portal_a", "Portal"),
                ("gate_locked", "Exit"), ("holy_water", "Holy Water")):
            image = (self.dungeon_sprites[sprite_name][0]
                     if sprite_name in self.dungeon_sprites
                     else self.sprites[sprite_name])
            ttk.Label(legend, image=image, text=label,
                      compound="left").pack(side="left", padx=(0, 8))

        ttk.Label(self.hud, text="Leaderboard",
                  font=("TkDefaultFont", 10, "bold")).pack(anchor="w", pady=(6, 1))
        leaderboard_frame = ttk.Frame(self.hud)
        leaderboard_frame.pack(fill="x")
        self.leaderboard = tk.Listbox(leaderboard_frame, width=39, height=5)
        leaderboard_scroll = ttk.Scrollbar(
            leaderboard_frame, orient="vertical", command=self.leaderboard.yview)
        self.leaderboard.configure(yscrollcommand=leaderboard_scroll.set)
        self.leaderboard.pack(side="left", fill="x", expand=True)
        leaderboard_scroll.pack(side="right", fill="y")

        ttk.Label(self.hud, text="Live chat",
                  font=("TkDefaultFont", 10, "bold")).pack(anchor="w", pady=(6, 1))
        chat_frame = ttk.Frame(self.hud)
        chat_frame.pack(fill="both", expand=True)
        self.chat_log = tk.Listbox(chat_frame, width=39, height=7)
        chat_scroll = ttk.Scrollbar(
            chat_frame, orient="vertical", command=self.chat_log.yview)
        self.chat_log.configure(yscrollcommand=chat_scroll.set)
        self.chat_log.pack(side="left", fill="both", expand=True)
        chat_scroll.pack(side="right", fill="y")
        chat_input_frame = ttk.Frame(self.hud)
        chat_input_frame.pack(fill="x", pady=(3, 0))
        self.chat_input_var = tk.StringVar()
        self.chat_entry = ttk.Entry(chat_input_frame, textvariable=self.chat_input_var)
        self.chat_entry.pack(side="left", fill="x", expand=True)
        self.chat_entry.bind("<Return>", self._send_chat)
        self.send_chat_button = ttk.Button(
            chat_input_frame, text="Send", command=self._send_chat)
        self.send_chat_button.pack(side="right", padx=(4, 0))

    def _connect(self):
        host = self.host_var.get().strip()
        port = self.port_var.get().strip()
        username = self.username_var.get().strip() or "Player"
        self.game_status_var.set("Connecting to server...")
        self.view_model.connect(host, port, username)

    def _queue_update(self, kind, payload):
        try:
            self.root.after(0, self._handle_update, kind, payload)
        except tk.TclError:
            pass

    def _handle_update(self, kind, payload):
        if kind == "connection":
            status, message, error = payload
            self.connected = status == "connected"
            self.network = self.view_model.network
            if status != "connected":
                self.state = None
                self.canvas.delete("valid-move")
            self._set_connection(status)
            if status == "connected":
                self.game_status_var.set("Connected. Waiting for opponent...")
            elif status == "retrying":
                self.game_status_var.set("Server unreachable; retrying...")
            elif status == "failed":
                self.game_status_var.set(
                    "Server unreachable after 3 retries. Check the address and try again.")
            elif status == "disconnected":
                self.game_status_var.set(message)
            self._update_controls()
            if status == "connected" and self.state is not None:
                self._render()
            return

        message = payload
        message_type = message.get("type")
        if message_type == "STATE":
            self._pending_action = False
            self._pending_holy_water = False
            previous_water = (
                self.state.get("player", {}).get("holy_water", 0)
                if self.state else 0)
            self.state = message.get("state")
            self.view_model.state = self.state
            current_water = self.state.get("player", {}).get("holy_water", 0)
            if current_water < previous_water:
                self._splash_ring()
                self._append_system_chat("Holy Water used.")
            self._render()
        elif message_type == "CHAT_BROADCAST":
            self._append_chat(message)
        elif message_type == "LEADERBOARD":
            self._show_leaderboard(message.get("entries", []))
        elif message_type == "GAME_OVER":
            role = message.get("role", "")
            result = self._display_result(message.get("result", "GAME OVER"))
            self.game_status_var.set(
                "{} - {} points in {} turns".format(
                    result,
                    message.get("score", 0), message.get("turns", 0)))
            if role:
                self.role_var.set("You are the {}".format(self._display_role(role)))
            self._update_controls()
        elif message_type == "OPPONENT_LEFT":
            username = message.get("username", "Opponent")
            self.game_status_var.set("{} left the match.".format(username))
            self.role_var.set("Waiting for opponent...")
            self._update_controls()
        elif message_type == "ERROR":
            self._pending_action = False
            self._pending_holy_water = False
            self.game_status_var.set(message.get("message", "The server rejected the action."))
            if self.state is not None:
                self._update_highlights(self.state)
            self._update_controls()

    def _set_connection(self, connected):
        if isinstance(connected, bool):
            status = "connected" if connected else "disconnected"
        else:
            status = connected
        labels = {
            "connecting": ("Connecting...", "orange"),
            "connected": ("Connected", "green"),
            "retrying": ("Retrying...", "orange"),
            "failed": ("Unavailable", "red"),
            "disconnected": ("Disconnected", "red"),
        }
        label, color = labels.get(status, labels["disconnected"])
        self.status_var.set(label)
        if hasattr(self, "status_dot"):
            self.status_dot.itemconfigure(self.status_dot_id, fill=color)
        if hasattr(self, "status_label"):
            self.status_label.configure(foreground=color)

    def _show_leaderboard(self, entries):
        self.leaderboard.delete(0, tk.END)
        for entry in entries:
            self.leaderboard.insert(
                tk.END, "{} ({})  {} pts".format(
                    entry.get("username", "Player"),
                    self._display_role(entry.get("role", "Unknown")),
                    entry.get("score", 0)))

    def _append_chat(self, message):
        username = message.get("username", "Player")
        role = self._display_role(message.get("role", ""))
        text = message.get("message", message.get("text", ""))
        prefix = "{} [{}]".format(username, role) if role else username
        self.chat_log.insert(tk.END, "{}: {}".format(prefix, text))
        self.chat_log.see(tk.END)
        if (username == (self.username_var.get().strip() or "Player")
                and role == self._my_role()
                and text in self._pending_chat):
            self._pending_chat.remove(text)
            if self.chat_input_var.get().strip() == text:
                self.chat_input_var.set("")

    @staticmethod
    def _display_role(role):
        return "Monster" if role == "Vampire" else role

    @staticmethod
    def _display_result(result):
        return {
            "VAMPIRE_WIN": "Monster wins",
            "MONSTER_WIN": "Monster wins",
            "SURVIVOR_WIN": "Survivor wins",
        }.get(result, result)

    def _append_system_chat(self, text):
        self.chat_log.insert(tk.END, "System: {}".format(text))
        self.chat_log.see(tk.END)

    def _send_chat(self, event=None):
        text = self.chat_input_var.get()
        if not text.strip():
            return "break"
        if self.view_model.send_chat(text):
            self._pending_chat.append(text.strip())
        else:
            self.game_status_var.set("Message not sent; it is still in the chat box.")
        return "break"

    def _send_move(self, direction):
        if self._is_my_turn():
            if self.view_model.send_move(direction):
                self._pending_action = True
                self._update_highlights(self.state)
                self._update_controls()
            else:
                self.game_status_var.set("Move not sent; waiting for the server.")

    def _use_holy_water(self):
        if (self._is_my_turn() and self._my_role() == "Survivor"
                and not self._pending_holy_water):
            if self.state.get("player", {}).get("holy_water", 0) < 1:
                self.game_status_var.set("Collect Holy Water before using it.")
            elif self.view_model.use_holy_water():
                self._pending_holy_water = True
                self._update_controls()
            else:
                self.game_status_var.set(
                    "Holy Water action not sent; retry when connected.")

    def _splash_ring(self):
        if self.state is None:
            return
        player = self.state.get("player", {})
        center_x, center_y = self._center(player)
        ring = self.canvas.create_oval(
            center_x - 8, center_y - 8, center_x + 8, center_y + 8,
            outline="#70dfff", width=3, tags=("splash",))

        def expand(step):
            if step >= 6:
                self.canvas.delete(ring)
                return
            radius = 8 + step * 7
            self.canvas.coords(
                ring, center_x - radius, center_y - radius,
                center_x + radius, center_y + radius)
            self.canvas.itemconfigure(ring, width=max(1, 3 - step // 2))
            self.root.after(25, expand, step + 1)

        self.root.after(25, expand, 1)

    def _restart(self):
        if not self.view_model.restart():
            self.game_status_var.set("Connect to the server before requesting a rematch.")

    def _leaderboard(self):
        if not self.view_model.request_leaderboard():
            self.game_status_var.set("Connect to the server to refresh the leaderboard.")

    def _is_my_turn(self):
        return bool(
            self.connected and self.state and self.state.get("your_turn")
            and not self.state.get("game_over") and not self.state.get("waiting")
            and not self._pending_action)

    def _my_role(self):
        role = self.state.get("role", "") if self.state else ""
        return self._display_role(role)

    def _key_pressed(self, event):
        if isinstance(event.widget, (tk.Entry, ttk.Entry)):
            return
        if event.keysym == "space":
            self._use_holy_water()
            return "break"
        direction = self.DIRECTIONS.get(event.keysym)
        if direction is not None:
            delta_to_name = {(0, -1): "UP", (1, 0): "RIGHT",
                             (0, 1): "DOWN", (-1, 0): "LEFT"}
            self._send_move(delta_to_name[direction])
            return "break"

    def _build_static_map(self, state):
        self.canvas.delete("all")
        width, height = state["width"], state["height"]
        self.canvas.create_rectangle(
            0, 0, width * self.TILE, height * self.TILE,
            fill="#11131b", outline="", tags=("static",))
        walls = {(tile["x"], tile["y"]) for tile in state["walls"]}
        for y in range(height):
            for x in range(width):
                image = self.sprites["wall"] if (x, y) in walls else self.sprites[
                    "floor_1" if (x + y) % 2 else "floor_2"]
                self.canvas.create_image(
                    x * self.TILE, y * self.TILE, image=image,
                    anchor="nw", tags=("static",))

        for index, portal in enumerate(state.get("portals", [])):
            variant = "portal_a" if index == 0 else "portal_b"
            item_id = self.canvas.create_image(
                *self._center(portal), image=self.dungeon_sprites[variant][0],
                tags=("map-object",))
            self._portal_items.append((item_id, variant))

        gate = state["exit_gate"]
        self._gate_item = self.canvas.create_image(
            *self._center(gate), image=self.sprites["gate_locked"],
            tags=("map-object",))
        self._night_overlay = None
        self._map_ready = True

    def _sync_map_objects(self, state):
        keys = state.get("keys", state.get("relics", []))
        remaining_keys = {
            (item["x"], item["y"]) for item in keys
        }
        for position in remaining_keys:
            if position not in self._key_items:
                x, y = position
                self._key_items[position] = self.canvas.create_image(
                    x * self.TILE + self.TILE // 2,
                    y * self.TILE + self.TILE // 2,
                    image=self.dungeon_sprites["keys"][0], tags=("map-object",))
        for position, item_id in self._key_items.items():
            self.canvas.itemconfigure(
                item_id, state="normal" if position in remaining_keys else "hidden")

        remaining_defenses = {
            (item["x"], item["y"]): item["kind"]
            for item in state.get("defenses", [])
            if item.get("kind") == "holy_water"
        }
        for position, kind in remaining_defenses.items():
            if position not in self._defense_items:
                x, y = position
                self._defense_items[position] = self.canvas.create_image(
                    x * self.TILE + self.TILE // 2,
                    y * self.TILE + self.TILE // 2,
                    image=(self.dungeon_sprites[kind][0] if kind == "holy_water"
                           else self.sprites[kind]), tags=("map-object",))
                self._defense_kinds[position] = kind
        for position, item_id in self._defense_items.items():
            self.canvas.itemconfigure(
                item_id, state="normal" if position in remaining_defenses else "hidden")

        gate = state["exit_gate"]
        gate_sprite = "gate_unlocked" if gate.get("unlocked") else "gate_locked"
        self.canvas.itemconfigure(self._gate_item, image=self.sprites[gate_sprite])

    def _ensure_dynamic_items(self):
        if self._dynamic_items:
            return
        for name in ("player", "vampire", "hound"):
            self._dynamic_items[name] = self.canvas.create_image(
                0, 0, image=self.dungeon_sprites[name][0], anchor="s", state="hidden",
                tags=("dynamic",))

    def _schedule_sprite_animation(self):
        self._animation_frame = (self._animation_frame + 1) % 4
        frame = self._animation_frame
        for name, item_id in self._dynamic_items.items():
            self.canvas.itemconfigure(
                item_id, image=self.dungeon_sprites[name][frame])
        for item_id in self._key_items.values():
            self.canvas.itemconfigure(item_id, image=self.dungeon_sprites["keys"][frame])
        for position, item_id in self._defense_items.items():
            if self._defense_kinds[position] == "holy_water":
                self.canvas.itemconfigure(
                    item_id, image=self.dungeon_sprites["holy_water"][frame])
        for item_id, variant in self._portal_items:
            self.canvas.itemconfigure(
                item_id, image=self.dungeon_sprites[variant][frame])
        self._sprite_animation_job = self.root.after(
            self.SPRITE_ANIMATION_DELAY_MS, self._schedule_sprite_animation)

    def _update_highlights(self, state):
        self.canvas.delete("valid-move")
        if not self._is_my_turn():
            return
        role = self._my_role()
        position = state["vampire"] if role == "Monster" else state["player"]
        walls = {(tile["x"], tile["y"]) for tile in state["walls"]}
        for dx, dy in ((0, -1), (1, 0), (0, 1), (-1, 0)):
            x, y = position["x"] + dx, position["y"] + dy
            if (0 <= x < state["width"] and 0 <= y < state["height"]
                    and (x, y) not in walls):
                left, top = x * self.TILE, y * self.TILE
                self.canvas.create_rectangle(
                    left + 2, top + 2, left + self.TILE - 2, top + self.TILE - 2,
                    fill="#d8f6af", stipple="gray25", outline="#e8ffc5",
                    tags=("valid-move",))

    def _entity_position(self, entity):
        return (entity["x"] * self.TILE + self.TILE // 2,
                (entity["y"] + 1) * self.TILE - 3)

    def _place_entity(self, name, entity, visible=True):
        item_id = self._dynamic_items[name]
        if not visible or entity is None:
            self._cancel_animation(name)
            self.canvas.itemconfigure(item_id, state="hidden")
            self._last_positions.pop(name, None)
            return

        target = self._entity_position(entity)
        self.canvas.itemconfigure(item_id, state="normal")
        if self._last_positions.get(name) == target:
            return
        current = self.canvas.coords(item_id)
        was_visible = name in self._last_positions
        self._cancel_animation(name)
        if not was_visible or len(current) != 2:
            self.canvas.coords(item_id, *target)
        else:
            self._animate_entity(name, item_id, tuple(current), target)
        self._last_positions[name] = target

    def _animate_entity(self, name, item_id, start, target):
        def step(index):
            if index > self.ANIMATION_STEPS:
                self._animation_jobs.pop(name, None)
                self.canvas.coords(item_id, *target)
                return
            progress = index / float(self.ANIMATION_STEPS)
            eased = 1 - (1 - progress) ** 2
            x = start[0] + (target[0] - start[0]) * eased
            y = start[1] + (target[1] - start[1]) * eased
            self.canvas.coords(item_id, x, y)
            if index == self.ANIMATION_STEPS:
                self._animation_jobs.pop(name, None)
            else:
                self._animation_jobs[name] = self.root.after(
                    self.ANIMATION_DELAY_MS, step, index + 1)

        self._animation_jobs[name] = self.root.after(
            self.ANIMATION_DELAY_MS, step, 1)

    def _cancel_animation(self, name):
        job = self._animation_jobs.pop(name, None)
        if job is not None:
            try:
                self.root.after_cancel(job)
            except tk.TclError:
                pass

    def _render(self):
        state = self.state
        if state is None:
            return
        if not self._map_ready:
            self._build_static_map(state)
            self._ensure_dynamic_items()
        self._sync_map_objects(state)
        if self._night_overlay is None:
            self._night_overlay = self.canvas.create_rectangle(
                0, 0, state["width"] * self.TILE, state["height"] * self.TILE,
                fill="#10254b", stipple="gray25", outline="",
                state="hidden", tags=("night-overlay",))
        phase = state.get("phase", state.get("day_night", "Day")).lower()
        self.canvas.itemconfigure(
            self._night_overlay, state="normal" if phase == "night" else "hidden")
        self._update_highlights(state)
        self._place_entity("player", state.get("player"))
        self._place_entity("vampire", state.get("vampire"))
        hounds = state.get("hounds", [])
        self._place_entity("hound", hounds[0] if hounds else None)
        self.canvas.tag_raise("dynamic")

        role = self._display_role(state.get("role", "Survivor"))
        self.role_var.set("You are the {}".format(role))
        if state.get("waiting") or len(state.get("players", [])) < 2:
            self.role_var.set("Waiting for opponent...")
        phase = state.get("phase", state.get("day_night", "Day")).upper()
        self.phase_var.set("{} ({} turns left)".format(
            phase, self._phase_turns_left(state, phase)))
        player = state.get("player") or {}
        keys_collected = player.get(
            "keys_collected", player.get("relics_collected", player.get("keys", 0)))
        self.keys_var.set("Keys: {}/3".format(keys_collected))
        self.turns_var.set("Turn: {}".format(state.get("turns", 0)))
        self.holy_water_var.set("Holy Water: {}".format(
            state.get("player", {}).get("holy_water", 0)))
        self.monster_var.set("Night monster: {}".format(
            "active" if hounds else "none"))

        if state.get("waiting"):
            self.game_status_var.set("Waiting for opponent...")
        elif state.get("waiting_rematch"):
            self.game_status_var.set("Waiting for the opponent to request a rematch...")
        elif state.get("game_over"):
            self.game_status_var.set("{} - Score: {}".format(
                self._display_result(state.get("result", "GAME OVER")),
                state.get("score", 0)))
        elif self._is_my_turn():
            self.game_status_var.set("Your turn")
        else:
            self.game_status_var.set("Waiting for the {}...".format(
                self._display_role(state.get("current_role", "opponent"))))
        self._update_controls()

    def _phase_turns_left(self, state, phase):
        rounds_left = max(0, 6 - int(state.get("phase_round", 0)))
        if phase == "DAY":
            actions_per_round = 3
            if self._display_role(state.get("current_role")) == "Monster":
                action_index = 2
            else:
                action_index = 1 if int(state.get("turns", 0)) % 3 == 1 else 0
        else:
            actions_per_round = 2
            action_index = (
                1 if self._display_role(state.get("current_role")) == "Monster" else 0)
        return max(0, rounds_left * actions_per_round - action_index)

    def _update_controls(self):
        if not hasattr(self, "use_water_button"):
            return
        state = self.state or {}
        my_turn = self._is_my_turn()
        survivor_turn = my_turn and self._my_role() == "Survivor"
        has_water = state.get("player", {}).get("holy_water", 0) > 0
        self.use_water_button.configure(
            text="Use Holy Water [Space] ({})".format(
                state.get("player", {}).get("holy_water", 0)),
            state="normal" if (
                survivor_turn and has_water and not self._pending_holy_water
            ) else "disabled")
        self.rematch_button.configure(
            state="normal" if self.connected and state.get("game_over") else "disabled")
        self.send_chat_button.configure(
            state="normal" if self.connected else "disabled")
        self.connect_button.configure(
            state="disabled" if self.view_model.connection_status in (
                "connecting", "connected") else "normal")

    def _center(self, position):
        return (position["x"] * self.TILE + self.TILE // 2,
                position["y"] * self.TILE + self.TILE // 2)

    def _close(self):
        if self._sprite_animation_job is not None:
            try:
                self.root.after_cancel(self._sprite_animation_job)
            except tk.TclError:
                pass
        self.view_model.disconnect()
        self.root.destroy()


def main():
    root = tk.Tk()
    GameGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()

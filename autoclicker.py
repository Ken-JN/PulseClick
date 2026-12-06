"""PC AutoClicker with mouse position recording and randomized click timing."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import random
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from win32_input import (
    VK_ESCAPE,
    VK_F6,
    VK_F7,
    click_at,
    enable_dpi_awareness,
    get_cursor_pos,
    is_key_down,
    mouse_down,
    mouse_up,
)


@dataclass
class ClickPoint:
    """A recorded mouse click target and optional per-point delay override."""

    x: int
    y: int
    button: str = "Left"
    min_ms: int | None = None
    max_ms: int | None = None

    def delay_label(self, global_min: int, global_max: int) -> str:
        if self.min_ms is not None and self.max_ms is not None:
            if self.min_ms == self.max_ms:
                return f"{self.min_ms} ms"
            return f"{self.min_ms}–{self.max_ms} ms"
        return f"Global ({global_min}–{global_max})"


def compute_random_delay_ms(
    global_min: int,
    global_max: int,
    point: ClickPoint | None = None,
) -> int:
    """Return a randomized delay in milliseconds for the next click."""
    if point is not None and point.min_ms is not None and point.max_ms is not None:
        lo, hi = point.min_ms, point.max_ms
    else:
        lo, hi = global_min, global_max
    if lo > hi:
        lo, hi = hi, lo
    lo = max(10, lo)
    hi = max(lo, hi)
    return random.randint(lo, hi)


def parse_delay_spec(raw: str) -> tuple[int | None, int | None]:
    """Parse '', '500', or '400-800' into (min_ms, max_ms) or (None, None)."""
    text = raw.strip().lower()
    if not text or text == "global":
        return None, None
    if "-" in text:
        parts = [p.strip() for p in text.split("-", 1)]
        lo = int(parts[0])
        hi = int(parts[1])
        if lo < 10 or hi < 10:
            raise ValueError("Delay must be at least 10 ms.")
        if lo > hi:
            lo, hi = hi, lo
        return lo, hi
    val = int(text)
    if val < 10:
        raise ValueError("Delay must be at least 10 ms.")
    return val, val


def parse_hold_spec(raw: str) -> tuple[int, int]:
    """Parse '', '0', '500', or '300-700' into (min_hold_ms, max_hold_ms)."""
    text = raw.strip()
    if not text:
        return 0, 0
    if "-" in text:
        parts = [p.strip() for p in text.split("-", 1)]
        lo, hi = int(parts[0]), int(parts[1])
        if lo < 0 or hi < 0:
            raise ValueError("Hold duration cannot be negative.")
        if lo > hi:
            lo, hi = hi, lo
        return lo, hi
    val = int(text)
    if val < 0:
        raise ValueError("Hold duration cannot be negative.")
    return val, val


def compute_hold_ms(lo: int, hi: int) -> int:
    """Return a randomized hold duration in ms, or 0 for instant tap."""
    if hi <= 0:
        return 0
    return random.randint(max(0, lo), hi)


class AutoClickerApp:
    """Tkinter GUI for recording mouse positions and running randomized clicks."""

    BG = "#18181b"
    CARD = "#27272a"
    FG = "#f4f4f5"
    MUTED = "#a1a1aa"
    ACCENT = "#3b82f6"
    SUCCESS = "#22c55e"
    DANGER = "#ef4444"
    BORDER = "#3f3f46"

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("PC AutoClicker — Position Recorder & Randomizer")
        self.root.geometry("840x730")
        self.root.minsize(740, 660)
        self.root.configure(bg=self.BG)

        self.points: list[ClickPoint] = []
        self.running = False
        self.stop_event = threading.Event()
        self.worker_thread: threading.Thread | None = None
        self.hotkey_stop_event = threading.Event()
        self.click_count = 0
        self._held_button: str | None = None
        self._hold_lock = threading.Lock()

        # Tk variables
        self.mode_var = tk.StringVar(value="sequence")
        self.action_var = tk.StringVar(value="click")
        self.default_btn_var = tk.StringVar(value="Left")
        self.min_delay_var = tk.StringVar(value="500")
        self.max_delay_var = tk.StringVar(value="1200")
        self.hold_duration_var = tk.StringVar(value="0")
        self.jitter_var = tk.StringVar(value="0")
        self.repeat_mode_var = tk.StringVar(value="infinite")
        self.repeat_count_var = tk.StringVar(value="50")
        self.cursor_var = tk.StringVar(value="Cursor: (0, 0)")
        self.status_var = tk.StringVar(
            value="Ready — Press F7 to record mouse position, F6 to Start/Stop"
        )

        self._configure_styles()
        self._build_ui()
        self._start_cursor_tracker()
        self._start_hotkey_listener()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _configure_styles(self) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "Treeview",
            background="#1e1e22",
            foreground=self.FG,
            fieldbackground="#1e1e22",
            borderwidth=0,
            rowheight=26,
            font=("Segoe UI", 9),
        )
        style.configure(
            "Treeview.Heading",
            background="#2e2e34",
            foreground=self.FG,
            relief="flat",
            font=("Segoe UI", 9, "bold"),
        )
        style.map("Treeview", background=[("selected", "#2563eb")])

    def _build_ui(self) -> None:
        # Header
        header = tk.Frame(self.root, bg=self.BG, padx=16, pady=12)
        header.pack(fill="x")

        tk.Label(
            header,
            text="PC AutoClicker",
            font=("Segoe UI", 16, "bold"),
            bg=self.BG,
            fg=self.FG,
        ).pack(side="left")

        tk.Label(
            header,
            textvariable=self.cursor_var,
            font=("Consolas", 10, "bold"),
            bg=self.CARD,
            fg="#60a5fa",
            padx=10,
            pady=4,
        ).pack(side="right")

        # Main container
        main = tk.Frame(self.root, bg=self.BG, padx=16)
        main.pack(fill="both", expand=True)

        # Left column: Recorded Positions
        left = tk.Frame(main, bg=self.CARD, bd=1, relief="solid", padx=12, pady=10)
        left.pack(side="left", fill="both", expand=True, padx=(0, 8))

        top_left = tk.Frame(left, bg=self.CARD)
        top_left.pack(fill="x", pady=(0, 8))
        tk.Label(
            top_left,
            text="Recorded Mouse Positions",
            font=("Segoe UI", 11, "bold"),
            bg=self.CARD,
            fg=self.FG,
        ).pack(side="left")
        tk.Label(
            top_left,
            text="Hotkey: F7",
            font=("Segoe UI", 9),
            bg=self.CARD,
            fg=self.MUTED,
        ).pack(side="right")

        cols = ("idx", "x", "y", "button", "delay")
        self.tree = ttk.Treeview(left, columns=cols, show="headings", selectmode="browse")
        self.tree.heading("idx", text="#")
        self.tree.heading("x", text="X")
        self.tree.heading("y", text="Y")
        self.tree.heading("button", text="Button")
        self.tree.heading("delay", text="Delay")

        self.tree.column("idx", width=36, anchor="center")
        self.tree.column("x", width=65, anchor="center")
        self.tree.column("y", width=65, anchor="center")
        self.tree.column("button", width=85, anchor="center")
        self.tree.column("delay", width=130, anchor="center")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda _e: self.edit_selected_point())

        btn_row1 = tk.Frame(left, bg=self.CARD, pady=8)
        btn_row1.pack(fill="x")
        self._make_btn(
            btn_row1, "Record in 3s", self.record_with_countdown, self.ACCENT
        ).pack(side="left", padx=(0, 6))
        self._make_btn(btn_row1, "+ Add Manual", self.add_manual_point, "#3f3f46").pack(
            side="left", padx=(0, 6)
        )
        self._make_btn(btn_row1, "Edit", self.edit_selected_point, "#3f3f46").pack(
            side="left", padx=(0, 6)
        )
        self._make_btn(btn_row1, "Remove", self.remove_selected_point, "#3f3f46").pack(
            side="left"
        )

        btn_row2 = tk.Frame(left, bg=self.CARD)
        btn_row2.pack(fill="x")
        self._make_btn(btn_row2, "Move Up", lambda: self.move_selected(-1), "#3f3f46").pack(
            side="left", padx=(0, 6)
        )
        self._make_btn(
            btn_row2, "Move Down", lambda: self.move_selected(1), "#3f3f46"
        ).pack(side="left", padx=(0, 6))
        self._make_btn(btn_row2, "Clear All", self.clear_points, "#52525b").pack(
            side="left", padx=(0, 6)
        )
        self._make_btn(btn_row2, "Save", self.save_preset, "#3f3f46").pack(
            side="right", padx=(6, 0)
        )
        self._make_btn(btn_row2, "Load", self.load_preset, "#3f3f46").pack(side="right")

        # Right column: Timing & Click Settings
        right = tk.Frame(main, bg=self.CARD, padx=12, pady=10, width=290)
        right.pack(side="right", fill="y")
        right.pack_propagate(False)

        tk.Label(
            right,
            text="Randomization & Options",
            font=("Segoe UI", 11, "bold"),
            bg=self.CARD,
            fg=self.FG,
        ).pack(anchor="w", pady=(0, 8))

        # Target mode
        tk.Label(
            right, text="Click Target Mode", font=("Segoe UI", 9, "bold"), bg=self.CARD, fg=self.MUTED
        ).pack(anchor="w")
        tk.Radiobutton(
            right,
            text="Recorded Positions (in order)",
            variable=self.mode_var,
            value="sequence",
            bg=self.CARD,
            fg=self.FG,
            selectcolor=self.BG,
            activebackground=self.CARD,
            activeforeground=self.FG,
        ).pack(anchor="w")
        tk.Radiobutton(
            right,
            text="Current Mouse Cursor",
            variable=self.mode_var,
            value="cursor",
            bg=self.CARD,
            fg=self.FG,
            selectcolor=self.BG,
            activebackground=self.CARD,
            activeforeground=self.FG,
        ).pack(anchor="w", pady=(0, 10))

        # Action mode (Click vs Continuous Hold)
        tk.Label(
            right, text="Action Mode", font=("Segoe UI", 9, "bold"), bg=self.CARD, fg=self.MUTED
        ).pack(anchor="w")
        tk.Radiobutton(
            right,
            text="Click (Tap / Timed Hold)",
            variable=self.action_var,
            value="click",
            command=self._update_start_button_label,
            bg=self.CARD,
            fg=self.FG,
            selectcolor=self.BG,
            activebackground=self.CARD,
            activeforeground=self.FG,
        ).pack(anchor="w")
        tk.Radiobutton(
            right,
            text="Hold Continuously (until stopped)",
            variable=self.action_var,
            value="hold",
            command=self._update_start_button_label,
            bg=self.CARD,
            fg=self.FG,
            selectcolor=self.BG,
            activebackground=self.CARD,
            activeforeground=self.FG,
        ).pack(anchor="w", pady=(0, 8))

        # Default mouse button
        row_btn = tk.Frame(right, bg=self.CARD)
        row_btn.pack(fill="x", pady=(0, 10))
        tk.Label(row_btn, text="Default Button:", bg=self.CARD, fg=self.FG).pack(
            side="left"
        )
        btn_menu = ttk.Combobox(
            row_btn,
            textvariable=self.default_btn_var,
            values=("Left", "Right", "Middle", "Double Left"),
            state="readonly",
            width=12,
        )
        btn_menu.pack(side="right")

        # Randomized delay range
        tk.Label(
            right,
            text="Randomized Delay Between Clicks (ms)",
            font=("Segoe UI", 9, "bold"),
            bg=self.CARD,
            fg=self.MUTED,
        ).pack(anchor="w")

        delay_grid = tk.Frame(right, bg=self.CARD, pady=4)
        delay_grid.pack(fill="x", pady=(0, 8))
        tk.Label(delay_grid, text="Min (ms):", bg=self.CARD, fg=self.FG).grid(
            row=0, column=0, sticky="w", pady=2
        )
        tk.Entry(
            delay_grid, textvariable=self.min_delay_var, width=10, bg=self.BG, fg=self.FG, insertbackground=self.FG
        ).grid(row=0, column=1, sticky="e", padx=(8, 0))

        tk.Label(delay_grid, text="Max (ms):", bg=self.CARD, fg=self.FG).grid(
            row=1, column=0, sticky="w", pady=2
        )
        tk.Entry(
            delay_grid, textvariable=self.max_delay_var, width=10, bg=self.BG, fg=self.FG, insertbackground=self.FG
        ).grid(row=1, column=1, sticky="e", padx=(8, 0))

        tk.Label(delay_grid, text="Pos Jitter (± px):", bg=self.CARD, fg=self.FG).grid(
            row=2, column=0, sticky="w", pady=2
        )
        tk.Entry(
            delay_grid, textvariable=self.jitter_var, width=10, bg=self.BG, fg=self.FG, insertbackground=self.FG
        ).grid(row=2, column=1, sticky="e", padx=(8, 0))

        tk.Label(delay_grid, text="Hold (ms, 0=tap):", bg=self.CARD, fg=self.FG).grid(
            row=3, column=0, sticky="w", pady=2
        )
        tk.Entry(
            delay_grid, textvariable=self.hold_duration_var, width=10, bg=self.BG, fg=self.FG, insertbackground=self.FG
        ).grid(row=3, column=1, sticky="e", padx=(8, 0))
        delay_grid.columnconfigure(1, weight=1)

        # Repeat options
        tk.Label(
            right, text="Repeat", font=("Segoe UI", 9, "bold"), bg=self.CARD, fg=self.MUTED
        ).pack(anchor="w", pady=(4, 2))
        tk.Radiobutton(
            right,
            text="Infinite (until stopped)",
            variable=self.repeat_mode_var,
            value="infinite",
            bg=self.CARD,
            fg=self.FG,
            selectcolor=self.BG,
            activebackground=self.CARD,
            activeforeground=self.FG,
        ).pack(anchor="w")
        rep_row = tk.Frame(right, bg=self.CARD)
        rep_row.pack(fill="x", pady=(0, 12))
        tk.Radiobutton(
            rep_row,
            text="Stop after clicks:",
            variable=self.repeat_mode_var,
            value="count",
            bg=self.CARD,
            fg=self.FG,
            selectcolor=self.BG,
            activebackground=self.CARD,
            activeforeground=self.FG,
        ).pack(side="left")
        tk.Entry(
            rep_row, textvariable=self.repeat_count_var, width=7, bg=self.BG, fg=self.FG, insertbackground=self.FG
        ).pack(side="right")

        # Start / Stop buttons
        self.start_btn = tk.Button(
            right,
            text="Start Clicking (F6)",
            command=self.toggle_clicking,
            bg=self.SUCCESS,
            fg="#052e16",
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            pady=8,
            cursor="hand2",
        )
        self.start_btn.pack(fill="x", pady=(4, 6))

        tk.Label(
            right,
            text="Tip: Double-click any recorded row\nto set a custom delay (e.g. 500 or 400-900).\nPress ESC anytime for emergency stop.",
            font=("Segoe UI", 8),
            bg=self.CARD,
            fg=self.MUTED,
            justify="left",
        ).pack(anchor="w", pady=(6, 0))

        # Activity log at bottom
        log_frame = tk.Frame(self.root, bg=self.BG, padx=16, pady=10)
        log_frame.pack(fill="x")

        tk.Label(
            log_frame,
            text="Click Activity Log (shows randomized intervals)",
            font=("Segoe UI", 9, "bold"),
            bg=self.BG,
            fg=self.MUTED,
        ).pack(anchor="w")

        self.log_box = tk.Text(
            log_frame,
            height=6,
            bg="#111114",
            fg="#d4d4d8",
            font=("Consolas", 9),
            relief="flat",
            state="disabled",
        )
        self.log_box.pack(fill="x", pady=(4, 6))

        tk.Label(
            self.root,
            textvariable=self.status_var,
            bg="#09090b",
            fg=self.MUTED,
            anchor="w",
            padx=12,
            pady=5,
            font=("Segoe UI", 9),
        ).pack(fill="x", side="bottom")

        # Refresh tree labels when global min/max changes
        self.min_delay_var.trace_add("write", lambda *_: self._refresh_tree())
        self.max_delay_var.trace_add("write", lambda *_: self._refresh_tree())

    def _make_btn(self, parent: tk.Widget, text: str, cmd, bg: str) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            command=cmd,
            bg=bg,
            fg=self.FG,
            relief="flat",
            padx=8,
            pady=4,
            font=("Segoe UI", 9),
            cursor="hand2",
        )

    def _log(self, message: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log_box.configure(state="normal")
        self.log_box.insert("end", f"[{stamp}] {message}\n")
        # Keep log bounded
        lines = int(self.log_box.index("end-1c").split(".")[0])
        if lines > 200:
            self.log_box.delete("1.0", "50.0")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _get_global_range(self) -> tuple[int, int]:
        try:
            lo = int(self.min_delay_var.get())
            hi = int(self.max_delay_var.get())
        except ValueError:
            return 500, 1200
        if lo > hi:
            lo, hi = hi, lo
        return max(10, lo), max(10, hi)

    def _refresh_tree(self) -> None:
        selected = self.tree.selection()
        selected_idx = self.tree.index(selected[0]) if selected else None

        for item in self.tree.get_children():
            self.tree.delete(item)

        g_min, g_max = self._get_global_range()
        for i, pt in enumerate(self.points, start=1):
            self.tree.insert(
                "",
                "end",
                values=(i, pt.x, pt.y, pt.button, pt.delay_label(g_min, g_max)),
            )

        children = self.tree.get_children()
        if selected_idx is not None and 0 <= selected_idx < len(children):
            self.tree.selection_set(children[selected_idx])

    def _start_cursor_tracker(self) -> None:
        x, y = get_cursor_pos()
        self.cursor_var.set(f"Cursor: ({x}, {y})")
        self.root.after(80, self._start_cursor_tracker)

    def _start_hotkey_listener(self) -> None:
        def poll() -> None:
            prev_f6 = False
            prev_f7 = False
            prev_esc = False
            while not self.hotkey_stop_event.is_set():
                f6 = is_key_down(VK_F6)
                f7 = is_key_down(VK_F7)
                esc = is_key_down(VK_ESCAPE)

                if f6 and not prev_f6:
                    self.root.after(0, self.toggle_clicking)
                if f7 and not prev_f7:
                    self.root.after(0, self.record_current_position)
                if esc and not prev_esc and self.running:
                    self.root.after(0, self.stop_clicking)

                prev_f6, prev_f7, prev_esc = f6, f7, esc
                time.sleep(0.04)

        threading.Thread(target=poll, daemon=True).start()

    def record_current_position(self) -> None:
        x, y = get_cursor_pos()
        pt = ClickPoint(x=x, y=y, button=self.default_btn_var.get())
        self.points.append(pt)
        self._refresh_tree()
        self.status_var.set(f"Recorded position #{len(self.points)} at ({x}, {y})")
        self._log(f"Recorded #{len(self.points)} at ({x}, {y}) [{pt.button}]")

    def record_with_countdown(self) -> None:
        if self.running:
            return
        self._countdown_step(3)

    def _countdown_step(self, remaining: int) -> None:
        if remaining > 0:
            self.status_var.set(f"Move mouse to target... recording in {remaining}s")
            self.root.after(1000, lambda: self._countdown_step(remaining - 1))
        else:
            self.record_current_position()

    def add_manual_point(self) -> None:
        x_str = simpledialog.askstring("Add Point", "Enter X coordinate:", parent=self.root)
        if x_str is None:
            return
        y_str = simpledialog.askstring("Add Point", "Enter Y coordinate:", parent=self.root)
        if y_str is None:
            return
        try:
            x, y = int(x_str), int(y_str)
        except ValueError:
            messagebox.showerror("Invalid Input", "X and Y must be integers.")
            return
        self.points.append(ClickPoint(x=x, y=y, button=self.default_btn_var.get()))
        self._refresh_tree()

    def edit_selected_point(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        idx = self.tree.index(sel[0])
        pt = self.points[idx]

        current_delay = (
            ""
            if pt.min_ms is None
            else (str(pt.min_ms) if pt.min_ms == pt.max_ms else f"{pt.min_ms}-{pt.max_ms}")
        )
        spec = simpledialog.askstring(
            "Edit Point Delay & Button",
            f"Point #{idx + 1} at ({pt.x}, {pt.y})\n"
            "Enter custom delay in ms (e.g. '500' or '400-1000'),\n"
            "or leave blank to use Global random delay:",
            initialvalue=current_delay,
            parent=self.root,
        )
        if spec is None:
            return
        try:
            lo, hi = parse_delay_spec(spec)
        except ValueError as exc:
            messagebox.showerror("Invalid Delay", str(exc))
            return

        btn = simpledialog.askstring(
            "Mouse Button",
            "Button (Left, Right, Middle, Double Left):",
            initialvalue=pt.button,
            parent=self.root,
        )
        if btn and btn.strip().title() in {"Left", "Right", "Middle", "Double Left"}:
            pt.button = btn.strip().title()

        pt.min_ms = lo
        pt.max_ms = hi
        self._refresh_tree()

    def remove_selected_point(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        idx = self.tree.index(sel[0])
        del self.points[idx]
        self._refresh_tree()

    def move_selected(self, direction: int) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        idx = self.tree.index(sel[0])
        new_idx = idx + direction
        if 0 <= new_idx < len(self.points):
            self.points[idx], self.points[new_idx] = self.points[new_idx], self.points[idx]
            self._refresh_tree()
            children = self.tree.get_children()
            self.tree.selection_set(children[new_idx])

    def clear_points(self) -> None:
        if self.running:
            return
        self.points.clear()
        self._refresh_tree()

    def save_preset(self) -> None:
        path = filedialog.asksaveasfilename(
            defaultextension=".json",
            filetypes=[("JSON files", "*.json")],
            title="Save AutoClicker Preset",
        )
        if not path:
            return
        data = {
            "mode": self.mode_var.get(),
            "action": self.action_var.get(),
            "default_button": self.default_btn_var.get(),
            "min_delay_ms": self.min_delay_var.get(),
            "max_delay_ms": self.max_delay_var.get(),
            "hold_duration_ms": self.hold_duration_var.get(),
            "jitter_px": self.jitter_var.get(),
            "repeat_mode": self.repeat_mode_var.get(),
            "repeat_count": self.repeat_count_var.get(),
            "points": [asdict(p) for p in self.points],
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        self.status_var.set(f"Saved preset to {path}")

    def load_preset(self) -> None:
        if self.running:
            return
        path = filedialog.askopenfilename(
            filetypes=[("JSON files", "*.json")],
            title="Load AutoClicker Preset",
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.mode_var.set(data.get("mode", "sequence"))
            self.action_var.set(data.get("action", "click"))
            self.default_btn_var.set(data.get("default_button", "Left"))
            self.min_delay_var.set(str(data.get("min_delay_ms", "500")))
            self.max_delay_var.set(str(data.get("max_delay_ms", "1200")))
            self.hold_duration_var.set(str(data.get("hold_duration_ms", "0")))
            self.jitter_var.set(str(data.get("jitter_px", "0")))
            self.repeat_mode_var.set(data.get("repeat_mode", "infinite"))
            self.repeat_count_var.set(str(data.get("repeat_count", "50")))
            self.points = [ClickPoint(**p) for p in data.get("points", [])]
            self._refresh_tree()
            self._update_start_button_label()
            self.status_var.set(f"Loaded {len(self.points)} positions")
        except Exception as exc:
            messagebox.showerror("Load Failed", str(exc))

    def _update_start_button_label(self) -> None:
        if self.running:
            text = "Stop Holding (F6)" if self.action_var.get() == "hold" else "Stop Clicking (F6)"
            self.start_btn.configure(text=text, bg=self.DANGER, fg="#ffffff")
        else:
            text = "Start Holding (F6)" if self.action_var.get() == "hold" else "Start Clicking (F6)"
            self.start_btn.configure(text=text, bg=self.SUCCESS, fg="#052e16")

    def _release_held_button(self) -> None:
        with self._hold_lock:
            if self._held_button is not None:
                mouse_up(self._held_button)
                self._held_button = None

    def toggle_clicking(self) -> None:
        if self.running:
            self.stop_clicking()
        else:
            self.start_clicking()

    def start_clicking(self) -> None:
        if self.running:
            return
        try:
            g_min = int(self.min_delay_var.get())
            g_max = int(self.max_delay_var.get())
            jitter = max(0, int(self.jitter_var.get()))
            hold_lo, hold_hi = parse_hold_spec(self.hold_duration_var.get())
            max_clicks = (
                None
                if self.repeat_mode_var.get() == "infinite"
                else max(1, int(self.repeat_count_var.get()))
            )
        except ValueError as exc:
            messagebox.showerror(
                "Invalid Settings",
                f"Check your numeric settings (delays, hold ms, jitter, repeat count).\n{exc}",
            )
            return

        if g_min < 10 or g_max < 10:
            messagebox.showerror("Invalid Delay", "Delays must be at least 10 ms.")
            return

        mode = self.mode_var.get()
        action = self.action_var.get()
        points_snapshot = list(self.points)
        if mode == "sequence" and not points_snapshot:
            messagebox.showwarning(
                "No Positions Recorded",
                "Record at least one position (press F7) or switch to 'Current Mouse Cursor' mode.",
            )
            return

        self.running = True
        self.stop_event.clear()
        self.click_count = 0
        self._update_start_button_label()
        if action == "hold":
            self.status_var.set("Holding mouse button... Press F6 or ESC to release")
            self._log("Continuous hold started.")
        else:
            self.status_var.set("Running... Press F6 or ESC to stop")
            self._log("AutoClicker started.")

        default_btn = self.default_btn_var.get()
        self.worker_thread = threading.Thread(
            target=self._click_loop,
            args=(
                mode,
                action,
                points_snapshot,
                g_min,
                g_max,
                hold_lo,
                hold_hi,
                jitter,
                max_clicks,
                default_btn,
            ),
            daemon=True,
        )
        self.worker_thread.start()

    def stop_clicking(self) -> None:
        if not self.running:
            return
        self.stop_event.set()
        self.running = False
        self._release_held_button()
        self._update_start_button_label()
        if self.action_var.get() == "hold":
            self.status_var.set("Released hold")
            self._log("Continuous hold released.")
        else:
            self.status_var.set(f"Stopped after {self.click_count} clicks")
            self._log(f"AutoClicker stopped (total clicks: {self.click_count}).")

    def _resolve_target(
        self,
        mode: str,
        points: list[ClickPoint],
        idx: int,
        jitter: int,
        default_btn: str,
    ) -> tuple[int, int, str, ClickPoint | None, bool]:
        """Return (x, y, button, point_or_none, should_move)."""
        dx = random.randint(-jitter, jitter) if jitter > 0 else 0
        dy = random.randint(-jitter, jitter) if jitter > 0 else 0
        if mode == "sequence":
            pt = points[idx % len(points)]
            return pt.x + dx, pt.y + dy, pt.button, pt, True
        cx, cy = get_cursor_pos()
        return cx + dx, cy + dy, default_btn, None, jitter > 0

    def _click_loop(
        self,
        mode: str,
        action: str,
        points: list[ClickPoint],
        g_min: int,
        g_max: int,
        hold_lo: int,
        hold_hi: int,
        jitter: int,
        max_clicks: int | None,
        default_btn: str,
    ) -> None:
        try:
            if action == "hold":
                tx, ty, btn, _pt, should_move = self._resolve_target(
                    mode, points, 0, jitter, default_btn
                )
                with self._hold_lock:
                    self._held_button = btn
                    mouse_down(tx if should_move else None, ty if should_move else None, btn)
                self.root.after(
                    0,
                    lambda x=tx, y=ty, b=btn: self._log(
                        f"Holding [{b}] at ({x}, {y}) — press F6 or ESC to release"
                    ),
                )
                self.stop_event.wait()
                return

            idx = 0
            while not self.stop_event.is_set():
                if max_clicks is not None and self.click_count >= max_clicks:
                    self.root.after(0, self.stop_clicking)
                    break

                tx, ty, btn, pt, should_move = self._resolve_target(
                    mode, points, idx, jitter, default_btn
                )
                if mode == "sequence":
                    idx += 1

                hold_ms = compute_hold_ms(hold_lo, hold_hi)
                if hold_ms > 0:
                    with self._hold_lock:
                        self._held_button = btn
                        mouse_down(tx if should_move else None, ty if should_move else None, btn)
                    interrupted = self.stop_event.wait(hold_ms / 1000.0)
                    self._release_held_button()
                    if interrupted:
                        break
                else:
                    click_at(tx if should_move else None, ty if should_move else None, btn)

                delay_ms = compute_random_delay_ms(g_min, g_max, pt)
                self.click_count += 1
                count = self.click_count
                hold_info = f" (held {hold_ms} ms)" if hold_ms > 0 else ""
                self.root.after(
                    0,
                    lambda c=count, x=tx, y=ty, b=btn, h=hold_info, d=delay_ms: self._log(
                        f"Click #{c} at ({x}, {y}) [{b}]{h} — waiting {d} ms"
                    ),
                )

                # Wait in small chunks so stop_event responds immediately
                if self.stop_event.wait(delay_ms / 1000.0):
                    break
        finally:
            self._release_held_button()

    def _on_close(self) -> None:
        self.stop_event.set()
        self.hotkey_stop_event.set()
        self._release_held_button()
        self.root.destroy()


def main() -> None:
    enable_dpi_awareness()
    root = tk.Tk()
    AutoClickerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()

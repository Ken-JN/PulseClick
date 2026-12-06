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
    VK_CODES,
    VK_ESCAPE,
    VK_F6,
    VK_F7,
    VK_F8,
    click_at,
    enable_dpi_awareness,
    get_cursor_pos,
    is_key_down,
    key_down,
    key_up,
    mouse_down,
    mouse_up,
    move_cursor_human,
    normalize_key_name,
    poll_pressed_keys,
    press_key,
)


@dataclass
class ClickPoint:
    """A recorded mouse or keyboard action step with optional delay and hold overrides."""

    x: int = 0
    y: int = 0
    button: str = "Left"
    min_ms: int | None = None
    max_ms: int | None = None
    kind: str = "mouse"
    hold_min_ms: int | None = None
    hold_max_ms: int | None = None

    def target_label(self) -> str:
        if self.kind == "key":
            return "Keyboard"
        return f"({self.x}, {self.y})"

    def action_label(self) -> str:
        if self.kind == "key":
            return f"Key: {self.button}"
        return self.button

    def hold_label(self, global_lo: int, global_hi: int) -> str:
        if self.hold_min_ms is not None and self.hold_max_ms is not None:
            if self.hold_max_ms <= 0:
                return "Tap" if self.kind == "key" else "0 ms (Tap)"
            if self.hold_min_ms == self.hold_max_ms:
                return f"{self.hold_min_ms} ms"
            return f"{self.hold_min_ms}–{self.hold_max_ms} ms"
        if self.kind == "key":
            return "Tap"
        if global_hi <= 0:
            return "Global (Tap)"
        if global_lo == global_hi:
            return f"Global ({global_lo} ms)"
        return f"Global ({global_lo}–{global_hi})"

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
    """Tkinter GUI for recording mouse & keyboard sequences with randomized timing."""

    BG = "#0f1117"
    CARD = "#181b22"
    INPUT_BG = "#11141a"
    FG = "#f4f4f5"
    MUTED = "#9ca3af"
    ACCENT = "#3b82f6"
    BTN_SEC = "#272c38"
    SUCCESS = "#10b981"
    DANGER = "#ef4444"
    BORDER = "#262b36"

    TARGET_LABELS = {
        "Sequence (Recorded)": "sequence",
        "Current Cursor": "cursor",
    }
    ACTION_LABELS = {
        "Click / Sequence": "click",
        "Hold Continuously": "hold",
    }
    REPEAT_LABELS = {
        "Infinite": "infinite",
        "Fixed Count": "count",
    }

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("PulseClick — Mouse & Keyboard Automation")
        self.root.geometry("860x700")
        self.root.minsize(760, 620)
        self.root.configure(bg=self.BG)

        self.points: list[ClickPoint] = []
        self.running = False
        self.recording_keys = False
        self.stop_event = threading.Event()
        self.worker_thread: threading.Thread | None = None
        self.hotkey_stop_event = threading.Event()
        self.click_count = 0
        self._held_button: str | None = None
        self._held_key: str | None = None
        self._hold_lock = threading.Lock()

        # Tk variables
        self.mode_var = tk.StringVar(value="sequence")
        self.action_var = tk.StringVar(value="click")
        self.target_label_var = tk.StringVar(value="Sequence (Recorded)")
        self.action_label_var = tk.StringVar(value="Click / Sequence")
        self.repeat_label_var = tk.StringVar(value="Infinite")
        self.default_btn_var = tk.StringVar(value="Left")
        self.min_delay_var = tk.StringVar(value="500")
        self.max_delay_var = tk.StringVar(value="1200")
        self.hold_duration_var = tk.StringVar(value="0")
        self.jitter_var = tk.StringVar(value="0")
        self.human_move_var = tk.BooleanVar(value=True)
        self.repeat_mode_var = tk.StringVar(value="infinite")
        self.repeat_count_var = tk.StringVar(value="50")
        self.cursor_var = tk.StringVar(value="Cursor: (0, 0)")
        self.status_var = tk.StringVar(
            value="Ready  •  F7: Record Mouse   F8: Record Keys   F6: Start/Stop"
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
            background=self.INPUT_BG,
            foreground=self.FG,
            fieldbackground=self.INPUT_BG,
            borderwidth=0,
            rowheight=28,
            font=("Segoe UI", 9),
        )
        style.configure(
            "Treeview.Heading",
            background="#222631",
            foreground=self.MUTED,
            relief="flat",
            padding=(0, 5),
            font=("Segoe UI", 9, "bold"),
        )
        style.map("Treeview", background=[("selected", "#2563eb")])
        style.configure(
            "TCombobox",
            fieldbackground=self.INPUT_BG,
            background=self.BTN_SEC,
            foreground=self.FG,
            arrowcolor=self.FG,
            borderwidth=0,
        )

    def _build_ui(self) -> None:
        # Header
        header = tk.Frame(self.root, bg=self.BG, padx=18, pady=12)
        header.pack(fill="x")

        title_wrap = tk.Frame(header, bg=self.BG)
        title_wrap.pack(side="left")
        tk.Label(
            title_wrap,
            text="PulseClick",
            font=("Segoe UI", 16, "bold"),
            bg=self.BG,
            fg=self.FG,
        ).pack(side="left")
        tk.Label(
            title_wrap,
            text="  •  Mouse & Keyboard Automation",
            font=("Segoe UI", 10),
            bg=self.BG,
            fg=self.MUTED,
        ).pack(side="left", pady=(3, 0))

        header_right = tk.Frame(header, bg=self.BG)
        header_right.pack(side="right")
        self._make_btn(header_right, "Load", self.load_preset, self.BTN_SEC).pack(
            side="left", padx=(0, 6)
        )
        self._make_btn(header_right, "Save", self.save_preset, self.BTN_SEC).pack(
            side="left", padx=(0, 10)
        )
        tk.Label(
            header_right,
            textvariable=self.cursor_var,
            font=("Consolas", 9, "bold"),
            bg=self.CARD,
            fg="#60a5fa",
            padx=10,
            pady=5,
            highlightbackground=self.BORDER,
            highlightthickness=1,
        ).pack(side="left")

        # Main container
        main = tk.Frame(self.root, bg=self.BG, padx=18)
        main.pack(fill="both", expand=True)

        # Left column: Sequence
        left = tk.Frame(
            main,
            bg=self.CARD,
            padx=14,
            pady=12,
            highlightbackground=self.BORDER,
            highlightthickness=1,
        )
        left.pack(side="left", fill="both", expand=True, padx=(0, 12))

        top_left = tk.Frame(left, bg=self.CARD)
        top_left.pack(fill="x", pady=(0, 10))
        tk.Label(
            top_left,
            text="Sequence",
            font=("Segoe UI", 11, "bold"),
            bg=self.CARD,
            fg=self.FG,
        ).pack(side="left")
        tk.Label(
            top_left,
            text="F7: Mouse  •  F8: Keys  •  Double-click to edit",
            font=("Segoe UI", 8),
            bg=self.CARD,
            fg=self.MUTED,
        ).pack(side="right")

        rec_bar = tk.Frame(left, bg=self.CARD)
        rec_bar.pack(fill="x", pady=(0, 10))
        self._make_btn(
            rec_bar, "● Rec Mouse (3s)", self.record_with_countdown, self.ACCENT
        ).pack(side="left", padx=(0, 6))
        self.rec_keys_btn = self._make_btn(
            rec_bar, "● Rec Keys (F8)", self.toggle_key_recording, self.BTN_SEC
        )
        self.rec_keys_btn.pack(side="left", padx=(0, 10))
        self._make_btn(rec_bar, "+ Mouse", self.add_manual_point, self.BTN_SEC).pack(
            side="left", padx=(0, 6)
        )
        self._make_btn(rec_bar, "+ Key", self.add_manual_key, self.BTN_SEC).pack(
            side="left"
        )

        cols = ("idx", "target", "action", "hold", "delay")
        self.tree = ttk.Treeview(left, columns=cols, show="headings", selectmode="browse")
        self.tree.heading("idx", text="#")
        self.tree.heading("target", text="Target")
        self.tree.heading("action", text="Action")
        self.tree.heading("hold", text="Hold")
        self.tree.heading("delay", text="Delay")

        self.tree.column("idx", width=34, anchor="center")
        self.tree.column("target", width=95, anchor="center")
        self.tree.column("action", width=95, anchor="center")
        self.tree.column("hold", width=85, anchor="center")
        self.tree.column("delay", width=110, anchor="center")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda _e: self.edit_selected_point())
        self.tree.bind("<Delete>", lambda _e: self.remove_selected_point())

        seq_footer = tk.Frame(left, bg=self.CARD, pady=8)
        seq_footer.pack(fill="x")
        self._make_btn(seq_footer, "Edit", self.edit_selected_point, self.BTN_SEC).pack(
            side="left", padx=(0, 6)
        )
        self._make_btn(seq_footer, "▲", lambda: self.move_selected(-1), self.BTN_SEC).pack(
            side="left", padx=(0, 4)
        )
        self._make_btn(seq_footer, "▼", lambda: self.move_selected(1), self.BTN_SEC).pack(
            side="left"
        )
        self._make_btn(seq_footer, "Clear All", self.clear_points, self.BTN_SEC).pack(
            side="right", padx=(6, 0)
        )
        self._make_btn(seq_footer, "Delete", self.remove_selected_point, self.BTN_SEC).pack(
            side="right"
        )

        # Right column: Controls
        right = tk.Frame(
            main,
            bg=self.CARD,
            padx=14,
            pady=12,
            width=305,
            highlightbackground=self.BORDER,
            highlightthickness=1,
        )
        right.pack(side="right", fill="y")
        right.pack_propagate(False)

        tk.Label(
            right,
            text="Controls",
            font=("Segoe UI", 11, "bold"),
            bg=self.CARD,
            fg=self.FG,
        ).pack(anchor="w", pady=(0, 10))

        # Section 1: Mode & Button
        mode_grid = tk.Frame(right, bg=self.CARD)
        mode_grid.pack(fill="x", pady=(0, 10))
        mode_grid.columnconfigure(1, weight=1)

        tk.Label(mode_grid, text="Target", bg=self.CARD, fg=self.MUTED).grid(
            row=0, column=0, sticky="w", pady=4
        )
        target_cb = ttk.Combobox(
            mode_grid,
            textvariable=self.target_label_var,
            values=list(self.TARGET_LABELS.keys()),
            state="readonly",
            width=19,
        )
        target_cb.grid(row=0, column=1, sticky="e", pady=4)
        target_cb.bind("<<ComboboxSelected>>", self._on_mode_dropdown_change)

        tk.Label(mode_grid, text="Action", bg=self.CARD, fg=self.MUTED).grid(
            row=1, column=0, sticky="w", pady=4
        )
        action_cb = ttk.Combobox(
            mode_grid,
            textvariable=self.action_label_var,
            values=list(self.ACTION_LABELS.keys()),
            state="readonly",
            width=19,
        )
        action_cb.grid(row=1, column=1, sticky="e", pady=4)
        action_cb.bind("<<ComboboxSelected>>", self._on_action_dropdown_change)

        tk.Label(mode_grid, text="Button", bg=self.CARD, fg=self.MUTED).grid(
            row=2, column=0, sticky="w", pady=4
        )
        ttk.Combobox(
            mode_grid,
            textvariable=self.default_btn_var,
            values=("Left", "Right", "Middle", "Double Left"),
            state="readonly",
            width=19,
        ).grid(row=2, column=1, sticky="e", pady=4)

        tk.Frame(right, bg=self.BORDER, height=1).pack(fill="x", pady=8)

        # Section 2: Timing
        tk.Label(
            right, text="Timing (ms)", font=("Segoe UI", 9, "bold"), bg=self.CARD, fg=self.MUTED
        ).pack(anchor="w", pady=(0, 6))

        timing_grid = tk.Frame(right, bg=self.CARD)
        timing_grid.pack(fill="x", pady=(0, 8))
        timing_grid.columnconfigure(1, weight=1)

        tk.Label(timing_grid, text="Delay Min / Max", bg=self.CARD, fg=self.FG).grid(
            row=0, column=0, sticky="w", pady=4
        )
        delay_pair = tk.Frame(timing_grid, bg=self.CARD)
        delay_pair.grid(row=0, column=1, sticky="e", pady=4)
        self._make_entry(delay_pair, self.min_delay_var, width=6).pack(side="left")
        tk.Label(delay_pair, text=" – ", bg=self.CARD, fg=self.MUTED).pack(side="left")
        self._make_entry(delay_pair, self.max_delay_var, width=6).pack(side="left")

        tk.Label(timing_grid, text="Hold (0 = tap)", bg=self.CARD, fg=self.FG).grid(
            row=1, column=0, sticky="w", pady=4
        )
        self._make_entry(timing_grid, self.hold_duration_var, width=15).grid(
            row=1, column=1, sticky="e", pady=4
        )

        tk.Label(timing_grid, text="Jitter (± px)", bg=self.CARD, fg=self.FG).grid(
            row=2, column=0, sticky="w", pady=4
        )
        self._make_entry(timing_grid, self.jitter_var, width=15).grid(
            row=2, column=1, sticky="e", pady=4
        )

        tk.Checkbutton(
            timing_grid,
            text="Natural Human Mouse Move",
            variable=self.human_move_var,
            bg=self.CARD,
            fg=self.FG,
            selectcolor=self.INPUT_BG,
            activebackground=self.CARD,
            activeforeground=self.FG,
            font=("Segoe UI", 9),
        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))

        tk.Frame(right, bg=self.BORDER, height=1).pack(fill="x", pady=8)

        # Section 3: Repeat
        rep_grid = tk.Frame(right, bg=self.CARD)
        rep_grid.pack(fill="x", pady=(0, 14))
        rep_grid.columnconfigure(1, weight=1)

        tk.Label(rep_grid, text="Repeat", bg=self.CARD, fg=self.MUTED).grid(
            row=0, column=0, sticky="w", pady=4
        )
        rep_right = tk.Frame(rep_grid, bg=self.CARD)
        rep_right.grid(row=0, column=1, sticky="e", pady=4)
        rep_cb = ttk.Combobox(
            rep_right,
            textvariable=self.repeat_label_var,
            values=list(self.REPEAT_LABELS.keys()),
            state="readonly",
            width=11,
        )
        rep_cb.pack(side="left")
        rep_cb.bind("<<ComboboxSelected>>", self._on_repeat_dropdown_change)
        self.repeat_entry = self._make_entry(rep_right, self.repeat_count_var, width=5)
        self.repeat_entry.pack(side="left", padx=(6, 0))
        self._sync_repeat_entry_state()

        # Primary Start/Stop CTA
        self.start_btn = tk.Button(
            right,
            text="▶  Start (F6)",
            command=self.toggle_clicking,
            bg=self.SUCCESS,
            fg="#052e16",
            font=("Segoe UI", 11, "bold"),
            relief="flat",
            pady=10,
            cursor="hand2",
        )
        self.start_btn.pack(fill="x", pady=(6, 8))

        tk.Label(
            right,
            text="Emergency Stop: Press ESC anytime",
            font=("Segoe UI", 8),
            bg=self.CARD,
            fg=self.MUTED,
        ).pack(anchor="center")

        # Activity log at bottom
        log_frame = tk.Frame(self.root, bg=self.BG, padx=18, pady=10)
        log_frame.pack(fill="x")

        log_hdr = tk.Frame(log_frame, bg=self.BG)
        log_hdr.pack(fill="x")
        tk.Label(
            log_hdr,
            text="Activity Log",
            font=("Segoe UI", 9, "bold"),
            bg=self.BG,
            fg=self.MUTED,
        ).pack(side="left")
        clear_log_btn = tk.Label(
            log_hdr,
            text="Clear Log",
            font=("Segoe UI", 8),
            bg=self.BG,
            fg=self.MUTED,
            cursor="hand2",
        )
        clear_log_btn.pack(side="right")
        clear_log_btn.bind("<Button-1>", lambda _e: self._clear_log())

        self.log_box = tk.Text(
            log_frame,
            height=4,
            bg=self.INPUT_BG,
            fg="#d4d4d8",
            font=("Consolas", 9),
            relief="flat",
            highlightbackground=self.BORDER,
            highlightthickness=1,
            state="disabled",
        )
        self.log_box.pack(fill="x", pady=(4, 2))

        tk.Label(
            self.root,
            textvariable=self.status_var,
            bg="#090b0f",
            fg=self.MUTED,
            anchor="w",
            padx=14,
            pady=6,
            font=("Segoe UI", 9),
        ).pack(fill="x", side="bottom")

        # Refresh tree labels when global min/max/hold changes
        self.min_delay_var.trace_add("write", lambda *_: self._refresh_tree())
        self.max_delay_var.trace_add("write", lambda *_: self._refresh_tree())
        self.hold_duration_var.trace_add("write", lambda *_: self._refresh_tree())

    def _make_entry(self, parent: tk.Widget, var: tk.StringVar, width: int) -> tk.Entry:
        return tk.Entry(
            parent,
            textvariable=var,
            width=width,
            bg=self.INPUT_BG,
            fg=self.FG,
            insertbackground=self.FG,
            relief="flat",
            highlightbackground=self.BORDER,
            highlightthickness=1,
            justify="center",
        )

    def _on_mode_dropdown_change(self, _e=None) -> None:
        self.mode_var.set(self.TARGET_LABELS[self.target_label_var.get()])

    def _on_action_dropdown_change(self, _e=None) -> None:
        self.action_var.set(self.ACTION_LABELS[self.action_label_var.get()])
        self._update_start_button_label()

    def _on_repeat_dropdown_change(self, _e=None) -> None:
        self.repeat_mode_var.set(self.REPEAT_LABELS[self.repeat_label_var.get()])
        self._sync_repeat_entry_state()

    def _sync_repeat_entry_state(self) -> None:
        state = "normal" if self.repeat_mode_var.get() == "count" else "disabled"
        self.repeat_entry.configure(state=state)

    def _clear_log(self) -> None:
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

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

    def _get_global_hold_range(self) -> tuple[int, int]:
        try:
            return parse_hold_spec(self.hold_duration_var.get())
        except ValueError:
            return 0, 0

    def _refresh_tree(self) -> None:
        selected = self.tree.selection()
        selected_idx = self.tree.index(selected[0]) if selected else None

        for item in self.tree.get_children():
            self.tree.delete(item)

        g_min, g_max = self._get_global_range()
        h_lo, h_hi = self._get_global_hold_range()
        for i, pt in enumerate(self.points, start=1):
            self.tree.insert(
                "",
                "end",
                values=(
                    i,
                    pt.target_label(),
                    pt.action_label(),
                    pt.hold_label(h_lo, h_hi),
                    pt.delay_label(g_min, g_max),
                ),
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
            prev_f8 = False
            prev_esc = False
            down_times: dict[int, tuple[str, float]] = {}
            excluded = {VK_F6, VK_F7, VK_F8, VK_ESCAPE}

            while not self.hotkey_stop_event.is_set():
                f6 = is_key_down(VK_F6)
                f7 = is_key_down(VK_F7)
                f8 = is_key_down(VK_F8)
                esc = is_key_down(VK_ESCAPE)

                if f6 and not prev_f6:
                    self.root.after(0, self.toggle_clicking)
                if f7 and not prev_f7:
                    self.root.after(0, self.record_current_position)
                if f8 and not prev_f8:
                    self.root.after(0, self.toggle_key_recording)
                if esc and not prev_esc:
                    if self.running:
                        self.root.after(0, self.stop_clicking)
                    elif self.recording_keys:
                        self.root.after(0, self.stop_key_recording)

                if self.recording_keys and not self.running:
                    now = time.monotonic()
                    pressed = poll_pressed_keys(excluded)
                    for vk, name in pressed.items():
                        if vk not in down_times:
                            down_times[vk] = (name, now)
                    released = [vk for vk in down_times if vk not in pressed]
                    for vk in released:
                        name, t0 = down_times.pop(vk)
                        held_ms = int((now - t0) * 1000)
                        self.root.after(
                            0,
                            lambda n=name, h=held_ms: self.record_keyboard_action(n, h),
                        )
                else:
                    down_times.clear()

                prev_f6, prev_f7, prev_f8, prev_esc = f6, f7, f8, esc
                time.sleep(0.02 if self.recording_keys else 0.04)

        threading.Thread(target=poll, daemon=True).start()

    def toggle_key_recording(self) -> None:
        if self.running:
            return
        if self.recording_keys:
            self.stop_key_recording()
        else:
            self.recording_keys = True
            self.rec_keys_btn.configure(text="■ Stop Keys (F8)", bg=self.DANGER)
            self.status_var.set("Recording keys... Press any keys (hold >=250ms = key hold). F8/ESC to stop")
            self._log("Keyboard recording started (press F8 or ESC to stop).")

    def stop_key_recording(self) -> None:
        if not self.recording_keys:
            return
        self.recording_keys = False
        self.rec_keys_btn.configure(text="● Rec Keys (F8)", bg=self.BTN_SEC)
        self.status_var.set(f"Keyboard recording stopped ({len(self.points)} steps total)")
        self._log("Keyboard recording stopped.")

    def record_keyboard_action(self, key_name: str, held_ms: int) -> None:
        hold_val = held_ms if held_ms >= 250 else 0
        pt = ClickPoint(
            kind="key",
            button=key_name,
            hold_min_ms=hold_val,
            hold_max_ms=hold_val,
        )
        self.points.append(pt)
        self._refresh_tree()
        kind_desc = f"hold {hold_val} ms" if hold_val > 0 else "tap"
        self.status_var.set(f"Recorded #{len(self.points)}: Key [{key_name}] ({kind_desc})")
        self._log(f"Recorded #{len(self.points)} Key [{key_name}] ({kind_desc})")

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

    def add_manual_key(self) -> None:
        dlg = tk.Toplevel(self.root)
        dlg.title("Add Keyboard Action")
        dlg.configure(bg=self.CARD)
        dlg.resizable(False, False)
        dlg.transient(self.root)
        dlg.grab_set()

        tk.Label(dlg, text="Key:", bg=self.CARD, fg=self.FG).grid(
            row=0, column=0, sticky="w", padx=12, pady=(12, 4)
        )
        key_var = tk.StringVar(value="Tab")
        key_box = ttk.Combobox(dlg, textvariable=key_var, values=list(VK_CODES.keys()), width=18)
        key_box.grid(row=0, column=1, padx=12, pady=(12, 4))

        tk.Label(dlg, text="Hold (ms, 0=tap):", bg=self.CARD, fg=self.FG).grid(
            row=1, column=0, sticky="w", padx=12, pady=4
        )
        hold_var = tk.StringVar(value="0")
        tk.Entry(dlg, textvariable=hold_var, width=21, bg=self.BG, fg=self.FG, insertbackground=self.FG).grid(
            row=1, column=1, padx=12, pady=4
        )

        tk.Label(dlg, text="Delay (ms, blank=Global):", bg=self.CARD, fg=self.FG).grid(
            row=2, column=0, sticky="w", padx=12, pady=4
        )
        delay_var = tk.StringVar(value="")
        tk.Entry(dlg, textvariable=delay_var, width=21, bg=self.BG, fg=self.FG, insertbackground=self.FG).grid(
            row=2, column=1, padx=12, pady=4
        )

        def on_ok() -> None:
            try:
                canon_key = normalize_key_name(key_var.get())
                h_lo, h_hi = parse_hold_spec(hold_var.get())
                d_lo, d_hi = parse_delay_spec(delay_var.get())
            except ValueError as exc:
                messagebox.showerror("Invalid Input", str(exc), parent=dlg)
                return
            self.points.append(
                ClickPoint(
                    kind="key",
                    button=canon_key,
                    min_ms=d_lo,
                    max_ms=d_hi,
                    hold_min_ms=h_lo,
                    hold_max_ms=h_hi,
                )
            )
            self._refresh_tree()
            dlg.destroy()

        btn_frame = tk.Frame(dlg, bg=self.CARD)
        btn_frame.grid(row=3, column=0, columnspan=2, pady=12)
        self._make_btn(btn_frame, "Add Key", on_ok, self.ACCENT).pack(side="left", padx=6)
        self._make_btn(btn_frame, "Cancel", dlg.destroy, "#52525b").pack(side="left", padx=6)

    def edit_selected_point(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        idx = self.tree.index(sel[0])
        pt = self.points[idx]

        dlg = tk.Toplevel(self.root)
        dlg.title(f"Edit Step #{idx + 1}")
        dlg.configure(bg=self.CARD)
        dlg.resizable(False, False)
        dlg.transient(self.root)
        dlg.grab_set()

        current_delay = (
            ""
            if pt.min_ms is None
            else (str(pt.min_ms) if pt.min_ms == pt.max_ms else f"{pt.min_ms}-{pt.max_ms}")
        )
        if pt.hold_min_ms is None or pt.hold_max_ms is None:
            current_hold = "0" if pt.kind == "key" else ""
        elif pt.hold_min_ms == pt.hold_max_ms:
            current_hold = str(pt.hold_min_ms)
        else:
            current_hold = f"{pt.hold_min_ms}-{pt.hold_max_ms}"

        action_label = "Key:" if pt.kind == "key" else "Button:"
        tk.Label(dlg, text=action_label, bg=self.CARD, fg=self.FG).grid(
            row=0, column=0, sticky="w", padx=12, pady=(12, 4)
        )
        act_var = tk.StringVar(value=pt.button)
        choices = list(VK_CODES.keys()) if pt.kind == "key" else ["Left", "Right", "Middle", "Double Left"]
        ttk.Combobox(
            dlg,
            textvariable=act_var,
            values=choices,
            state="normal" if pt.kind == "key" else "readonly",
            width=18,
        ).grid(row=0, column=1, padx=12, pady=(12, 4))

        hold_prompt = "Hold (ms, 0=tap):" if pt.kind == "key" else "Hold (ms, blank=Global):"
        tk.Label(dlg, text=hold_prompt, bg=self.CARD, fg=self.FG).grid(
            row=1, column=0, sticky="w", padx=12, pady=4
        )
        hold_var = tk.StringVar(value=current_hold)
        tk.Entry(dlg, textvariable=hold_var, width=21, bg=self.BG, fg=self.FG, insertbackground=self.FG).grid(
            row=1, column=1, padx=12, pady=4
        )

        tk.Label(dlg, text="Delay (ms, blank=Global):", bg=self.CARD, fg=self.FG).grid(
            row=2, column=0, sticky="w", padx=12, pady=4
        )
        delay_var = tk.StringVar(value=current_delay)
        tk.Entry(dlg, textvariable=delay_var, width=21, bg=self.BG, fg=self.FG, insertbackground=self.FG).grid(
            row=2, column=1, padx=12, pady=4
        )

        def on_save() -> None:
            try:
                d_lo, d_hi = parse_delay_spec(delay_var.get())
                raw_hold = hold_var.get().strip()
                if pt.kind == "mouse" and not raw_hold:
                    h_lo, h_hi = None, None
                else:
                    h_lo, h_hi = parse_hold_spec(raw_hold)
                new_btn = (
                    normalize_key_name(act_var.get())
                    if pt.kind == "key"
                    else act_var.get().strip().title()
                )
            except ValueError as exc:
                messagebox.showerror("Invalid Input", str(exc), parent=dlg)
                return

            pt.button = new_btn
            pt.min_ms = d_lo
            pt.max_ms = d_hi
            pt.hold_min_ms = h_lo
            pt.hold_max_ms = h_hi
            self._refresh_tree()
            dlg.destroy()

        btn_frame = tk.Frame(dlg, bg=self.CARD)
        btn_frame.grid(row=3, column=0, columnspan=2, pady=12)
        self._make_btn(btn_frame, "Save", on_save, self.ACCENT).pack(side="left", padx=6)
        self._make_btn(btn_frame, "Cancel", dlg.destroy, "#52525b").pack(side="left", padx=6)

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
            "human_move": self.human_move_var.get(),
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
            self.human_move_var.set(bool(data.get("human_move", True)))
            self.repeat_mode_var.set(data.get("repeat_mode", "infinite"))
            self.repeat_count_var.set(str(data.get("repeat_count", "50")))
            self.points = [ClickPoint(**p) for p in data.get("points", [])]

            inv_target = {v: k for k, v in self.TARGET_LABELS.items()}
            inv_action = {v: k for k, v in self.ACTION_LABELS.items()}
            inv_repeat = {v: k for k, v in self.REPEAT_LABELS.items()}
            self.target_label_var.set(inv_target.get(self.mode_var.get(), "Sequence (Recorded)"))
            self.action_label_var.set(inv_action.get(self.action_var.get(), "Click / Sequence"))
            self.repeat_label_var.set(inv_repeat.get(self.repeat_mode_var.get(), "Infinite"))
            self._sync_repeat_entry_state()

            self._refresh_tree()
            self._update_start_button_label()
            self.status_var.set(f"Loaded {len(self.points)} steps")
        except Exception as exc:
            messagebox.showerror("Load Failed", str(exc))

    def _update_start_button_label(self) -> None:
        if self.running:
            text = "■  Stop Holding (F6)" if self.action_var.get() == "hold" else "■  Stop (F6)"
            self.start_btn.configure(text=text, bg=self.DANGER, fg="#ffffff")
        else:
            text = "▶  Start Holding (F6)" if self.action_var.get() == "hold" else "▶  Start (F6)"
            self.start_btn.configure(text=text, bg=self.SUCCESS, fg="#052e16")

    def _release_held_inputs(self) -> None:
        with self._hold_lock:
            if self._held_button is not None:
                mouse_up(self._held_button)
                self._held_button = None
            if self._held_key is not None:
                key_up(self._held_key)
                self._held_key = None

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

        if self.recording_keys:
            self.stop_key_recording()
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
        human_move = self.human_move_var.get()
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
                human_move,
            ),
            daemon=True,
        )
        self.worker_thread.start()

    def stop_clicking(self) -> None:
        if not self.running:
            return
        self.stop_event.set()
        self.running = False
        self._release_held_inputs()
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

    def _move_before_action(
        self, tx: int, ty: int, should_move: bool, human_move: bool
    ) -> tuple[bool, int | None, int | None]:
        """Move cursor to (tx, ty) naturally or instantly. Returns (ok, pass_x, pass_y)."""
        if not should_move:
            return True, None, None
        if human_move:
            ok = move_cursor_human(tx, ty, stop_event=self.stop_event)
            return ok, None, None
        return True, tx, ty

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
        human_move: bool,
    ) -> None:
        try:
            if action == "hold":
                tx, ty, btn, _pt, should_move = self._resolve_target(
                    mode, points, 0, jitter, default_btn
                )
                ok, px, py = self._move_before_action(tx, ty, should_move, human_move)
                if not ok:
                    return
                with self._hold_lock:
                    self._held_button = btn
                    mouse_down(px, py, btn)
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

                if mode == "sequence":
                    pt = points[idx % len(points)]
                    idx += 1
                    if pt.kind == "key":
                        k_lo = pt.hold_min_ms or 0
                        k_hi = pt.hold_max_ms or 0
                        hold_ms = compute_hold_ms(k_lo, k_hi)
                        if hold_ms > 0:
                            with self._hold_lock:
                                self._held_key = pt.button
                                key_down(pt.button)
                            interrupted = self.stop_event.wait(hold_ms / 1000.0)
                            self._release_held_inputs()
                            if interrupted:
                                break
                        else:
                            press_key(pt.button)

                        delay_ms = compute_random_delay_ms(g_min, g_max, pt)
                        self.click_count += 1
                        count = self.click_count
                        hold_info = f" (held {hold_ms} ms)" if hold_ms > 0 else ""
                        self.root.after(
                            0,
                            lambda c=count, k=pt.button, h=hold_info, d=delay_ms: self._log(
                                f"Step #{c} Key [{k}]{h} — waiting {d} ms"
                            ),
                        )
                        if self.stop_event.wait(delay_ms / 1000.0):
                            break
                        continue

                    dx = random.randint(-jitter, jitter) if jitter > 0 else 0
                    dy = random.randint(-jitter, jitter) if jitter > 0 else 0
                    tx, ty, btn, should_move = pt.x + dx, pt.y + dy, pt.button, True
                else:
                    tx, ty, btn, pt, should_move = self._resolve_target(
                        mode, points, idx, jitter, default_btn
                    )

                if pt is not None and pt.hold_min_ms is not None and pt.hold_max_ms is not None:
                    hold_ms = compute_hold_ms(pt.hold_min_ms, pt.hold_max_ms)
                else:
                    hold_ms = compute_hold_ms(hold_lo, hold_hi)

                ok, px, py = self._move_before_action(tx, ty, should_move, human_move)
                if not ok:
                    break

                if hold_ms > 0:
                    with self._hold_lock:
                        self._held_button = btn
                        mouse_down(px, py, btn)
                    interrupted = self.stop_event.wait(hold_ms / 1000.0)
                    self._release_held_inputs()
                    if interrupted:
                        break
                else:
                    click_at(px, py, btn)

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
            self._release_held_inputs()

    def _on_close(self) -> None:
        self.stop_event.set()
        self.hotkey_stop_event.set()
        self._release_held_inputs()
        self.root.destroy()


def main() -> None:
    enable_dpi_awareness()
    root = tk.Tk()
    AutoClickerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()


# 'if, if, if', right? If my mum had balls, she would be my dad. So yeah, I mean, it's how it goes in racing. Sometimes it works out for you, sometimes it doesn't."
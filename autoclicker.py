"""PC AutoClicker with mouse position recording and randomized click timing."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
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
    VK_F9,
    VK_F10,
    VK_LBUTTON,
    VK_MBUTTON,
    VK_RBUTTON,
    click_at,
    enable_dpi_awareness,
    get_cursor_pos,
    get_foreground_hwnd,
    get_window_title,
    is_key_down,
    is_window_minimized,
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


class HumanBehaviorEngine:
    """Models natural human motor variance, coordinate drift, fatigue, and micro-breaks."""

    def __init__(self) -> None:
        self.session_start = time.monotonic()
        self.actions_since_break = 0
        self.next_break_at = random.randint(25, 65)
        self.rhythm_drift = 1.0
        self.drift_x = 0.0
        self.drift_y = 0.0

    def fatigue_multiplier(self) -> float:
        """Gradually slows tempo over long sessions using an asymptotic fatigue curve."""
        elapsed_min = (time.monotonic() - self.session_start) / 60.0
        return 1.0 + 0.22 * (1.0 - math.exp(-elapsed_min / 45.0))

    def next_delay_ms(
        self,
        global_min: int,
        global_max: int,
        point: ClickPoint | None,
        human_realism: bool,
    ) -> int:
        if point is not None and point.min_ms is not None and point.max_ms is not None:
            lo, hi = point.min_ms, point.max_ms
        else:
            lo, hi = global_min, global_max
        if lo > hi:
            lo, hi = hi, lo
        lo = max(10, lo)
        hi = max(lo, hi)

        if not human_realism:
            return random.randint(lo, hi)

        # Autocorrelated rhythm drift (human tempo ebbs and flows naturally)
        self.rhythm_drift = max(
            0.82,
            min(1.25, self.rhythm_drift * 0.85 + 0.15 * random.gauss(1.0, 0.08)),
        )
        if lo == hi:
            base = random.gauss(lo, max(4.0, lo * 0.06))
        else:
            mid = lo + (hi - lo) * 0.48
            sigma = (hi - lo) / 4.2
            base = max(lo * 0.85, min(hi * 1.15, random.gauss(mid, sigma)))

        return max(15, int(round(base * self.fatigue_multiplier() * self.rhythm_drift)))

    def tap_duration_ms(self, human_realism: bool, is_key: bool = False) -> int:
        """Return realistic finger contact time in ms for a normal tap."""
        if not human_realism:
            return 0
        if is_key:
            return int(max(35, min(140, random.gauss(78, 18))))
        return int(max(35, min(130, random.gauss(72, 16))))

    def coordinate_offset(self, jitter: int, human_realism: bool) -> tuple[int, int]:
        """Return (dx, dy) pixel offset avoiding single-pixel repetition."""
        if not human_realism:
            if jitter <= 0:
                return 0, 0
            return random.randint(-jitter, jitter), random.randint(-jitter, jitter)

        # Subtle hand drift + Gaussian scatter (even when jitter is 0)
        self.drift_x = max(-2.5, min(2.5, self.drift_x * 0.90 + random.gauss(0.0, 0.45)))
        self.drift_y = max(-2.5, min(2.5, self.drift_y * 0.90 + random.gauss(0.0, 0.45)))
        sigma = max(1.35, jitter / 2.0)
        cap = max(3, jitter + 2) if jitter == 0 else jitter
        dx = int(round(max(-cap, min(cap, self.drift_x + random.gauss(0.0, sigma)))))
        dy = int(round(max(-cap, min(cap, self.drift_y + random.gauss(0.0, sigma)))))
        return dx, dy

    def maybe_micro_break_s(self, human_realism: bool) -> float:
        """Periodically insert a short human pause every ~25-65 actions."""
        if not human_realism:
            return 0.0
        self.actions_since_break += 1
        if self.actions_since_break >= self.next_break_at:
            self.actions_since_break = 0
            self.next_break_at = random.randint(25, 65)
            return random.uniform(1.0, 3.0) * self.fatigue_multiplier()
        return 0.0


class _Tooltip:
    """Lightweight hover tooltip for Tkinter widgets."""

    def __init__(self, widget: tk.Widget, text: str) -> None:
        self.widget = widget
        self.text = text
        self.tip_win: tk.Toplevel | None = None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _show(self, _event=None) -> None:
        if self.tip_win is not None or not self.text:
            return
        x = self.widget.winfo_rootx() + 12
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.tip_win = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        tk.Label(
            tw,
            text=self.text,
            bg="#0b0e14",
            fg="#e2e8f0",
            font=("Segoe UI", 8),
            padx=8,
            pady=4,
            highlightbackground="#334155",
            highlightthickness=1,
        ).pack()

    def _hide(self, _event=None) -> None:
        if self.tip_win is not None:
            self.tip_win.destroy()
            self.tip_win = None


class AutoClickerApp:
    """Tkinter GUI for recording mouse & keyboard sequences with randomized timing."""

    BG = "#0b0e14"
    CARD = "#141923"
    CARD_ALT = "#1a2130"
    INPUT_BG = "#0e131c"
    FG = "#f1f5f9"
    MUTED = "#94a3b8"
    ACCENT = "#3b82f6"
    BTN_SEC = "#1f2737"
    SUCCESS = "#10b981"
    DANGER = "#ef4444"
    WARNING = "#f59e0b"
    BORDER = "#263044"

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
        self.root.geometry("940x740")
        self.root.minsize(840, 680)
        self.root.configure(bg=self.BG)

        self.points: list[ClickPoint] = []
        self.running = False
        self.recording_keys = False
        self.recording_clicks = False
        self.recording_all = False
        self.stop_event = threading.Event()
        self.worker_thread: threading.Thread | None = None
        self.hotkey_stop_event = threading.Event()
        self.click_count = 0
        self._active_step_idx: int | None = None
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
        self.enable_jitter_var = tk.BooleanVar(value=False)
        self.human_move_var = tk.BooleanVar(value=True)
        self.human_realism_var = tk.BooleanVar(value=True)
        self.focus_guard_var = tk.BooleanVar(value=True)
        self.repeat_mode_var = tk.StringVar(value="infinite")
        self.repeat_count_var = tk.StringVar(value="50")
        self.cursor_var = tk.StringVar(value="Cursor: (0, 0)")
        self.state_pill_var = tk.StringVar(value="IDLE")
        self.status_var = tk.StringVar(
            value="Ready  •  F7: Pos   F8: Keys   F9: Clicks   F10: All   F6: Start/Stop"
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
            relief="flat",
            rowheight=28,
            font=("Segoe UI", 9),
        )
        style.configure(
            "Treeview.Heading",
            background=self.CARD_ALT,
            foreground=self.MUTED,
            relief="flat",
            borderwidth=0,
            padding=(0, 6),
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Treeview",
            background=[("selected", "#2563eb")],
            foreground=[("selected", "#ffffff")],
        )
        style.configure(
            "TCombobox",
            fieldbackground=self.INPUT_BG,
            background=self.BTN_SEC,
            foreground=self.FG,
            arrowcolor=self.MUTED,
            borderwidth=0,
            padding=4,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", self.INPUT_BG)],
            foreground=[("readonly", self.FG)],
            selectbackground=[("readonly", self.INPUT_BG)],
            selectforeground=[("readonly", self.FG)],
        )
        style.configure(
            "Dark.Vertical.TScrollbar",
            background=self.BTN_SEC,
            troughcolor=self.INPUT_BG,
            borderwidth=0,
            arrowcolor=self.MUTED,
            relief="flat",
        )
        style.configure(
            "Section.TLabelframe",
            background=self.CARD,
            bordercolor=self.BORDER,
            borderwidth=1,
            relief="solid",
        )
        style.configure(
            "Section.TLabelframe.Label",
            background=self.CARD,
            foreground=self.MUTED,
            font=("Segoe UI", 8, "bold"),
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

        self.state_pill = tk.Label(
            header_right,
            textvariable=self.state_pill_var,
            font=("Consolas", 9, "bold"),
            bg=self.BTN_SEC,
            fg="#cbd5e1",
            padx=12,
            pady=5,
        )
        self.state_pill.pack(side="left", padx=(0, 10))

        load_btn = self._make_btn(header_right, "Load", self.load_preset, self.BTN_SEC)
        load_btn.pack(side="left", padx=(0, 6))
        _Tooltip(load_btn, "Load sequence & settings from JSON")

        save_btn = self._make_btn(header_right, "Save", self.save_preset, self.BTN_SEC)
        save_btn.pack(side="left", padx=(0, 10))
        _Tooltip(save_btn, "Save current sequence & settings to JSON")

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
            text="F7: Pos  •  F8: Keys  •  F9: Clicks  •  F10: All",
            font=("Consolas", 8),
            bg=self.CARD,
            fg=self.MUTED,
        ).pack(side="right")

        rec_bar = tk.Frame(left, bg=self.CARD)
        rec_bar.pack(fill="x", pady=(0, 10))

        pos_btn = self._make_btn(rec_bar, "● Pos (3s)", self.record_with_countdown, self.ACCENT)
        pos_btn.pack(side="left", padx=(0, 4))
        _Tooltip(pos_btn, "Capture cursor position after a 3-second countdown (or press F7)")

        self.rec_all_btn = self._make_btn(
            rec_bar, "● All (F10)", self.toggle_all_recording, self.BTN_SEC
        )
        self.rec_all_btn.pack(side="left", padx=(0, 4))
        _Tooltip(self.rec_all_btn, "Record all mouse clicks & keyboard actions together (F10)")

        self.rec_clicks_btn = self._make_btn(
            rec_bar, "● Clicks (F9)", self.toggle_click_recording, self.BTN_SEC
        )
        self.rec_clicks_btn.pack(side="left", padx=(0, 4))
        _Tooltip(self.rec_clicks_btn, "Record live mouse clicks & holds globally (F9)")

        self.rec_keys_btn = self._make_btn(
            rec_bar, "● Keys (F8)", self.toggle_key_recording, self.BTN_SEC
        )
        self.rec_keys_btn.pack(side="left", padx=(0, 8))
        _Tooltip(self.rec_keys_btn, "Record live keyboard taps & holds globally (F8)")

        add_m_btn = self._make_btn(rec_bar, "+ Mouse", self.add_manual_point, self.BTN_SEC)
        add_m_btn.pack(side="left", padx=(0, 5))
        _Tooltip(add_m_btn, "Manually add X/Y mouse step")

        add_k_btn = self._make_btn(rec_bar, "+ Key", self.add_manual_key, self.BTN_SEC)
        add_k_btn.pack(side="left")
        _Tooltip(add_k_btn, "Manually add keyboard step")

        tree_wrap = tk.Frame(left, bg=self.INPUT_BG, highlightbackground=self.BORDER, highlightthickness=1)
        tree_wrap.pack(fill="both", expand=True)

        cols = ("idx", "target", "action", "hold", "delay")
        self.tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", selectmode="browse")
        self.tree.heading("idx", text="#")
        self.tree.heading("target", text="Target")
        self.tree.heading("action", text="Action")
        self.tree.heading("hold", text="Hold")
        self.tree.heading("delay", text="Delay")

        self.tree.column("idx", width=36, anchor="center", stretch=False)
        self.tree.column("target", width=110, anchor="center")
        self.tree.column("action", width=105, anchor="center")
        self.tree.column("hold", width=95, anchor="center")
        self.tree.column("delay", width=120, anchor="center")

        self.tree.tag_configure("odd", background="#0e131c", foreground=self.FG)
        self.tree.tag_configure("even", background="#131926", foreground=self.FG)
        self.tree.tag_configure("active_step", background="#1e3a5f", foreground="#93c5fd")

        tree_scroll = ttk.Scrollbar(
            tree_wrap, orient="vertical", command=self.tree.yview, style="Dark.Vertical.TScrollbar"
        )
        self.tree.configure(yscrollcommand=tree_scroll.set)
        tree_scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda _e: self.edit_selected_point())
        self.tree.bind("<Delete>", lambda _e: self.remove_selected_point())

        self.empty_label = tk.Label(
            tree_wrap,
            text=(
                "No sequence steps yet\n\n"
                "• Press F7 (or ● Pos) to capture cursor position\n"
                "• Press F9 (or ● Clicks) to record live mouse clicks\n"
                "• Press F8 (or ● Keys) to record keyboard actions\n"
                "• Or use + Mouse / + Key above"
            ),
            bg=self.INPUT_BG,
            fg=self.MUTED,
            font=("Segoe UI", 9),
            justify="center",
        )
        self.empty_label.place(relx=0.5, rely=0.52, anchor="center")

        seq_footer = tk.Frame(left, bg=self.CARD, pady=8)
        seq_footer.pack(fill="x")

        edit_btn = self._make_btn(seq_footer, "✎ Edit", self.edit_selected_point, self.BTN_SEC)
        edit_btn.pack(side="left", padx=(0, 6))
        _Tooltip(edit_btn, "Edit selected step (or double-click row)")

        up_btn = self._make_btn(seq_footer, "▲", lambda: self.move_selected(-1), self.BTN_SEC)
        up_btn.pack(side="left", padx=(0, 4))
        _Tooltip(up_btn, "Move selected step up")

        dn_btn = self._make_btn(seq_footer, "▼", lambda: self.move_selected(1), self.BTN_SEC)
        dn_btn.pack(side="left")
        _Tooltip(dn_btn, "Move selected step down")

        clr_btn = self._make_btn(seq_footer, "Clear All", self.clear_points, self.BTN_SEC)
        clr_btn.pack(side="right", padx=(6, 0))
        _Tooltip(clr_btn, "Remove all steps (asks confirmation)")

        del_btn = self._make_btn(seq_footer, "✕ Delete", self.remove_selected_point, self.BTN_SEC)
        del_btn.pack(side="right")
        _Tooltip(del_btn, "Delete selected step (Del)")

        # Right column: Controls
        right = tk.Frame(
            main,
            bg=self.CARD,
            padx=14,
            pady=12,
            width=335,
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
        ).pack(anchor="w", pady=(0, 8))

        # Bottom-anchored CTA so expand/collapse never shifts Start button
        cta_frame = tk.Frame(right, bg=self.CARD)
        cta_frame.pack(side="bottom", fill="x", pady=(8, 0))

        self.start_btn = tk.Button(
            cta_frame,
            text="▶  Start (F6)",
            command=self.toggle_clicking,
            bg=self.SUCCESS,
            fg="#052e16",
            font=("Segoe UI", 11, "bold"),
            relief="flat",
            pady=10,
            cursor="hand2",
        )
        self.start_btn.pack(fill="x", pady=(0, 8))

        tk.Label(
            cta_frame,
            text="ESC = Emergency Stop",
            font=("Consolas", 8, "bold"),
            bg="#1f1720",
            fg="#fca5a5",
            pady=4,
        ).pack(fill="x")

        # Section 1: Target, Action & Repeat
        mode_sec = ttk.LabelFrame(right, text=" TARGET & MODE ", style="Section.TLabelframe", padding=(10, 6))
        mode_sec.pack(fill="x", pady=(0, 8))
        mode_sec.columnconfigure(1, weight=1)

        tk.Label(mode_sec, text="Target", bg=self.CARD, fg=self.MUTED).grid(
            row=0, column=0, sticky="w", pady=3
        )
        target_cb = ttk.Combobox(
            mode_sec,
            textvariable=self.target_label_var,
            values=list(self.TARGET_LABELS.keys()),
            state="readonly",
            width=20,
        )
        target_cb.grid(row=0, column=1, sticky="e", pady=3)
        target_cb.bind("<<ComboboxSelected>>", self._on_mode_dropdown_change)

        tk.Label(mode_sec, text="Action", bg=self.CARD, fg=self.MUTED).grid(
            row=1, column=0, sticky="w", pady=3
        )
        action_cb = ttk.Combobox(
            mode_sec,
            textvariable=self.action_label_var,
            values=list(self.ACTION_LABELS.keys()),
            state="readonly",
            width=20,
        )
        action_cb.grid(row=1, column=1, sticky="e", pady=3)
        action_cb.bind("<<ComboboxSelected>>", self._on_action_dropdown_change)

        tk.Label(mode_sec, text="Button", bg=self.CARD, fg=self.MUTED).grid(
            row=2, column=0, sticky="w", pady=3
        )
        ttk.Combobox(
            mode_sec,
            textvariable=self.default_btn_var,
            values=("Left", "Right", "Middle", "Double Left"),
            state="readonly",
            width=20,
        ).grid(row=2, column=1, sticky="e", pady=3)

        tk.Label(mode_sec, text="Repeat", bg=self.CARD, fg=self.MUTED).grid(
            row=3, column=0, sticky="w", pady=3
        )
        rep_right = tk.Frame(mode_sec, bg=self.CARD)
        rep_right.grid(row=3, column=1, sticky="e", pady=3)
        rep_cb = ttk.Combobox(
            rep_right,
            textvariable=self.repeat_label_var,
            values=list(self.REPEAT_LABELS.keys()),
            state="readonly",
            width=12,
        )
        rep_cb.pack(side="left")
        rep_cb.bind("<<ComboboxSelected>>", self._on_repeat_dropdown_change)
        self.repeat_entry = self._make_entry(rep_right, self.repeat_count_var, width=5)
        self.repeat_entry.pack(side="left", padx=(6, 0))
        self._sync_repeat_entry_state()

        # Section 2: Timing & Humanization
        timing_sec = ttk.LabelFrame(right, text=" TIMING & HUMANIZATION ", style="Section.TLabelframe", padding=(10, 6))
        timing_sec.pack(fill="x", pady=(0, 6))
        timing_sec.columnconfigure(1, weight=1)

        self.delay_lbl = tk.Label(timing_sec, text="Delay (ms)", bg=self.CARD, fg=self.FG)
        self.delay_lbl.grid(row=0, column=0, sticky="w", pady=3)
        self._make_entry(timing_sec, self.min_delay_var, width=15).grid(
            row=0, column=1, sticky="e", pady=3
        )

        tk.Label(timing_sec, text="Hold (0 = tap)", bg=self.CARD, fg=self.FG).grid(
            row=1, column=0, sticky="w", pady=3
        )
        self._make_entry(timing_sec, self.hold_duration_var, width=15).grid(
            row=1, column=1, sticky="e", pady=3
        )

        tk.Checkbutton(
            timing_sec,
            text="Enable Jitter & Humanization",
            variable=self.enable_jitter_var,
            command=self._toggle_advanced_panel,
            bg=self.CARD,
            fg="#60a5fa",
            selectcolor=self.INPUT_BG,
            activebackground=self.CARD,
            activeforeground="#60a5fa",
            font=("Segoe UI", 9, "bold"),
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 2))

        self.advanced_frame = tk.Frame(timing_sec, bg=self.CARD)
        self.advanced_frame.columnconfigure(1, weight=1)

        tk.Label(self.advanced_frame, text="Delay Max (ms)", bg=self.CARD, fg=self.FG).grid(
            row=0, column=0, sticky="w", pady=3
        )
        self._make_entry(self.advanced_frame, self.max_delay_var, width=15).grid(
            row=0, column=1, sticky="e", pady=3
        )

        tk.Label(self.advanced_frame, text="Pixel Jitter (± px)", bg=self.CARD, fg=self.FG).grid(
            row=1, column=0, sticky="w", pady=3
        )
        self._make_entry(self.advanced_frame, self.jitter_var, width=15).grid(
            row=1, column=1, sticky="e", pady=3
        )

        tk.Checkbutton(
            self.advanced_frame,
            text="Natural Human Mouse Move",
            variable=self.human_move_var,
            bg=self.CARD,
            fg=self.FG,
            selectcolor=self.INPUT_BG,
            activebackground=self.CARD,
            activeforeground=self.FG,
            font=("Segoe UI", 9),
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))

        tk.Checkbutton(
            self.advanced_frame,
            text="Human Realism (Tap, Fatigue, Breaks)",
            variable=self.human_realism_var,
            bg=self.CARD,
            fg=self.FG,
            selectcolor=self.INPUT_BG,
            activebackground=self.CARD,
            activeforeground=self.FG,
            font=("Segoe UI", 9),
        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(2, 0))

        tk.Checkbutton(
            self.advanced_frame,
            text="Pause When Window Unfocused",
            variable=self.focus_guard_var,
            bg=self.CARD,
            fg=self.FG,
            selectcolor=self.INPUT_BG,
            activebackground=self.CARD,
            activeforeground=self.FG,
            font=("Segoe UI", 9),
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(2, 0))

        self._toggle_advanced_panel()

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
            fg="#cbd5e1",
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
            bg="#07090d",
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

    def _set_state_pill(self, text: str, bg: str, fg: str) -> None:
        self.state_pill_var.set(text)
        self.state_pill.configure(bg=bg, fg=fg)

    def _toggle_advanced_panel(self) -> None:
        if self.enable_jitter_var.get():
            self.delay_lbl.configure(text="Delay Min (ms)")
            self.advanced_frame.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(2, 0))
        else:
            self.delay_lbl.configure(text="Delay (ms)")
            self.advanced_frame.grid_forget()
        self._refresh_tree()

    def _sync_repeat_entry_state(self) -> None:
        if self.repeat_mode_var.get() == "count":
            self.repeat_entry.configure(state="normal", disabledbackground="#0b0e14")
        else:
            self.repeat_entry.configure(state="disabled", disabledbackground="#0b0e14", disabledforeground="#475569")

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
            hi = int(self.max_delay_var.get()) if self.enable_jitter_var.get() else lo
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

        if not self.points:
            self.empty_label.place(relx=0.5, rely=0.52, anchor="center")
        else:
            self.empty_label.place_forget()

        g_min, g_max = self._get_global_range()
        h_lo, h_hi = self._get_global_hold_range()
        for i, pt in enumerate(self.points, start=1):
            row_idx = i - 1
            if self._active_step_idx is not None and row_idx == self._active_step_idx:
                tag = "active_step"
            else:
                tag = "odd" if row_idx % 2 == 0 else "even"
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
                tags=(tag,),
            )

        children = self.tree.get_children()
        if selected_idx is not None and 0 <= selected_idx < len(children):
            self.tree.selection_set(children[selected_idx])

    def _highlight_active_step(self, step_idx: int | None) -> None:
        self._active_step_idx = step_idx
        children = self.tree.get_children()
        for row_idx, item in enumerate(children):
            if step_idx is not None and row_idx == step_idx:
                self.tree.item(item, tags=("active_step",))
                self.tree.see(item)
            else:
                self.tree.item(item, tags=("odd" if row_idx % 2 == 0 else "even",))

    def _start_cursor_tracker(self) -> None:
        x, y = get_cursor_pos()
        self.cursor_var.set(f"Cursor: ({x}, {y})")
        self.root.after(80, self._start_cursor_tracker)

    def _is_point_in_stop_rec_btn(self, x: int, y: int) -> bool:
        for btn in (self.rec_clicks_btn, self.rec_all_btn):
            try:
                bx = btn.winfo_rootx()
                by = btn.winfo_rooty()
                bw = btn.winfo_width()
                bh = btn.winfo_height()
                if bx <= x <= bx + bw and by <= y <= by + bh:
                    return True
            except Exception:
                pass
        return False

    def _start_hotkey_listener(self) -> None:
        def poll() -> None:
            prev_f6 = False
            prev_f7 = False
            prev_f8 = False
            prev_f9 = False
            prev_f10 = False
            prev_esc = False
            down_times: dict[int, tuple[str, float]] = {}
            mouse_down_info: dict[str, tuple[int, int, float]] = {}
            excluded = {VK_F6, VK_F7, VK_F8, VK_F9, VK_F10, VK_ESCAPE}
            mouse_btns = (
                (VK_LBUTTON, "Left"),
                (VK_RBUTTON, "Right"),
                (VK_MBUTTON, "Middle"),
            )

            while not self.hotkey_stop_event.is_set():
                f6 = is_key_down(VK_F6)
                f7 = is_key_down(VK_F7)
                f8 = is_key_down(VK_F8)
                f9 = is_key_down(VK_F9)
                f10 = is_key_down(VK_F10)
                esc = is_key_down(VK_ESCAPE)

                if f6 and not prev_f6:
                    self.root.after(0, self.toggle_clicking)
                if f7 and not prev_f7:
                    self.root.after(0, self.record_current_position)
                if f8 and not prev_f8:
                    self.root.after(0, self.toggle_key_recording)
                if f9 and not prev_f9:
                    self.root.after(0, self.toggle_click_recording)
                if f10 and not prev_f10:
                    self.root.after(0, self.toggle_all_recording)
                if esc and not prev_esc:
                    if self.running:
                        self.root.after(0, self.stop_clicking)
                    elif self.recording_all:
                        self.root.after(0, self.stop_all_recording)
                    elif self.recording_keys:
                        self.root.after(0, self.stop_key_recording)
                    elif self.recording_clicks:
                        self.root.after(0, self.stop_click_recording)

                rec_keys_active = (self.recording_keys or self.recording_all) and not self.running
                if rec_keys_active:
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

                rec_clicks_active = (self.recording_clicks or self.recording_all) and not self.running
                if rec_clicks_active:
                    now = time.monotonic()
                    for vk, btn_name in mouse_btns:
                        down = is_key_down(vk)
                        if down and btn_name not in mouse_down_info:
                            mx, my = get_cursor_pos()
                            if not self._is_point_in_stop_rec_btn(mx, my):
                                mouse_down_info[btn_name] = (mx, my, now)
                        elif not down and btn_name in mouse_down_info:
                            mx, my, t0 = mouse_down_info.pop(btn_name)
                            held_ms = int((now - t0) * 1000)
                            self.root.after(
                                0,
                                lambda x=mx, y=my, b=btn_name, h=held_ms: self.record_mouse_click_action(
                                    x, y, b, h
                                ),
                            )
                else:
                    mouse_down_info.clear()

                prev_f6, prev_f7, prev_f8, prev_f9, prev_f10, prev_esc = (
                    f6,
                    f7,
                    f8,
                    f9,
                    f10,
                    esc,
                )
                any_rec = self.recording_keys or self.recording_clicks or self.recording_all
                time.sleep(0.02 if any_rec else 0.04)

        threading.Thread(target=poll, daemon=True).start()

    def toggle_all_recording(self) -> None:
        if self.running:
            return
        if self.recording_all:
            self.stop_all_recording()
        else:
            if self.recording_keys:
                self.stop_key_recording()
            if self.recording_clicks:
                self.stop_click_recording()
            self.recording_all = True
            self.rec_all_btn.configure(text="■ Stop All (F10)", bg=self.DANGER)
            self._set_state_pill("RECORDING ALL (F10)", "#7f1d1d", "#fca5a5")
            self.status_var.set("Recording all clicks & keys... (hold >=250ms = hold). F10/ESC to stop")
            self._log("Full recording (clicks + keys) started (press F10 or ESC to stop).")

    def stop_all_recording(self) -> None:
        if not self.recording_all:
            return
        self.recording_all = False
        self.rec_all_btn.configure(text="● All (F10)", bg=self.BTN_SEC)
        self._set_state_pill("IDLE", self.BTN_SEC, "#cbd5e1")
        self.status_var.set(f"Full recording stopped ({len(self.points)} steps total)")
        self._log("Full recording stopped.")

    def toggle_click_recording(self) -> None:
        if self.running:
            return
        if self.recording_clicks:
            self.stop_click_recording()
        else:
            if self.recording_all:
                self.stop_all_recording()
            if self.recording_keys:
                self.stop_key_recording()
            self.recording_clicks = True
            self.rec_clicks_btn.configure(text="■ Stop Clicks (F9)", bg=self.DANGER)
            self._set_state_pill("RECORDING CLICKS (F9)", "#7f1d1d", "#fca5a5")
            self.status_var.set("Recording mouse clicks... Click anywhere (hold >=250ms = hold). F9/ESC to stop")
            self._log("Mouse click recording started (press F9 or ESC to stop).")

    def stop_click_recording(self) -> None:
        if not self.recording_clicks:
            return
        self.recording_clicks = False
        self.rec_clicks_btn.configure(text="● Clicks (F9)", bg=self.BTN_SEC)
        self._set_state_pill("IDLE", self.BTN_SEC, "#cbd5e1")
        self.status_var.set(f"Mouse click recording stopped ({len(self.points)} steps total)")
        self._log("Mouse click recording stopped.")

    def record_mouse_click_action(self, x: int, y: int, button: str, held_ms: int) -> None:
        hold_val = held_ms if held_ms >= 250 else None
        pt = ClickPoint(
            x=x,
            y=y,
            button=button,
            kind="mouse",
            hold_min_ms=hold_val,
            hold_max_ms=hold_val,
        )
        self.points.append(pt)
        self._refresh_tree()
        kind_desc = f"hold {hold_val} ms" if hold_val else "click"
        self.status_var.set(f"Recorded #{len(self.points)}: [{button}] at ({x}, {y}) ({kind_desc})")
        self._log(f"Recorded #{len(self.points)} [{button}] at ({x}, {y}) ({kind_desc})")

    def toggle_key_recording(self) -> None:
        if self.running:
            return
        if self.recording_keys:
            self.stop_key_recording()
        else:
            if self.recording_all:
                self.stop_all_recording()
            if self.recording_clicks:
                self.stop_click_recording()
            self.recording_keys = True
            self.rec_keys_btn.configure(text="■ Stop Keys (F8)", bg=self.DANGER)
            self._set_state_pill("RECORDING KEYS (F8)", "#7f1d1d", "#fca5a5")
            self.status_var.set("Recording keys... Press any keys (hold >=250ms = key hold). F8/ESC to stop")
            self._log("Keyboard recording started (press F8 or ESC to stop).")

    def stop_key_recording(self) -> None:
        if not self.recording_keys:
            return
        self.recording_keys = False
        self.rec_keys_btn.configure(text="● Keys (F8)", bg=self.BTN_SEC)
        self._set_state_pill("IDLE", self.BTN_SEC, "#cbd5e1")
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

        row_offset = 1
        x_var = tk.StringVar(value=str(pt.x))
        y_var = tk.StringVar(value=str(pt.y))
        if pt.kind == "mouse":
            tk.Label(dlg, text="Position (X, Y):", bg=self.CARD, fg=self.FG).grid(
                row=1, column=0, sticky="w", padx=12, pady=4
            )
            pos_frame = tk.Frame(dlg, bg=self.CARD)
            pos_frame.grid(row=1, column=1, sticky="w", padx=12, pady=4)
            tk.Entry(
                pos_frame, textvariable=x_var, width=6, bg=self.BG, fg=self.FG, insertbackground=self.FG
            ).pack(side="left")
            tk.Label(pos_frame, text=",", bg=self.CARD, fg=self.MUTED).pack(side="left", padx=3)
            tk.Entry(
                pos_frame, textvariable=y_var, width=6, bg=self.BG, fg=self.FG, insertbackground=self.FG
            ).pack(side="left")

            pick_btn = self._make_btn(pos_frame, "Pick 3s", None, self.BTN_SEC)
            pick_btn.pack(side="left", padx=(6, 0))

            def _pick_step(rem: int) -> None:
                if not dlg.winfo_exists():
                    return
                if rem > 0:
                    pick_btn.configure(text=f"{rem}s...", state="disabled")
                    dlg.after(1000, lambda: _pick_step(rem - 1))
                else:
                    nx, ny = get_cursor_pos()
                    x_var.set(str(nx))
                    y_var.set(str(ny))
                    pick_btn.configure(text="Pick 3s", state="normal")

            pick_btn.configure(command=lambda: _pick_step(3))
            row_offset = 2

        hold_prompt = "Hold (ms, 0=tap):" if pt.kind == "key" else "Hold (ms, blank=Global):"
        tk.Label(dlg, text=hold_prompt, bg=self.CARD, fg=self.FG).grid(
            row=row_offset, column=0, sticky="w", padx=12, pady=4
        )
        hold_var = tk.StringVar(value=current_hold)
        tk.Entry(dlg, textvariable=hold_var, width=21, bg=self.BG, fg=self.FG, insertbackground=self.FG).grid(
            row=row_offset, column=1, padx=12, pady=4
        )

        tk.Label(dlg, text="Delay (ms, blank=Global):", bg=self.CARD, fg=self.FG).grid(
            row=row_offset + 1, column=0, sticky="w", padx=12, pady=4
        )
        delay_var = tk.StringVar(value=current_delay)
        tk.Entry(dlg, textvariable=delay_var, width=21, bg=self.BG, fg=self.FG, insertbackground=self.FG).grid(
            row=row_offset + 1, column=1, padx=12, pady=4
        )

        def on_save() -> None:
            try:
                if pt.kind == "mouse":
                    new_x = int(x_var.get().strip())
                    new_y = int(y_var.get().strip())
                else:
                    new_x, new_y = pt.x, pt.y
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

            pt.x = new_x
            pt.y = new_y
            pt.button = new_btn
            pt.min_ms = d_lo
            pt.max_ms = d_hi
            pt.hold_min_ms = h_lo
            pt.hold_max_ms = h_hi
            self._refresh_tree()
            dlg.destroy()

        btn_frame = tk.Frame(dlg, bg=self.CARD)
        btn_frame.grid(row=row_offset + 2, column=0, columnspan=2, pady=12)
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
        if self.running or not self.points:
            return
        if not messagebox.askyesno(
            "Clear Sequence",
            f"Remove all {len(self.points)} recorded steps?",
            parent=self.root,
        ):
            return
        self.points.clear()
        self._active_step_idx = None
        self._refresh_tree()
        self.status_var.set("Sequence cleared")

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
            "enable_jitter": self.enable_jitter_var.get(),
            "human_move": self.human_move_var.get(),
            "human_realism": self.human_realism_var.get(),
            "focus_guard": self.focus_guard_var.get(),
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
            self.enable_jitter_var.set(bool(data.get("enable_jitter", False)))
            self.human_move_var.set(bool(data.get("human_move", True)))
            self.human_realism_var.set(bool(data.get("human_realism", True)))
            self.focus_guard_var.set(bool(data.get("focus_guard", True)))
            self._toggle_advanced_panel()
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
        enable_jitter = self.enable_jitter_var.get()
        try:
            g_min = int(self.min_delay_var.get())
            g_max = int(self.max_delay_var.get()) if enable_jitter else g_min
            jitter = max(0, int(self.jitter_var.get())) if enable_jitter else 0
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

        if self.recording_all:
            self.stop_all_recording()
        if self.recording_keys:
            self.stop_key_recording()
        if self.recording_clicks:
            self.stop_click_recording()
        self.running = True
        self.stop_event.clear()
        self.click_count = 0
        self._update_start_button_label()
        self._set_state_pill("RUNNING", "#064e3b", "#34d399")
        if action == "hold":
            self.status_var.set("Holding mouse button... Press F6 or ESC to release")
            self._log("Continuous hold started.")
        else:
            self.status_var.set("Running... Press F6 or ESC to stop")
            self._log("AutoClicker started.")

        default_btn = self.default_btn_var.get()
        human_move = enable_jitter and self.human_move_var.get()
        human_realism = enable_jitter and self.human_realism_var.get()
        focus_guard = enable_jitter and self.focus_guard_var.get()
        own_title = self.root.title()
        fg = get_foreground_hwnd()
        target_hwnd = fg if (fg and get_window_title(fg) != own_title) else None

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
                human_realism,
                focus_guard,
                target_hwnd,
                own_title,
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
        self._highlight_active_step(None)
        self._update_start_button_label()
        self._set_state_pill("IDLE", self.BTN_SEC, "#cbd5e1")
        if self.action_var.get() == "hold":
            self.status_var.set("Released hold")
            self._log("Continuous hold released.")
        else:
            self.status_var.set(f"Stopped after {self.click_count} clicks")
            self._log(f"AutoClicker stopped (total clicks: {self.click_count}).")

    def _wait_for_target_focus(
        self,
        focus_guard: bool,
        target_hwnd: int | None,
        own_title: str,
    ) -> tuple[bool, int | None]:
        """Pause while target window is unfocused or minimized. Returns (ok, target_hwnd)."""
        if not focus_guard:
            return True, target_hwnd

        logged_wait = False
        while not self.stop_event.is_set():
            fg = get_foreground_hwnd()
            if target_hwnd is None:
                if fg and get_window_title(fg) != own_title and not is_window_minimized(fg):
                    target_hwnd = fg
                    if logged_wait:
                        self.root.after(
                            0,
                            lambda: (
                                self._set_state_pill("RUNNING", "#064e3b", "#34d399"),
                                self._log("Target window focused — resuming."),
                            ),
                        )
                    return True, target_hwnd
                if not logged_wait:
                    logged_wait = True
                    self.root.after(
                        0,
                        lambda: (
                            self._set_state_pill("PAUSED (Unfocused)", "#451a03", "#fbbf24"),
                            self._log("Waiting for target window focus..."),
                        ),
                    )
            else:
                if fg == target_hwnd and not is_window_minimized(target_hwnd):
                    if logged_wait:
                        self.root.after(
                            0,
                            lambda: (
                                self._set_state_pill("RUNNING", "#064e3b", "#34d399"),
                                self._log("Target window refocused — resuming."),
                            ),
                        )
                    return True, target_hwnd
                if not logged_wait:
                    logged_wait = True
                    self.root.after(
                        0,
                        lambda: (
                            self._set_state_pill("PAUSED (Unfocused)", "#451a03", "#fbbf24"),
                            self._log("Paused — target window unfocused or minimized."),
                        ),
                    )

            if self.stop_event.wait(0.25):
                return False, target_hwnd
        return False, target_hwnd

    def _resolve_target(
        self,
        mode: str,
        points: list[ClickPoint],
        idx: int,
        jitter: int,
        default_btn: str,
        behavior: HumanBehaviorEngine,
        human_realism: bool,
    ) -> tuple[int, int, str, ClickPoint | None, bool]:
        """Return (x, y, button, point_or_none, should_move)."""
        dx, dy = behavior.coordinate_offset(jitter, human_realism)
        if mode == "sequence":
            pt = points[idx % len(points)]
            return pt.x + dx, pt.y + dy, pt.button, pt, True
        cx, cy = get_cursor_pos()
        return cx + dx, cy + dy, default_btn, None, (dx != 0 or dy != 0)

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
        human_realism: bool,
        focus_guard: bool,
        target_hwnd: int | None,
        own_title: str,
    ) -> None:
        behavior = HumanBehaviorEngine()
        try:
            if action == "hold":
                ok, target_hwnd = self._wait_for_target_focus(
                    focus_guard, target_hwnd, own_title
                )
                if not ok:
                    return
                tx, ty, btn, _pt, should_move = self._resolve_target(
                    mode, points, 0, jitter, default_btn, behavior, human_realism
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

                ok, target_hwnd = self._wait_for_target_focus(
                    focus_guard, target_hwnd, own_title
                )
                if not ok:
                    break

                if mode == "sequence":
                    step_idx = idx % len(points)
                    pt = points[step_idx]
                    idx += 1
                    self.root.after(0, lambda s=step_idx: self._highlight_active_step(s))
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
                            tap_ms = behavior.tap_duration_ms(human_realism, is_key=True)
                            press_key(pt.button, tap_ms=tap_ms, stop_event=self.stop_event)

                        delay_ms = behavior.next_delay_ms(g_min, g_max, pt, human_realism)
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
                        brk = behavior.maybe_micro_break_s(human_realism)
                        if brk > 0:
                            self.root.after(
                                0, lambda b=brk: self._log(f"Natural micro-break ({b:.1f}s)")
                            )
                            if self.stop_event.wait(brk):
                                break
                        continue

                    dx, dy = behavior.coordinate_offset(jitter, human_realism)
                    tx, ty, btn, should_move = pt.x + dx, pt.y + dy, pt.button, True
                else:
                    tx, ty, btn, pt, should_move = self._resolve_target(
                        mode, points, idx, jitter, default_btn, behavior, human_realism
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
                    tap_ms = behavior.tap_duration_ms(human_realism, is_key=False)
                    click_at(px, py, btn, tap_ms=tap_ms, stop_event=self.stop_event)

                delay_ms = behavior.next_delay_ms(g_min, g_max, pt, human_realism)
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

                brk = behavior.maybe_micro_break_s(human_realism)
                if brk > 0:
                    self.root.after(
                        0, lambda b=brk: self._log(f"Natural micro-break ({b:.1f}s)")
                    )
                    if self.stop_event.wait(brk):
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


# 'if, if, if', right? So yeah, I mean, it's how it goes in coding. Sometimes it works out for you, sometimes it doesn't."
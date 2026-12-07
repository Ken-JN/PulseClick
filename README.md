# PulseClick

A lightweight Windows desktop mouse & keyboard automation utility built with Python, Tkinter, and the Win32 API (`SendInput`).

## Features

- **Mouse & Keyboard Sequence Recording:**
  - **Position Recording (`F7` / `● Pos (3s)`):** Capture cursor coordinates via hotkey, 3-second countdown, or manual `+ Mouse` entry.
  - **Live Mouse Click Recording (`F9` / `● Rec Clicks (F9)`):** Record `Left`, `Right`, and `Middle` clicks anywhere on screen; holds `>= 250 ms` are automatically saved as timed holds.
  - **Live Keyboard Recording (`F8` / `● Rec Keys (F8)`):** Record key taps and key holds (`>= 250 ms`), or add keys manually with `+ Key`.
  - **Per-Step Customization:** Double-click any row (or click **Edit**) to customize the button/key, hold duration, and delay.
- **Click & Hold Modes:**
  - **Click / Sequence:** Execute recorded mouse/keyboard steps or repeat at the current cursor with instant taps or timed holds (`500` or `300-700 ms`).
  - **Hold Continuously:** Hold the selected mouse button down until stopped.
- **Optional Jitter & Humanization (`Enable Jitter & Humanization`):**
  - **Randomized Delay & Pixel Jitter:** Configurable `Min`–`Max` delay and `± px` coordinate scatter.
  - **Natural Human Mouse Move:** Smooth cubic Bézier cursor paths with minimum-jerk acceleration/deceleration.
  - **Human Realism:** Realistic tap contact durations, Gaussian timing variance, slow coordinate drift, long-session fatigue curve, and periodic micro-breaks.
  - **Focus Guard:** Automatically pauses automation when the target window loses focus or is minimized, and resumes when refocused.
- **Global Hotkeys:**
  - `F6`: Start / Stop automation
  - `F7`: Record current cursor position
  - `F8`: Toggle live keyboard recording
  - `F9`: Toggle live mouse click recording
  - `ESC`: Emergency stop (stops playback or active recording)
- **Presets & DPI Awareness:** Save/load `.json` presets and accurately target scaled Windows displays.

## Requirements

- Windows OS
- Python 3.10+ (uses Python standard library only: `tkinter`, `ctypes`, `threading`, `json`, `math`, `random`)

## Usage

Run directly with Python:

```bash
python autoclicker.py
```

Or double-click `launch_autoclicker.bat`.

## Privacy & Security

PulseClick runs **100% locally** on your machine. It makes no network connections, collects no telemetry, and stores nothing outside the `.json` preset files you explicitly save.

## Legal Disclaimer & Responsible Use

PulseClick is provided strictly for legitimate personal productivity, accessibility, software/UI testing, and educational automation.

- **Third-Party Terms:** You are solely responsible for ensuring your use of this software complies with all applicable laws and the Terms of Service (ToS), EULAs, and acceptable-use policies of any third-party applications, websites, or online services. Do not use this tool to violate platform rules or gain unfair advantages.
- **No Warranty & Limitation of Liability:** In accordance with the MIT License, this software is provided **"AS IS"**, without warranty of any kind. The authors and contributors shall not be liable for any damages, account suspensions/bans, data loss, or unintended system actions resulting from the use or misuse of this software.

## License

Licensed under the [MIT License](LICENSE). Replace `<Your Name>` in `LICENSE` with your name or GitHub handle before publishing.

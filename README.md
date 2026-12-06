# PulseClick

A lightweight Windows desktop AutoClicker & Mouse Hold utility built with Python, Tkinter, and Win32 API (`SendInput`).

## Features

- **Mouse Position Recording:** Record click coordinates with `F7`, a 3-second countdown, or manual X/Y entry.
- **Click & Hold Modes:**
  - **Click (Tap / Timed Hold):** Perform instant taps (`0 ms`) or hold the mouse button for a fixed (`500`) or randomized (`300-700`) duration per click.
  - **Hold Continuously:** Press and hold the selected mouse button continuously until stopped.
- **Randomization & Jitter:** Configurable min/max delay between clicks (global or per-point) and optional pixel position jitter (`± px`).
- **Mouse Buttons:** Supports `Left`, `Right`, `Middle`, and `Double Left`.
- **Global Hotkeys:**
  - `F6`: Start / Stop clicking or holding
  - `F7`: Record current cursor position
  - `ESC`: Emergency stop
- **Presets:** Save and load configurations and recorded positions as `.json` files.
- **DPI-Aware:** Supports scaled Windows displays accurately.

## Requirements

- Windows OS
- Python 3.10+ (uses standard library only: `tkinter`, `ctypes`, `threading`, `json`)

## Usage

Run directly with Python:

```bash
python autoclicker.py
```

Or double-click `launch_autoclicker.bat`.

## Disclaimer

This software is provided for automation, testing, accessibility, and productivity purposes. You are solely responsible for ensuring your use complies with the Terms of Service and rules of any third-party software, websites, or games.

## License

Licensed under the [MIT License](LICENSE).

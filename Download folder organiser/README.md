# DropSort — Smart Cross-Platform Folder Organiser

**100% Free & Open Source (MIT)** • **macOS, Windows & Linux** • **Latest-First Feed**

DropSort automatically watches your `Downloads`, `Desktop`, `Documents`, and custom folders in real time, routes files into clean subfolders, separates **Screenshots** from **Images**, classifies **PDFs by their actual content**, and keeps your **newest organized files at the top** in a bright, OS-adaptive desktop & system tray app.

---

## Key Features

- **Latest Always Shows First:** SQLite-backed **Latest** view orders newly organized files at the top across all watched folders, with 1-click **Open**, **Show in folder**, **Undo**, and inline **Move to…** category correction.
- **Multi-Folder Monitoring:** Watch `Downloads`, `Desktop`, `Documents`, `Pictures`, or any custom folder simultaneously from a single workspace—each folder organizes cleanly into subfolders inside itself.
- **Safe Presets for Desktop & Documents:** Optional **Safe mode** leaves personal scripts, code, and notes untouched on `Desktop` and `Documents` while still sorting `Screenshots`, `Images`, `PDFs`, `Music`, `Videos`, and `Tools & Installers`.
- **Screenshot vs. Image Detection:** Separates screenshots from photos using macOS Spotlight metadata (`kMDItemIsScreenCapture`), cross-platform capture filename patterns (macOS, Windows Snipping Tool, Linux Flameshot/Spectacle/GNOME), and embedded PNG/EXIF software tags.
- **Hybrid Content-Aware PDF Sorting:**
  - Extracts text with `pypdf` (plus optional open-source **Tesseract OCR** fallback for scanned PDFs) and routes PDFs into `PDFs/<Category>/`.
  - Optional offline **Ollama** AI fallback for ambiguous PDFs—100% local and private.
  - Built-in safety guards for **encrypted**, **corrupted**, and **large (>50 MB)** PDFs, plus optional **Smart PDF filename cleanup** for generic downloads like `document(1).pdf`.
- **Preview Before Moving & Ignore List:** Inspect pending files in **Preview**, select or unselect individual items, or click **Ignore** to skip specific files permanently.
- **Chronological History & Batch Undo:** Dedicated **History** timeline grouped by date and batch run, supporting both **1-click single Undo** and **Undo last batch**.
- **Timed Pause / Snooze:** Pause auto-sorting for **30 minutes**, **1 hour**, or indefinitely from the toolbar or system tray.
- **Production Safety Guards:** Ignores partial browser downloads (`.crdownload`, `.download`, `.part`, `.tmp`), checks multi-sample file stability, retries transient OS file locks with exponential backoff, and prevents overwrites via safe renaming or SHA-256 exact-duplicate skipping.

---

## Quick Start (One-Click Launchers)

No terminal commands are required for everyday launch. On first run, the launcher opens **DropSort Setup** in your browser. It is a local-only page served from your own computer that explains what DropSort does, asks for privacy consent, lets you choose rules-only or on-device AI, and shows live install progress. (Use `--ui terminal` for the plain terminal installer; it is also used automatically if no browser is available.)

- **macOS (11.0+ Intel & Apple Silicon, including macOS 15.8 Sequoia):** Double-click **`Launch DropSort.command`** once (which clears Gatekeeper quarantine, checks/installs Python 3.9+, builds `.venv`, and launches DropSort), or double-click **`DropSort.app`** (Universal `arm64` + `x86_64` launcher). On first launch it opens the animated **Welcome & Folder Picker** and registers automatic startup at login.
- **Windows:** Double-click **`Setup DropSort.bat`** once to set up `.venv`, create a **DropSort** Desktop shortcut, and launch silently. Afterward, double-click **`Launch DropSort.vbs`** or the Desktop shortcut.
- **Linux:** Run `./install_linux.sh` to set up `.venv`, install a `dropsort.desktop` entry in your Application Menu, and start DropSort.

---

## Manual Python Setup

Requires **Python 3.9+**:

```bash
# 1. Create and activate a virtual environment
python3 -m venv .venv
# macOS / Linux:
source .venv/bin/activate
# Windows (PowerShell):
# .venv\Scripts\Activate.ps1

# 2. Install open-source dependencies
pip install -r requirements.txt

# 3. Launch the desktop & tray app
python3 -m dropsort
```

---

## How Files Are Organised

| File Type | Detection Signals | Destination Subfolder |
| :--- | :--- | :--- |
| **Screenshots** | macOS Spotlight tag, filename patterns, PNG/EXIF tags | `Screenshots/` |
| **Images** | `.png`, `.jpg`, `.jpeg`, `.webp`, `.heic`, `.gif`, `.svg`, etc. | `Images/` |
| **PDFs** | Extracted text + filename rules (+ optional OCR / Ollama) | `PDFs/<Topic>/` |
| **Music & Audio** | `.mp3`, `.wav`, `.flac`, `.m4a`, `.aac`, `.ogg`, `.opus` | `Music/` |
| **Videos** | `.mp4`, `.mov`, `.mkv`, `.webm`, `.avi`, `.m4v` | `Videos/` |
| **Tools & Installers** | `.dmg`, `.pkg`, `.exe`, `.msi`, `.appimage`, `.deb`, `.zip`, `.tar.gz`, etc. | `Tools & Installers/` |
| **Documents** | `.doc`, `.docx`, `.xlsx`, `.pptx`, `.csv`, `.txt`, `.md`, `.epub` | `Documents/` *(skipped on Desktop/Documents in Safe Mode)* |
| **Code & Data** | `.py`, `.js`, `.ts`, `.json`, `.yaml`, `.sql`, `.sh`, etc. | `Code & Data/` *(skipped on Desktop/Documents in Safe Mode)* |

Default PDF topic subfolders under `PDFs/`:
- `Invoices & Receipts`
- `Finance & Tax`
- `Resumes & Career`
- `Tickets & Travel`
- `Contracts & Legal`
- `Books & Papers`
- `Manuals & Guides`
- `General` *(fallback)*

*(All PDF categories and keywords can be customized and tested interactively in **PDF rules**.)*

---

## Keyboard Shortcuts

- `⌘F` / `Ctrl+F` — Focus search bar
- `⌘Z` / `Ctrl+Z` — Undo most recent move
- `⌘R` / `Ctrl+R` — Rescan watched folders

---

## Command-Line Mode

```bash
python3 -m dropsort --dry-run      # Preview pending moves without touching disk
python3 -m dropsort --organize     # Organize pending files once as a batch
python3 -m dropsort --latest 10    # Print the 10 newest organized files
python3 -m dropsort --undo         # Undo the most recent single move
python3 -m dropsort --undo-batch   # Restore all files from the most recent batch
python3 -m dropsort --watch        # Run headless background watcher
python3 -m dropsort --tray         # Launch GUI minimized to menu bar / system tray
```

---

## Config & History Locations

DropSort stores `config.json` and `dropsort_history.db` in your OS standard application data folder:

- **macOS:** `~/Library/Application Support/DropSort/`
- **Windows:** `%APPDATA%\DropSort\`
- **Linux:** `~/.config/DropSort/` (or `$XDG_CONFIG_HOME/DropSort/`)

---

## Project Structure

```text
dropsort/
├── app.py              # CLI & single-instance GUI entry point
├── config.py           # Persistent JSON config, PDF rules & defaults
├── classifier.py       # Screenshot, extension, ignore & safe-folder routing
├── pdf_analyzer.py     # pypdf extraction, OCR/Ollama fallback, PDF safety guards
├── organizer.py        # Stability check, lock-retry moves, smart rename, single/batch undo
├── storage.py          # Thread-safe SQLite ledger for Latest & History timeline
├── watcher.py          # Cross-platform watchdog observer + worker queue
├── platform_utils.py   # macOS / Windows / Linux paths, reveal-in-folder & autostart
└── ui/
    ├── animations.py   # Zero-flicker page transitions & launch emblem
    ├── dialogs.py      # Custom confirmation & notice modal dialogs
    ├── icons.py        # Crisp 2x DPI vector SVG icon renderer
    ├── main_window.py  # Collapsible sidebar, Latest, Preview, History, Rules, Settings, Tray
    ├── onboarding.py   # Animated Welcome, spinner & multi-folder picker
    ├── theme.py        # OS-adaptive Light & Dark palettes and QSS
    └── widgets.py      # Summary tiles, animated switches, toast banner & rows
launchers/
└── macos_launcher.c      # Universal (arm64 + x86_64, macOS 11+) launcher compiled into DropSort.app
tests/
└── test_dropsort.py      # Automated test suite
```

---

## Running Tests

```bash
.venv/bin/pytest -v
```

The test suite (`15` tests) covers screenshot vs. image detection, multi-folder sorting, PDF content rules + mocked Ollama fallback, encrypted/corrupted/large PDF guards, simulated file-lock retry/backoff, batch undo & history pruning, smart PDF renaming, inline reclassification, macOS LaunchAgent generation, and PySide6 UI offscreen smoke checks.

## License

[MIT License](LICENSE) — 100% free and open source (`PySide6`, `watchdog`, `pypdf`, `Pillow`, and optional `Tesseract` / `Ollama`).

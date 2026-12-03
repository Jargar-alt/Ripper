# Ripper

macOS SwiftUI front-end for the `albumdl.py` / `albumq.py` DJ album pipeline.

Search Apple Music visually (cover art grid), queue albums, then download through the same Python scripts you already use in Terminal. Destination defaults to **`~/Music/DJ Music`** (created if missing) and prefers **`/Volumes/DUMBPHONE/Music`** whenever that volume is mounted.

The Python scripts under `Scripts/` are your exact `~/bin` copies — Ripper does not change their behavior.

## What’s in this repo

| Path | Role |
|------|------|
| `Ripper.xcodeproj` | Xcode project / **Ripper** target |
| `Ripper/` | SwiftUI app sources |
| `Scripts/albumdl.py` | Direct album download + fix/verify CLI |
| `Scripts/albumq.py` | Persistent queue runner (`add` / `start` / `status`) |
| `README.md` | This file |

## How Ripper uses the scripts

1. **Search** — Ripper calls the public iTunes Search API and shows album covers.
2. **Queue** — Click a cover to queue it (`Artist | AppleCollectionId | Year`).
3. **Download**
   - **albumdl (direct)** — writes a temp list file and runs  
     `python3 Scripts/albumdl.py -f <list> --dest <folder>`
   - **albumq (queue)** — for each album runs `albumq.py add … --dest …`, then  
     `albumq.py start --dest … --once`
4. **Log** — stdout/stderr from the scripts stream into the bottom pane.

Toggle **Dry run** to pass `--dry-run` through to the selected engine.

---

# Mac setup checklist (do these yourself)

Work through this once on the Mac that will run Ripper.

## 1. Xcode

- [ ] Install **Xcode 15 or newer** (App Store or [developer.apple.com](https://developer.apple.com/xcode/)). Ripper targets **macOS 14+**.
- [ ] Open Xcode once and finish the “install additional components” prompt.
- [ ] Confirm the CLT are available: `xcode-select -p` should print a path under `/Applications/Xcode.app` (or a Command Line Tools path).

## 2. Clone / open the project

- [ ] Clone this repo (or download it) onto the Mac.
- [ ] Open **`Ripper.xcodeproj`** in Xcode (double-click, or `open Ripper.xcodeproj`).
- [ ] Select the **Ripper** scheme and **My Mac** as the run destination.

## 3. Signing / Team

- [ ] In the **Ripper** target → **Signing & Capabilities**:
  - Check **Automatically manage signing**.
  - Set **Team** to your Personal Team (Apple ID) or a paid Developer team.
  - Bundle ID is `com.local.Ripper` — change it if Xcode complains about uniqueness (e.g. `com.yourname.Ripper`).
- [ ] Leave **App Sandbox off** (the entitlements file sets `com.apple.security.app-sandbox` to `false`). Ripper must spawn `python3` / `yt-dlp` / `ffmpeg` and write under `~/Music` and `/Volumes`.
- [ ] Hardened Runtime is enabled for local runs; ad-hoc / Personal Team signing is enough to Run from Xcode. You do **not** need App Store distribution.

## 4. Python

- [ ] Install **Python 3.9+**. Either:
  - `brew install python`, or
  - python.org installer, or
  - the system `/usr/bin/python3` (often fine on recent macOS; still install pip packages with `--user` / break-system-packages as needed).
- [ ] Confirm: `python3 --version`
- [ ] Optional override: set env var `RIPPER_PYTHON` to an absolute python path if Finder/Xcode can’t see your preferred interpreter.

## 5. Homebrew CLI tools

- [ ] Install Homebrew if needed: https://brew.sh
- [ ] `brew install yt-dlp ffmpeg`
- [ ] Confirm both `ffmpeg` **and** `ffprobe` exist in the same folder (albumdl refuses to convert without that pair):
  - `which yt-dlp ffmpeg ffprobe`
  - `ls "$(dirname "$(which ffmpeg)")/ffprobe"`

## 6. Python packages

- [ ] `python3 -m pip install --user -U yt-dlp mutagen`  
  (On Homebrew’s externally-managed Python you may need  
  `python3 -m pip install --user -U --break-system-packages yt-dlp mutagen`.)
- [ ] `albumdl` will also try to install `mutagen` itself on first use; installing ahead of time avoids surprises when launched from the app.
- [ ] `albumq` is **stdlib only** — no extra packages.

## 7. Scripts location

The repo already ships the exact scripts:

- [ ] Keep them at **`Scripts/albumdl.py`** and **`Scripts/albumq.py`** in the project root (next to `Ripper.xcodeproj`).
- [ ] Xcode’s **Embed Scripts** build phase copies them into  
  `Ripper.app/Contents/Resources/Scripts/` on every build.
- [ ] Optional: you may also keep copies in `~/bin/` for Terminal use. Ripper prefers the bundled copies, then falls back to `~/bin/`.

**Do not** edit the scripts “for the app” — wrap them as-is. If you update `~/bin`, replace the files under `Scripts/` with the new copies and rebuild.

## 8. Destination folders

- [ ] Default local library: Ripper creates **`~/Music/DJ Music`** if it does not exist.
- [ ] When a volume named **`DUMBPHONE`** is mounted at `/Volumes/DUMBPHONE`, Ripper prefers **`/Volumes/DUMBPHONE/Music`** (creates `Music` if missing).
- [ ] Use **Refresh dest** in the toolbar to re-detect after plugging/unplugging the card.
- [ ] Use the folder button to pick any other Music root.

## 9. Optional `~/.albumdl.json`

- [ ] `albumdl` may write `~/.albumdl.json` with a remembered `"dest"` when you use its interactive CLI. Ripper always passes `--dest` explicitly, so this file is **optional**.
- [ ] Example if you want one for Terminal runs:

```json
{
  "dest": "/Users/YOU/Music/DJ Music"
}
```

- [ ] `albumq` uses `~/bin/dj_queue.txt` / `~/bin/dj_results.log` by default when started from Terminal; Ripper passes `--dest` on `add`/`start` and does not require those paths to exist first.

## 10. macOS permissions

Because the app is **not sandboxed**, grant access when macOS prompts:

- [ ] **Network** — first Apple Music / iTunes search and first YouTube download (allow outbound connections).
- [ ] **Files and Folders / Full Disk Access** — only if macOS blocks writes to `~/Music` or reading `/Volumes`.  
  System Settings → Privacy & Security → Full Disk Access → enable **Ripper** (or Xcode while developing).
- [ ] **Removable Volumes** — when writing to `/Volumes/DUMBPHONE`, approve the prompt (or grant Files and Folders → Removable Volumes for Ripper).
- [ ] **Automation / Developer Tools** — usually not required; if Process launches fail mysteriously after signing changes, re-run from Xcode once.

## 11. Build & run

In Xcode:

1. Product → **Clean Build Folder** (optional, first time).
2. Product → **Run** (⌘R).
3. Window title / dock name should read **Ripper**.
4. Search an artist or album → click covers to queue → **Download**.

From Terminal (after a successful build):

```bash
open ~/Library/Developer/Xcode/DerivedData/Ripper-*/Build/Products/Debug/Ripper.app
```

Or Archive → Distribute / Copy App for a local `.app` you keep in `/Applications`.

## 12. Smoke test

- [ ] Search “Radiohead OK Computer” — covers appear.
- [ ] Queue one album, enable **Dry run**, Download with **albumdl** — log shows Apple/YT matching without writing audio.
- [ ] Plug in DUMBPHONE (if you use one) → **Refresh dest** → path switches to `/Volumes/DUMBPHONE/Music`.
- [ ] Real download once tools are installed: small EP / single album, confirm `Artist_Album_Year` folder and MP3s land in the destination.

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `python3 not found` | Install Python; or set `RIPPER_PYTHON`; ensure `/opt/homebrew/bin` is on PATH for GUI apps (Ripper prepends Homebrew paths automatically). |
| `yt-dlp` / `ffmpeg` not found | `brew install yt-dlp ffmpeg`; quit and re-run Ripper so PATH refresh applies. |
| Corrupt tiny MP3s | `ffprobe` missing next to `ffmpeg` — reinstall Gyan/Homebrew ffmpeg. |
| Can’t write to card | Volume not mounted, or Removable Volumes / FDA permission denied. |
| Scripts missing | Confirm `Scripts/*.py` exist at repo root and the Embed Scripts phase ran (Rebuild). |

---

## Repo / branch

- **Remote:** `https://origin.cursor.com/git/jack-garber/tmp-34cacb69961430f9.git`  
  (temporary New Project remote — click **Create repo** in Cursor when you want a permanent name; then use that name instead.)
- **Branch:** `main`
- Open `Ripper.xcodeproj` from the repo root — standalone Ripper project only.

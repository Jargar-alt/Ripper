# Ripper

Self-contained macOS app (Apple Silicon) that wraps `albumdl.py` / `albumq.py`.

Search Apple Music visually, queue albums, download through the same Python pipeline — **no Homebrew, no system Python, no Xcode** on the recipient’s Mac. Everything ships inside `Ripper.app`.

Destination: **`~/Music/DJ Music`** (created on first run), preferring **`/Volumes/DUMBPHONE/Music`** when that volume is mounted.

## What’s inside the app

| Piece | Source |
|-------|--------|
| SwiftUI UI | `Ripper/` |
| `albumdl.py` / `albumq.py` | `Scripts/` (same logic as `~/bin`; only a `RIPPER_BIN` tool lookup for the app) |
| CPython 3.12 + mutagen | python-build-standalone (bundled at build time) |
| `yt-dlp` | official `yt-dlp_macos` binary |
| `ffmpeg` / `ffprobe` | relocatable arm64 binaries (+ libs) packaged on CI |

The app sets a **locked PATH** and `RIPPER_BIN` so child processes never call Homebrew or `/usr/bin/python3`.

**Update yt-dlp** (toolbar) downloads the latest `yt-dlp_macos` into  
`~/Library/Application Support/Ripper/bin/` (writable; YouTube breakage fix without rebuilding).

---

## Get the `.dmg` (recipient)

1. Open the GitHub repo **[Jargar-alt/Ripper](https://github.com/Jargar-alt/Ripper)** (create it once — see below if it does not exist yet).
2. **Actions** → workflow **Build Ripper.dmg** → latest green run → Artifacts → **Ripper-macOS-arm64**, **or**
3. **Releases** → download `Ripper.dmg` from a `v*` tag.

Drag **Ripper** into **Applications**.

### First launch (unnotarized / ad-hoc signed)

Apple Gatekeeper blocks unsigned apps from the internet once:

1. **Right-click** Ripper → **Open** → **Open** again in the dialog.  
   **or** System Settings → **Privacy & Security** → **Open Anyway**.
2. Fallback Terminal:

```bash
xattr -dr com.apple.quarantine /Applications/Ripper.app
open /Applications/Ripper.app
```

No other installs are required.

### What a paid Apple Developer account + notarization changes

| Today (ad-hoc) | With Developer ID + notarization |
|----------------|----------------------------------|
| Right-click → Open / Open Anyway once | Double-click works like App Store apps |
| `xattr` quarantine fallback sometimes needed | Stapled ticket; Gatekeeper trusts Apple’s notarization |
| Fine for friends / yourself | Needed for wide “just works” distribution |

To notarize later: sign with **Developer ID Application**, `notarytool submit` the DMG/zip, `stapler staple`, re-upload the Release. The Actions workflow is structured so you can add those secrets (`APP_STORE_CONNECT` API key, signing cert) when you have them — not required for the ad-hoc DMG.

---

## Publish this repo to GitHub (you must do this once)

The cloud agent **could not create** `Jargar-alt/Ripper` (GitHub token lacked `repo` create scope). Do this on your Mac:

```bash
# 1) Create an empty public repo named Ripper under Jargar-alt
#    https://github.com/new  → Owner: Jargar-alt → Name: Ripper → Public → Create
#    (do not add README/license)

# 2) Push this project
git clone <this-origin-or-local-copy> Ripper && cd Ripper
git remote add github https://github.com/Jargar-alt/Ripper.git
# or: gh repo create Jargar-alt/Ripper --public --source=. --remote=github --push
git push -u github main

# 3) Build the DMG
#    GitHub → Actions → "Build Ripper.dmg" → Run workflow
#    or: git tag v1.0.0 && git push github v1.0.0
```

After the workflow finishes, download **Ripper.dmg** from the run’s artifacts (or the Release for a tag).

---

## Layout

```
Ripper.xcodeproj          # Xcode project / Ripper target
Ripper/                   # SwiftUI sources
Scripts/albumdl.py        # download + Apple Music verify
Scripts/albumq.py         # queue runner
scripts/fetch-runtime.sh  # download Python/yt-dlp/ffmpeg into Vendor/runtime
scripts/build-app.sh      # xcodebuild + codesign --deep -s -
scripts/make-dmg.sh       # drag-to-Applications DMG
.github/workflows/build-dmg.yml
Vendor/                   # runtime filled on CI (gitignored contents)
```

## Local CI-equivalent build (Mac with Xcode + Homebrew)

```bash
./scripts/fetch-runtime.sh   # needs brew for ffmpeg bottles only on the builder
./scripts/build-app.sh
./scripts/make-dmg.sh "$(cat build/APP_PATH.txt)" dist/Ripper.dmg
```

## Using Ripper

1. Search Apple Music albums (cover grid).
2. Click covers to queue.
3. Pick **albumdl (direct)** or **albumq (queue)**; optional **Dry run**.
4. **Download** — log streams at the bottom.
5. **Update yt-dlp** when YouTube starts failing extractions downloads.

## Permissions (recipient)

Not sandboxed. Allow **network** on first search/download. If writing to a card fails, grant **Removable Volumes** / Full Disk Access for Ripper under Privacy & Security.

## Repo / branch (this workspace)

- Temporary New Project remote may still be the Origin URL until you push to GitHub.
- Intended public home: **https://github.com/Jargar-alt/Ripper**
- Branch: **`main`**

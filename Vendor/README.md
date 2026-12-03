# Vendor/runtime

Populated by `scripts/fetch-runtime.sh` on a macOS arm64 builder (GitHub Actions `macos-14`).

Contents (not committed — large binaries):

- `python/` — python-build-standalone CPython + mutagen
- `bin/yt-dlp` — official `yt-dlp_macos`
- `bin/ffmpeg`, `bin/ffprobe` — relocatable copies from Homebrew bottles
- `lib/` — dylibs required by ffmpeg/ffprobe
- `VERSIONS.txt` — pinned versions for the build

End users never need Homebrew; only the CI/build Mac does.

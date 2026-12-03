#!/usr/bin/env python3
"""albumdl - download full albums from YouTube Music as MP3s, double-checked against Apple Music.
Works on macOS and Windows. See README.md."""
import argparse, tempfile, unicodedata, importlib, shlex, site, difflib, json, os, platform, re, shutil, subprocess, sys, time
import urllib.parse, urllib.request
from pathlib import Path

SIGNIFICANT = ["deluxe", "bonus", "live", "acoustic", "greatest hits", "best of", "anniversary",
               "expanded", "edition", "collection", "remix", "sessions", "unplugged", "demos", "instrumental",
               "essential", "anthology", "box", "studio albums", "complete", "cappella", "capella", "extended", "radio edit", "version", "demo", "mix", "slowed", "sped up", "reprise", "interlude"]
HOME_BIN = Path.home() / "bin"

_BUF = None
def log(*a):
    """While an album is processed, output is buffered and printed as one contiguous block."""
    if _BUF is not None: _BUF.append(" ".join(str(x) for x in a))
    else: print(*a, flush=True)

def begin_album():
    global _BUF; _BUF = []

def end_album():
    global _BUF
    b, _BUF = _BUF, None
    if b: print("\n".join(b), flush=True)

def nfc(s): return unicodedata.normalize("NFC", s)

ASCII_MAP = {"Ÿ": "Y", "ÿ": "y", "ß": "ss", "æ": "ae", "Æ": "AE", "ø": "o", "Ø": "O", "ł": "l", "Ł": "L",
             "đ": "d", "Đ": "D", "œ": "oe", "Œ": "OE", "þ": "th", "Þ": "Th", "ð": "d", "Ð": "D",
             "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'", "\u00b4": "'",
             "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u2033": '"', "\u2013": "-", "\u2014": "-",
             "\u2012": "-", "\u2010": "-", "\u2011": "-", "\u2212": "-", "\u2026": "...", "×": "x", "\u00a0": " "}

def asc(s):
    """Plain-ASCII transliteration for filenames, folders and tags (dumbphones choke on others)."""
    s = "".join(ASCII_MAP.get(c, c) for c in nfc(str(s)))
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    s = "".join(ASCII_MAP.get(c, c) for c in s)
    return re.sub(r" {2,}", " ", s.encode("ascii", "ignore").decode()).strip()

def is_ascii(s): return all(ord(c) < 128 for c in s)

def run(cmd, **kw):
    """Every external command is printed before it runs."""
    log("  $ " + (subprocess.list2cmdline(cmd) if os.name == "nt" else shlex.join(map(str, cmd))))
    return subprocess.run([str(c) for c in cmd], **kw)

def mv(src, dst):
    log(f"  rename: {src.name}  ->  {dst.name}"); src.rename(dst)

# ---------- tools ----------
def find_tool(name):
    # Ripper.app sets RIPPER_BIN + a locked PATH so only bundled tools are used.
    if os.environ.get("RIPPER_BIN"):
        p = shutil.which(name)
        if p: return p
        c = Path(os.environ["RIPPER_BIN"]) / name
        return str(c) if c.exists() else None
    p = shutil.which(name)
    if p: return p
    for c in (HOME_BIN / name, HOME_BIN / (name + ".exe"), Path.home() / ".local/bin" / name):
        if c.exists(): return str(c)
    return None

def ffmpeg_location(ffmpeg):
    """Directory for yt-dlp --ffmpeg-location (so ffprobe is found beside ffmpeg)."""
    if os.environ.get("RIPPER_BIN"):
        return os.environ["RIPPER_BIN"]
    exe = ".exe" if os.name == "nt" else ""
    parent = Path(ffmpeg).parent
    if (parent / f"ffprobe{exe}").exists():
        return str(parent)
    return ffmpeg

def need_tools(update):
    ytdlp, ffmpeg = find_tool("yt-dlp"), find_tool("ffmpeg")
    win = platform.system() == "Windows"
    if not ytdlp:
        log("ERROR: yt-dlp not found.\n  " + ("winget install yt-dlp.yt-dlp" if win else "brew install yt-dlp   (or: python3 -m pip install -U yt-dlp)"))
    if not ffmpeg:
        log("ERROR: ffmpeg not found.\n  " + ("winget install Gyan.FFmpeg" if win else "brew install ffmpeg"))
    if not (ytdlp and ffmpeg): sys.exit(2)
    # yt-dlp needs ffprobe in the SAME folder as --ffmpeg-location, else MP3 conversion fails -> truncated/corrupt files
    exe = ".exe" if win else ""
    if not (Path(ffmpeg).parent / f"ffprobe{exe}").exists():
        fp = find_tool("ffprobe")
        if fp and (Path(fp).parent / f"ffmpeg{exe}").exists():
            ffmpeg = str(Path(fp).parent / f"ffmpeg{exe}"); log(f"  using ffmpeg+ffprobe pair in {Path(fp).parent}")
        else:
            log(f"ERROR: ffprobe not found next to {ffmpeg}. This is what produced the ~130KB CORRUPT files.\n  " +
                ("winget install Gyan.FFmpeg" if win else f"brew install ffmpeg   (or put ffprobe in {Path(ffmpeg).parent})"))
            sys.exit(2)
    if update:
        run([ytdlp, "-U"])
    return ytdlp, ffmpeg

def need_mutagen():
    try:
        import mutagen  # noqa
    except ImportError:
        log("Installing mutagen...")
        base = [sys.executable, "-m", "pip", "install", "--user", "mutagen"]
        if run(base).returncode != 0:  # Homebrew/externally-managed Python
            run(base + ["--break-system-packages"], check=False)
        importlib.invalidate_caches()
        us = site.getusersitepackages()
        if us not in sys.path: sys.path.append(us)
    try: import mutagen.id3  # noqa
    except ImportError: sys.exit("mutagen failed to install. Run: " + sys.executable + " -m pip install --user mutagen")
    return mutagen

# ---------- text matching ----------
def norm(s):
    s = asc(s).lower().replace("&", " and ")
    s = re.sub(r"[\(\[]\s*(feat\.?|ft\.?|featuring|with)\s[^\)\]]*[\)\]]", " ", s)
    s = re.sub(r"\s(feat\.?|ft\.?|featuring)\s.*$", " ", s)
    s = re.sub(r"^album\s*[-–:]\s*", "", s)
    # drop parentheticals that contain nothing significant, e.g. "(Remastered)"
    def paren(m):
        inner = m.group(1).lower()
        return " " + inner + " " if any(k in inner for k in SIGNIFICANT) else " "
    s = re.sub(r"[\(\[]([^\)\]]*)[\)\]]", paren, s)
    s = re.sub(r"\bremaster(ed)?\b|\b\d{4} remaster\b", " ", s)
    s = re.sub(r"[^\w\s]", " ", s)
    s = re.sub(r"\bthe\b", " ", s)
    return " ".join(s.split())

def sig(s):
    n = norm(s); return {k for k in SIGNIFICANT if k in n}

def title_match(a, b):
    na, nb = norm(a), norm(b)
    return na == nb and sig(a) == sig(b)

JUNK = re.compile(r"\s*[\(\[]\s*(official\s*(music\s*)?(audio|video|lyric video|lyrics?\s*video|visualizer)|lyric video|lyrics?|visualizer|audio|hd|hq)\s*[\)\]]", re.I)

def clean_title(t):
    return JUNK.sub("", t).strip()

def song_sim(a, b):
    a, b = clean_title(a), clean_title(b)
    variants = [a] + ([a.split(" - ", 1)[1], a.split(" - ", 1)[0]] if " - " in a else [])  # tolerate 'Artist - Title' / 'Title - Album'
    variants += [re.sub(r"\s*[\(\[][^\)\]]*\b(19|20)\d\d\b[^\)\]]*[\)\]]", "", v).strip() for v in list(variants)]  # drop '(... 2004)' notes
    best = 0.0
    for x in variants:
        if norm(x) == norm(b): return 1.0
        sx, sb = norm(re.sub(r"\s*[\(\[].*?[\)\]]", "", x)), norm(re.sub(r"\s*[\(\[].*?[\)\]]", "", b))
        best = max(best, 0.99 if sx == sb else difflib.SequenceMatcher(None, sx, sb).ratio())
    if best < 1.0 and sig(a) != sig(b): best = min(best, 0.55)  # 'X' vs 'X (a cappella)/(Live)' are different songs
    return best

def titles_match_ratio(got, want):
    if not want: return 0.0
    hits = sum(1 for g, w in zip(got, want) if song_sim(g, w) >= 0.8)
    return hits / len(want)

# ---------- Apple ----------
def http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "albumdl/1.0"})
    for i in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20) as r: return json.load(r)
        except Exception as e:
            if i == 2: raise
            time.sleep(2 * (i + 1))

EDITION = re.compile(r"\s*[\(\[][^\)\]]*(live|deluxe|expanded|edition|remaster(ed)?|bonus)[^\)\]]*[\)\]]|\s*-\s*(single|ep)\s*$", re.I)

def simplify(a): return norm(EDITION.sub("", a))

def album_variants(album):
    v = [album, EDITION.sub("", album).strip(), re.sub(r"[^\w\s]", " ", EDITION.sub("", album)).strip()]
    return [x for i, x in enumerate(v) if x and x not in v[:i]]

def itunes_search(term, attribute=None, limit=50):
    q = {"term": term, "entity": "album", "limit": limit, "country": "US"}
    if attribute: q["attribute"] = attribute
    return http_json("https://itunes.apple.com/search?" + urllib.parse.urlencode(q)).get("results", [])

def apple_page_tracks(cid):
    """Tracklist from the music.apple.com page (for editions the iTunes API hides, e.g. Bonus)."""
    try:
        req = urllib.request.Request(f"https://music.apple.com/us/album/x/{cid}", headers={"User-Agent": "Mozilla/5.0"})
        h = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
        m = re.search(r'<script[^>]*id="serialized-server-data"[^>]*>(.*?)</script>', h, re.S)
        out = []
        def walk(o):
            if isinstance(o, dict):
                if "trackNumber" in o and "title" in o:
                    k = (o.get("discNumber", 1), o["trackNumber"], o["title"], o.get("duration"))
                    if k not in out: out.append(k)
                for v in o.values(): walk(v)
            elif isinstance(o, list):
                for v in o: walk(v)
        walk(json.loads(m.group(1)))
        return sorted(out, key=lambda k: (k[0] or 1, k[1]))
    except Exception as e:
        log(f"  Apple page lookup failed: {e}"); return []

def apple_album(artist, album, year):
    m = re.search(r"(?:music\.apple\.com/.*/)?(\d{8,})(?:\?|$)", album.strip())
    if m and (album.strip().isdigit() or "apple.com" in album):  # album given as Apple id or link
        cid = m.group(1)
        info = (http_json(f"https://itunes.apple.com/lookup?id={cid}&country=US").get("results") or [{}])[0]
        tr = apple_page_tracks(cid)
        if not tr: return None, [f"Apple id {cid}: no tracklist"]
        return {"name": asc(info.get("collectionName", album)), "artist": asc(info.get("artistName", artist)), "id": int(cid),
                "count": len(tr), "tracks": [asc(t[2]) for t in tr], "ms": [t[3] for t in tr],
                "year": (info.get("releaseDate") or str(year))[:4], "genre": info.get("primaryGenreName", ""),
                "art": (info.get("artworkUrl100") or "").replace("100x100bb", "600x600bb")}, None
    seen, tried = {}, []
    queries = []
    for v in album_variants(album):
        queries += [(f"{artist} {v}", None), (v, "albumTerm")]
    queries.append((artist, "artistTerm"))
    cands = []
    for strict in (True, False):
        for term, attr in queries:
            key = (term, attr)
            if key not in seen:
                seen[key] = itunes_search(term, attr, 200 if attr == "artistTerm" else 50); tried += seen[key]
            for r in seen[key]:
                nm = r.get("collectionName", "")
                if song_sim(r.get("artistName", ""), artist) < 0.8: continue
                if (title_match(nm, album) if strict else simplify(nm) == simplify(album)): cands.append(r)
            if cands: break
        if cands: break
    if not cands:  # artist catalog lookup: catches short/numeric names like '19'
        arts = http_json("https://itunes.apple.com/search?" + urllib.parse.urlencode(
            {"term": artist, "entity": "musicArtist", "limit": 10, "country": "US"})).get("results", [])
        for ar in [x for x in arts if norm(x.get("artistName", "")) == norm(artist)][:3]:
            albs = [x for x in http_json(f"https://itunes.apple.com/lookup?id={ar['artistId']}&entity=album&limit=200&country=US")
                    .get("results", []) if x.get("wrapperType") == "collection"]
            tried += albs
            cands = [x for x in albs if title_match(x.get("collectionName", ""), album)] or \
                    [x for x in albs if simplify(x.get("collectionName", "")) == simplify(album)]
            if cands: break
    if not cands: return None, list(dict.fromkeys(r.get("collectionName") for r in tried))[:10]
    def score(r):
        y = (r.get("releaseDate") or "")[:4]
        return (y == str(year), r.get("collectionExplicitness") != "cleaned", -abs(r.get("trackCount", 0)))
    best = sorted(cands, key=score, reverse=True)[0]
    lk = http_json(f"https://itunes.apple.com/lookup?id={best['collectionId']}&entity=song&country=US")["results"]
    songs = sorted([t for t in lk if t.get("wrapperType") == "track"],
                   key=lambda t: (t.get("discNumber", 1), t.get("trackNumber", 0)))
    return {"name": asc(best["collectionName"]), "artist": asc(best["artistName"]), "id": best["collectionId"],
            "count": len(songs) or best.get("trackCount", 0), "tracks": [asc(t["trackName"]) for t in songs],
            "ms": [t.get("trackTimeMillis") for t in songs],
            "year": (best.get("releaseDate") or "")[:4], "genre": best.get("primaryGenreName", ""),
            "art": (best.get("artworkUrl100") or "").replace("100x100bb", "600x600bb")}, None

# ---------- YouTube Music ----------
def ytj(ytdlp, url):
    p = run([ytdlp, "--flat-playlist", "-J", "--no-warnings", url], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0: return None
    try: return json.loads(p.stdout)
    except ValueError: return None

def yt_candidates(ytdlp, artist, album, limit=6):
    url = "https://music.youtube.com/search?q=" + urllib.parse.quote(f"{artist} {album}") + "#albums"
    data = ytj(ytdlp, url) or {}
    out, seen = [], set()
    for e in data.get("entries") or []:
        u = e.get("url") or ""
        if "MPREb" not in u or u in seen: continue
        seen.add(u)
        info = ytj(ytdlp, u)
        if not info: continue
        out.append({"url": u, "title": info.get("title") or info.get("playlist_title") or "",
                    "count": info.get("playlist_count") or len(info.get("entries") or []),
                    "tracks": [x.get("title") or "" for x in info.get("entries") or []]})
        if len(out) >= limit: break
    return out

def pick(cands, apple, album):
    n = apple["count"]
    for c in cands:  # exact album, exact count
        if (title_match(c["title"], album) or title_match(c["title"], apple["name"])) and c["count"] == n:
            return c, None, "exact"
    for c in cands:  # box set / bigger release containing album first, in order
        if c["count"] > n and titles_match_ratio(c["tracks"][:n], apple["tracks"]) >= 0.9:
            return c, f"1:{n}", "range"
    return None, None, None

# ---------- download ----------
def safe(s):
    s = asc(s).replace(":", "-")
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", s)
    return re.sub(r"\s+", " ", s).strip().rstrip(".").strip() or "_"

def download(ytdlp, ffmpeg, url, dest, items, artist, album, year, num=None):
    """Original proven invocation. num = fixed track number for a single-song download."""
    dest.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="albumdl_"))  # local disk, ASCII-only names; never convert on the card
    log(f"  downloading {'track ' + str(num) if num else 'album'} -> {dest.name} ...")
    cmd = [ytdlp, "-q", "--progress", "-x", "--audio-format", "mp3", "--audio-quality", "0", "--embed-metadata", "--embed-thumbnail",
           "--ffmpeg-location", ffmpeg_location(ffmpeg),
           "--parse-metadata", "playlist_index:%(track_number)s" if num is None else f":(?P<track_number>){num}",
           "--parse-metadata", f":(?P<meta_artist>){artist}",
           "--parse-metadata", f":(?P<meta_album_artist>){artist}",
           "--parse-metadata", f":(?P<meta_date>){year}",
           "--parse-metadata", f":(?P<meta_album>){album}",
           "-o", str(tmp / ("%(playlist_index)03d.%(ext)s" if num is None else f"{num:03d}.%(ext)s")), url]
    if items: cmd[1:1] = ["-I", items]
    try:
        res = (False, "403 after 3 retries")
        for attempt in range(1, 4):
            p = run(cmd, stdout=None, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
            if p.returncode == 0: res = (True, ""); break
            err = (p.stderr or "")[-800:]
            if "403" in err and attempt < 3:
                w = 15 * attempt * attempt; log(f"   403, retry {attempt}/3 in {w}s"); time.sleep(w); continue
            res = (False, err.strip().splitlines()[-1] if err.strip() else "yt-dlp failed"); break
        move_finished(tmp, dest)
        return res
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def move_finished(tmp, dest):
    """Move only complete, valid MP3s from the temp dir to the album as 'NN. <ascii title>.mp3'."""
    for f in sorted(tmp.glob("*.mp3")):
        if not f.stem.isdigit() or not is_valid(f):
            log(f"  discarded incomplete download {f.name}"); continue
        title = ""
        try:
            from mutagen.id3 import ID3
            t = ID3(f).getall("TIT2"); title = str(t[0]) if t else ""
        except Exception: pass
        out = dest / f"{int(f.stem):02d}. {safe(title or 'Track ' + f.stem)}.mp3"
        k = 2
        while out.exists():
            out = dest / f"{int(f.stem):02d}. {safe(title or 'Track')} ({k}).mp3"; k += 1
        shutil.move(str(f), str(out)); log(f"  saved: {out.name}")

JUNK_EXT = (".webp", ".part", ".ytdl", ".temp", ".webm", ".m4a", ".opus", ".jpg.part")

def clean_leftovers(d):
    """Remove yt-dlp leftovers ('NN. ....webp/.part/...') and match names NFC-wise (FAT/NFD safe)."""
    for n in os.listdir(str(d)):
        if n.startswith("._"): continue
        if PREFIX.match(n) and n.lower().endswith(JUNK_EXT):
            try: os.remove(os.path.join(str(d), n)); log(f"  removed leftover: {nfc(n)}")
            except OSError as e: log(f"  could not remove {nfc(n)}: {e}")

PREFIX = re.compile(r"^(\d{2,3})\. ")  # exactly the prefix our own template adds

def mp3s(d):
    def key(p):
        m = PREFIX.match(p.name); return (int(m.group(1)) if m else 9999, p.name.lower())
    return sorted((p for p in Path(d).glob("*.mp3") if not p.name.startswith(".")), key=key)

def strip_prefix(stem): return PREFIX.sub("", stem + " ", 1).strip() if PREFIX.match(stem + " ") else stem

def fetch(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "albumdl/1.0"}), timeout=20) as r:
            return r.read()
    except Exception: return None

def img_size(b):
    try:
        if b[:8] == b"\x89PNG\r\n\x1a\n": return int.from_bytes(b[16:20], "big"), int.from_bytes(b[20:24], "big")
        if b[:2] == b"\xff\xd8":
            i = 2
            while i < len(b):
                if b[i] != 0xFF: i += 1; continue
                m = b[i + 1]
                if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7: i += 2; continue
                ln = int.from_bytes(b[i + 2:i + 4], "big")
                if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
                    return int.from_bytes(b[i + 7:i + 9], "big"), int.from_bytes(b[i + 5:i + 7], "big")
                i += 2 + ln
        if b[:4] == b"RIFF" and b[8:12] == b"WEBP" and b[12:16] == b"VP8 ":
            return int.from_bytes(b[26:28], "little") & 0x3FFF, int.from_bytes(b[28:30], "little") & 0x3FFF
    except Exception: pass
    return None

def square_jpg(ffmpeg, data):
    """center-crop any image to a 300x300 baseline yuvj420p jpeg (dumbphone-safe)"""
    if not (ffmpeg and data): return None
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        i, o = Path(td) / "in.img", Path(td) / "out.jpg"
        i.write_bytes(data)
        run([ffmpeg, "-y", "-loglevel", "error", "-i", str(i), "-vf",
                        "crop='min(iw,ih)':'min(iw,ih)',scale=300:300:flags=lanczos,format=yuvj420p", "-frames:v", "1",
                        "-q:v", "3", "-map_metadata", "-1", "-pix_fmt", "yuvj420p", str(o)],
                       capture_output=True)
        return o.read_bytes() if o.exists() and o.stat().st_size else None

def album_art(apple, ffmpeg, files):
    art = fetch(apple["art"]) if apple.get("art") else None
    if art:
        return square_jpg(ffmpeg, art) or art  # always re-encode: Apple art can be progressive/600px
    from mutagen.id3 import ID3
    for f in files:  # fall back to YouTube thumbnail, cropped
        try:
            ap = ID3(f).getall("APIC")
            if ap:
                sq = square_jpg(ffmpeg, ap[0].data)
                if sq: return sq
        except Exception: pass
    if files:
        for n in ("cover.jpg", "folder.jpg", "Cover.jpg", "Folder.jpg", "cover.png", "folder.png"):
            c = files[0].parent / n
            if c.exists():
                log(f"  using folder image {c.name}"); return square_jpg(ffmpeg, c.read_bytes())
    return None

def write_tags(f, title, artist, album, year, n, total, genre, art):
    from mutagen.id3 import ID3, TIT2, TPE1, TPE2, TALB, TDRC, TRCK, TPOS, TCON, APIC
    title, artist, album = asc(title), asc(artist), asc(album)
    tags = ID3()  # fresh: drops every old/conflicting frame
    tags.add(TIT2(encoding=1, text=title)); tags.add(TPE1(encoding=1, text=artist))
    tags.add(TPE2(encoding=1, text=artist)); tags.add(TALB(encoding=1, text=album))
    tags.add(TDRC(encoding=1, text=str(year))); tags.add(TRCK(encoding=1, text=f"{n}/{total}"))
    tags.add(TPOS(encoding=1, text="1/1"))
    if genre: tags.add(TCON(encoding=1, text=genre))
    if art: tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="", data=art))
    tags.update_to_v23()
    tags.save(f, v1=0, v2_version=3)  # v1=0 strips ID3v1
    if art: write_folder_art(Path(f).parent, art)

ART_NAMES = ("cover.jpg", "folder.jpg", "AlbumArt.jpg")

def write_folder_art(d, art):
    for n in ART_NAMES:
        try: (Path(d) / n).write_bytes(art)
        except Exception: pass

def set_cover(f, art):
    """replace ALL APIC frames with one dumbphone-safe front cover; audio untouched"""
    from mutagen.id3 import ID3, APIC, ID3NoHeaderError
    try: t = ID3(f)
    except ID3NoHeaderError: t = ID3()
    t.delall("APIC")
    t.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="", data=art))
    t.update_to_v23()
    t.save(f, v1=0, v2_version=3)

def fix_art(paths, ffmpeg):
    """--fix-art: re-encode each album's cover to 300x300 baseline JPEG and re-embed it"""
    from mutagen.id3 import ID3
    dirs = []
    for r in paths:
        r = Path(r)
        if not r.is_dir(): log(f"FAIL  {asc(str(r))}: not a folder"); continue
        if parse_folder(r) and any(not p.name.startswith(".") for p in r.glob("*.mp3")) and not r.name.startswith(("_", ".")):
            dirs.append(r); continue  # single album folder
        for d in sorted(r.rglob("*")):
            if not d.is_dir() or any(x.startswith(("_", ".")) for x in d.relative_to(r).parts): continue
            if any(not p.name.startswith(".") for p in d.glob("*.mp3")): dirs.append(d)
        if not dirs: log(f"FAIL  {asc(str(r))}: no album folders found")
    ok = fail = 0
    for d in dirs:
        name = asc(d.name)
        files = mp3s(d)
        src = None
        for f in files:
            try:
                ap = ID3(f).getall("APIC")
                if ap:
                    src = next((x.data for x in ap if x.type == 3), ap[0].data); break
            except Exception: pass
        if not src:
            for n in ("cover.jpg", "folder.jpg", "Cover.jpg", "Folder.jpg", "AlbumArt.jpg", "cover.png", "folder.png"):
                if (d / n).exists(): src = (d / n).read_bytes(); break
        if not src: log(f"FAIL  {name}: no embedded cover and no cover.jpg/folder.jpg"); fail += 1; continue
        art = square_jpg(ffmpeg, src)
        if not art: log(f"FAIL  {name}: ffmpeg could not re-encode cover"); fail += 1; continue
        bad = []
        for f in files:
            try: set_cover(f, art)
            except Exception as e: bad.append(f"{asc(f.name)}: {asc(str(e))}")
        write_folder_art(d, art)
        if bad: log(f"FAIL  {name}: {len(bad)}/{len(files)} files failed - {bad[0]}"); fail += 1
        else: log(f"OK    {name}: {len(files)} songs, 300x300 cover + {', '.join(ART_NAMES)}"); ok += 1
    log(f"\nfix-art summary: {ok} OK, {fail} FAIL, {len(dirs)} album folders")
    if dirs: log("Now reinsert the card or reboot the phone so Music rescans.")
    return fail == 0

def apply(pairs, apple, artist, year, ffmpeg):
    """pairs: [(file, track_index0)]; retag + rename to 'NN. Title.mp3'"""
    art = album_art(apple, ffmpeg, [f for f, _ in pairs])
    total = len(apple["tracks"]); tmp = []
    for f, i in pairs:
        log(f"  retag: {f.name}  ->  track {i + 1}/{total} '{apple['tracks'][i]}' | {artist} | {apple['name']} | {year}")
        write_tags(f, apple["tracks"][i], artist, apple["name"], year, i + 1, total, apple.get("genre"), art)
        t = f.with_name(f".albumdl_tmp_{i}.mp3"); f.rename(t); tmp.append((t, i, f.name))
    for t, i, old in tmp:
        new = t.with_name(f"{i + 1:02d}. {safe(apple['tracks'][i])}.mp3")
        if nfc(new.name) != nfc(old): log(f"  rename: {old}  ->  {new.name}")
        t.rename(new)
    return bool(art)

def retag(files, apple, artist, year, ffmpeg=None):
    plan, pairs = plan_apple(files, apple, artist, trust_prefix=True)
    apply(pairs, plan, artist, year, ffmpeg)

def match_by_title(files, apple):
    scored = sorted(((song_sim(strip_prefix(f.stem), t), f, i) for f in files for i, t in enumerate(apple["tracks"])),
                    key=lambda x: -x[0])
    used_f, used_t, pairs = set(), set(), []
    for sc, f, i in scored:
        if sc < 0.6 or f in used_f or i in used_t: continue
        used_f.add(f); used_t.add(i); pairs.append((f, i))
    return pairs, [f for f in files if f not in used_f], [apple["tracks"][i] for i in range(len(apple["tracks"])) if i not in used_t]

def album_dirs(root):
    """Album folders under root. Skips root itself unless it is an Artist_Album_Year folder, and any '_x'/'.x' folder."""
    root = Path(root)
    has = lambda d: any(not p.name.startswith(".") for p in d.glob("*.mp3"))
    ds = [root] if has(root) and parse_folder(root) and not root.name.startswith(("_", ".")) else []
    for d in sorted(root.rglob("*")):
        if not d.is_dir() or any(x.startswith(("_", ".")) for x in d.relative_to(root).parts): continue
        if has(d):
            if parse_folder(d): ds.append(d)
            else: log(f"(skipping {d.name}: not an Artist_Album_Year folder)")
    return ds

def strip_artist(album, artist):
    a = re.escape(artist.strip())
    for pat in (rf"^\s*{a}\s*[-–:]\s*(.+)$", rf"^(.+?)\s*[-–:]\s*{a}\s*$", rf"^(.+?)\s+by\s+{a}\s*$", rf"^(.+?)\s*\(\s*{a}\s*\)\s*$"):
        m = re.match(pat, album, re.I)
        if m: return m.group(1).strip()
    return album

def has_artist(album, artist, official):
    if norm(album) == norm(artist): return False  # self-titled
    return norm(artist) in norm(album) and norm(artist) not in norm(official)

def parse_folder(d):
    parts = d.name.split("_")
    if len(parts) < 3: return None
    return parts[0], strip_artist("_".join(parts[1:-1]), parts[0]), parts[-1]

def canonical_dir(d, artist, apple, year):
    want = d.with_name(safe(f"{artist}_{apple['name']}_{year}"))
    if d.name != want.name and not want.exists() and d.parent != d:
        mv(d, want); return want
    return d

def is_valid(f):
    from mutagen.mp3 import MP3
    try: return f.stat().st_size > 0 and MP3(f).info.length > 0
    except Exception: return False

def tagval(f, k):
    from mutagen.id3 import ID3
    try:
        v = ID3(f).getall(k); return str(v[0]).strip() if v else ""
    except Exception: return ""

def clean_song(t, artist):
    t = clean_title(t)
    if artist and t.lower().startswith(artist.lower() + " - "): t = t[len(artist) + 3:]
    return t.strip()

def most_common(vals):
    vals = [v for v in vals if v]
    return max(set(vals), key=vals.count) if vals else ""

def plan_apple(files, apple, artist, trust_prefix=False):
    """Map valid files to Apple slots by full title; extras appended after Apple's tracks."""
    plan = dict(apple); plan["tracks"] = list(apple["tracks"]); plan["apple"] = True; plan["n_apple"] = len(apple["tracks"])
    pairs, unf, _ = match_by_title(files, apple)
    used = {i for _, i in pairs}
    for f in unf:
        m = PREFIX.match(f.name)
        if trust_prefix and m and 1 <= int(m.group(1)) <= plan["n_apple"] and int(m.group(1)) - 1 not in used:
            pairs.append((f, int(m.group(1)) - 1)); used.add(int(m.group(1)) - 1); continue
        t = clean_song(tagval(f, "TIT2") or strip_prefix(f.stem), artist)
        log(f"  WARNING extra file not on Apple's tracklist: {f.name} (kept as '{t}')")
        plan["tracks"].append(t); pairs.append((f, len(plan["tracks"]) - 1))
    plan["matched"] = len([i for _, i in pairs if i < plan["n_apple"]])
    return plan, pairs

def plan_no_apple(files, artist, album, year):
    artist = most_common([tagval(f, "TPE2") or tagval(f, "TPE1") for f in files]) or artist
    album = strip_artist(most_common([tagval(f, "TALB") for f in files]) or album, artist)
    if has_artist(album, artist, ""): album = strip_artist(album, artist)
    year = (most_common([tagval(f, "TDRC")[:4] for f in files]) or year)
    trk = [re.match(r"(\d+)", tagval(f, "TRCK")) for f in files]
    pre = [PREFIX.match(f.name) for f in files]
    if all(trk) and len({int(m.group(1)) for m in trk}) == len(files):
        order = [f for _, f in sorted(zip([int(m.group(1)) for m in trk], files))]; how = "existing track tags"
    elif all(pre) and len({int(m.group(1)) for m in pre}) == len(files):
        order = [f for _, f in sorted(zip([int(m.group(1)) for m in pre], files))]; how = "NN. filename prefix"
    else:
        order = sorted(files, key=lambda f: f.name.lower()); how = "ALPHABETICAL (no track info - check order)"
        log("  WARNING: no reliable track order; using alphabetical")
    log(f"  order from: {how}")
    tracks = [clean_song(tagval(f, "TIT2") or strip_prefix(f.stem), artist) for f in order]
    genre = most_common([tagval(f, "TCON") for f in files])
    plan = {"name": album, "tracks": tracks, "genre": genre, "art": None, "apple": False,
            "n_apple": len(tracks), "matched": len(tracks)}
    return plan, list(zip(order, range(len(order)))), artist, year

def make_plan(d, artist, album, year, apple):
    files = mp3s(d)
    good = [f for f in files if is_valid(f)]
    for f in files:
        if f not in good: log(f"  CORRUPT: {f.name} ({f.stat().st_size} bytes) - not touched")
    artist, album = asc(artist), asc(album)
    if apple and good and len(match_by_title(good, apple)[0]) < 0.5 * len(good):
        log(f"  WARNING: files don't match Apple's '{apple['name']}' ({len(match_by_title(good, apple)[0])}/{len(good)} titles) "
            "- different release on card; keeping its own order (no Apple)")
        apple = None
    if apple:
        plan, pairs = plan_apple(good, apple, artist)
    else:
        plan, pairs, artist, year = plan_no_apple(good, artist, album, year)
    artist = asc(artist); plan["name"] = asc(plan["name"]); plan["tracks"] = [asc(t) for t in plan["tracks"]]
    return plan, pairs, artist, year

def process_folder(d, artist, album, year, apple, ffmpeg):
    """Fix + check #3 (+1 auto-repair). Returns (status, note, safe, dir)."""
    plan, pairs, artist, year = make_plan(d, artist, album, year, apple)
    if not pairs: return "CORRUPT" if mp3s(d) else "FAILED", "no valid MP3s", False, d
    d2 = canonical_dir(d, artist, plan, year)
    if d2 != d:
        d = d2; plan, pairs, artist, year = make_plan(d, artist, album, year, apple)
    art = apply(pairs, plan, artist, year, ffmpeg)
    if not art: log("  WARNING: no cover art available (no Apple art, no embedded art, no cover.jpg/folder.jpg)")
    errs, warns, corrupt = verify(d, plan, artist)
    if errs and not (corrupt and len(errs) == len(corrupt)):
        log(f"  Check #3 found {len(errs)} problem(s); auto-repairing once...")
        plan, pairs, artist, year = make_plan(d, artist, album, year, apple)
        apply(pairs, plan, artist, year, ffmpeg)
        errs, warns, corrupt = verify(d, plan, artist)
    for n, r in warns: log(f"  WARNING {n}: {r}")
    if errs:
        log(f"  CHECK #3 FAILED for {d.name}:")
        for n, r in errs: log(f"    - {n}: {r}")
    else: log(f"  Check #3 passed: {len(pairs)} files verified.")
    n, N = plan["matched"], plan["n_apple"]
    if corrupt: st, note = "CORRUPT", "; ".join(f"{a} {b}" for a, b in corrupt)
    elif errs: st, note = "FAILED", f"{len(errs)} problem(s), see above"
    elif not plan["apple"]: st, note = "OK (no Apple)", f"{len(pairs)} songs"
    elif n < N: st, note = f"PARTIAL {n}/{N}", "missing tracks on card (warning only)"
    else: st, note = "OK", f"{N} songs"
    extras = len(plan["tracks"]) - N
    if extras > 0: note += f"; {extras} extra non-Apple file(s)"
    if plan["apple"]:
        names = [re.sub(r"[^a-z0-9]+", " ", asc(t).lower()).strip() for t in plan["tracks"]]
        dups = sorted({plan["tracks"][i] for i, x in enumerate(names) if names.count(x) > 1})
        if len(pairs) > 1.5 * N or dups:
            log(f"  DUPLICATES/EXTRA: {len(pairs)} files vs Apple {N}")
            for t in dups: log(f"    duplicate title: {t}")
            for t in plan["tracks"][N:]: log(f"    extra: {t}")
            if st in ("OK",) or st.startswith("PARTIAL"): st = "DUPLICATES/EXTRA"
            note += f"; {len(dups)} duplicate title(s)" if dups else ""
    return st, note, not errs, d

def verify(d, plan, artist=None):
    """Check #3: independent re-read from disk. Returns (errors, warnings, corrupt)."""
    from mutagen.id3 import ID3
    d = Path(d); errs, warns, corrupt, nums = [], [], [], {}
    total = len(plan["tracks"]); files = mp3s(d)
    good = []
    for f in files:
        if not is_valid(f): corrupt.append((f.name, f"CORRUPT ({f.stat().st_size} bytes)")); continue
        good.append(f)
    errs += corrupt
    for f in good:
        r = []
        try: t = ID3(f)
        except Exception: errs.append((f.name, "no ID3 tag")); continue
        if not is_ascii(f.name): r.append("non-ASCII filename")
        for k in ("TIT2", "TALB", "TPE1", "TPE2"):
            if t.getall(k) and not is_ascii(str(t.getall(k)[0])): r.append(f"non-ASCII {k}")
        if t.version != (2, 3, 0): r.append(f"ID3v{t.version[0]}.{t.version[1]} not v2.3")
        for k in ("TIT2", "TPE1", "TPE2", "TALB", "TDRC"):
            if not (t.getall(k) and str(t.getall(k)[0]).strip()): r.append(f"missing {k}")
        tr = str(t.getall("TRCK")[0]) if t.getall("TRCK") else ""
        m = re.fullmatch(r"(\d+)/(\d+)", tr)
        if not m: r.append(f"TRCK '{tr}' not n/total")
        else:
            n, tot = int(m.group(1)), int(m.group(2))
            if tot != total: r.append(f"TRCK total {tot} != {total}")
            nums.setdefault(n, []).append(f.name)
            fm = PREFIX.match(f.name)
            if not fm or int(fm.group(1)) != n: r.append(f"filename number != TRCK {n}")
            elif 1 <= n <= total and nfc(safe(f.stem)) != nfc(safe(f"{n:02d}. {plan['tracks'][n-1]}")):
                r.append("filename != expected title")
            tit = str(t.getall("TIT2")[0]) if t.getall("TIT2") else ""
            if 1 <= n <= total and tit != plan["tracks"][n - 1]:
                r.append(f"TIT2 '{tit}' != expected '{plan['tracks'][n - 1]}'")
            if JUNK.search(tit) or (artist and tit.lower().startswith(artist.lower() + " - ")):
                r.append("junk/artist prefix in title")
        talb = str(t.getall("TALB")[0]) if t.getall("TALB") else ""
        if talb != plan["name"]: r.append(f"TALB '{talb}' != '{plan['name']}'")
        if plan["apple"] and artist and has_artist(talb, artist, plan["name"]):
            r.append("album tag contains artist name")
        with open(f, "rb") as fh:
            fh.seek(-128, 2)
            if fh.read(3) == b"TAG": r.append("ID3v1 tag present")
        ap = t.getall("APIC")
        if not ap and not plan["apple"]: warns.append((f.name, "no cover art from any source (not blocking: no-Apple album)"))
        elif len(ap) != 1: r.append(f"{len(ap)} cover images (need 1)")
        elif ap[0].type != 3: r.append("cover not front-cover type")
        elif ap[0].data[:2] != b"\xff\xd8": r.append("cover not JPEG")
        else:
            sz = img_size(ap[0].data)
            if not sz or sz[0] != sz[1]: r.append(f"cover not square {sz}")
        errs += [(f.name, x) for x in r]
    if not is_ascii(d.name): errs.append((d.name, "non-ASCII folder name"))
    meta = parse_folder(d)
    if meta and plan["apple"] and has_artist(d.name.split("_", 1)[1].rsplit("_", 1)[0], meta[0], plan["name"] if plan["apple"] else ""):
        errs.append((d.name, "folder album part contains artist name"))
    shared = {k: set() for k in ("TALB", "TPE1", "TPE2", "TDRC", "APIC")}
    for f in good:
        try: t = ID3(f)
        except Exception: continue
        for k in shared:
            v = t.getall(k)
            shared[k].add(v[0].data if k == "APIC" and v else (str(v[0]) if v else None))
    for k, v in shared.items():
        if len(v) > 1: errs.append((d.name, f"{k} differs between files"))
    for n, fs in nums.items():
        if len(fs) > 1: errs.append((", ".join(fs), f"duplicate track {n}"))
    missing = [i for i in range(1, total + 1) if i not in nums]
    if missing:
        if plan["apple"]: warns.append((d.name, f"PARTIAL: missing Apple tracks {missing}"))
        else: errs.append((d.name, f"missing track numbers {missing}"))
    return errs, warns, corrupt

def lookup_folder(d):
    meta = parse_folder(d)
    if not meta: return None, None
    try: apple, _ = apple_album(meta[0], APPLE_ID or meta[1], meta[2])
    except Exception as e: apple = None; log(f"  Apple lookup error: {e}")
    return meta, apple

APPLE_ID = None  # --apple-id: force this Apple album for --fix/--fill-missing
YT = None  # (ytdlp, ffmpeg) when downloads allowed in --fix

def fix_mode(roots, ffmpeg, summary):
    for root in roots:
        for d in album_dirs(root):
            begin_album()
            try:
                log(f"\n=== {d.name}")
                meta, apple = lookup_folder(d)
                if not meta:
                    summary.append((d.name, "FAILED", "folder must be Artist_Album_Year", False, str(d))); log("  skipped"); continue
                artist, album, year = meta
                if YT and any(not is_valid(f) for f in mp3s(d)): repair_folder(d, *YT, fill_all=False)
                if apple: log(f"  Apple: {apple['name']} - {len(apple['tracks'])} songs")
                else: log("  Not found on Apple Music (search + artist catalog) -> fallback check")
                st, note, ok, d = process_folder(d, artist, album, year, apple, ffmpeg)
                summary.append((d.name, st, note, ok, str(d)))
            finally: end_album()
        clean_dotfiles(root)

def missing_for(d):
    meta, apple = lookup_folder(d)
    if not apple: return meta, None, []
    good = [f for f in mp3s(d) if is_valid(f)]
    pairs, _, _ = match_by_title(good, apple)
    if good and len(pairs) < 0.5 * len(good):
        log(f"  {d.name}: card has a different release than Apple's '{apple['name']}' - not filling"); return meta, None, []
    have = {i for _, i in pairs}
    return meta, apple, [i for i in range(len(apple["tracks"])) if i not in have]

def report_missing(roots):
    for root in roots:
        for d in album_dirs(root):
            begin_album()
            try:
                meta, apple, miss = missing_for(d)
                if apple and miss:
                    log(f"\n{d.name}: PARTIAL {len(apple['tracks']) - len(miss)}/{len(apple['tracks'])}, missing:")
                    for i in miss: log(f"    {i + 1:02d}. {apple['tracks'][i]}")
            finally: end_album()

def delete_corrupt(d):
    """Delete ONLY files that fail is_valid (0-byte / unreadable MP3). Returns their titles + track numbers."""
    clean_leftovers(d)
    out = []
    for f in mp3s(d):
        if is_valid(f): continue
        m = PREFIX.match(f.name)
        log(f"  delete CORRUPT: {f.name} ({f.stat().st_size} bytes)")
        import os as _os, unicodedata as _u
        for _n in _os.listdir(str(f.parent)):
            if _u.normalize('NFC', _n) == _u.normalize('NFC', f.name):
                try: _os.remove(_os.path.join(str(f.parent), _n))
                except FileNotFoundError: pass
        out.append((int(m.group(1)) if m else None, strip_prefix(f.stem)))
    return out

def yt_song(ytdlp, artist, title):
    """YouTube Music song search; returns (url, found_title) or (None, reason)."""
    data = ytj(ytdlp, "https://music.youtube.com/search?q=" + urllib.parse.quote(f"{artist} {title}") + "#songs") or {}
    ents = (data.get("entries") or [])[:8]
    for e in ents:
        t = e.get("title") or ""
        if song_sim(t, title) >= 0.85 and sig(t) == sig(title):
            return e.get("url") or f"https://music.youtube.com/watch?v={e.get('id')}", t
    return None, "no song result matched; top results: " + "; ".join((e.get("title") or "?") for e in ents[:4])

def yt_fallback(ytdlp, artist, title, ms):
    """Regular YouTube search when YT Music has no song; requires duration within 6s of Apple's."""
    if not ms: return None, None
    allowed = {w.lower() for w in BAD_VER.findall(title)}
    data = ytj(ytdlp, "ytsearch10:" + f"{artist} {title}") or {}
    for e in (data.get("entries") or [])[:10]:
        t = e.get("title") or ""
        if norm(title) not in norm(t) and song_sim(clean_title(t), clean_title(title)) < 0.6: continue
        if {w.lower() for w in BAD_VER.findall(t)} - allowed: continue
        dur = e.get("duration")
        if not dur or abs(dur - ms / 1000) > 6: continue
        log(f"  regular YouTube fallback: {t}")
        return e.get("url") or f"https://www.youtube.com/watch?v={e.get('id')}", t
    return None, None

def fetch_tracks(d, ytdlp, ffmpeg, artist, album, year, want, apple):
    """want = list of (track_no, title). Album playlists first (by title, any edition), then single-song search."""
    left = list(want)
    if apple:
        cands = yt_candidates(ytdlp, artist, apple["name"])
        log("  YT albums seen: " + ("; ".join(f"'{c['title']}' ({c['count']} tracks)" for c in cands) or "none"))
        for c in cands:
            idx = {}
            for n, t in left:
                best = max(range(len(c["tracks"])), key=lambda j: song_sim(c["tracks"][j], t), default=None)
                if best is not None and song_sim(c["tracks"][best], t) >= 0.85 and sig(c["tracks"][best]) == sig(t):
                    idx[(n, t)] = best + 1
            if not idx: continue
            log(f"  {len(idx)} missing track(s) found in YT album '{c['title']}'")
            ok, err = download(ytdlp, ffmpeg, c["url"], d, ",".join(str(j) for j in sorted(idx.values())), artist, album, year)
            if not ok: log(f"  yt-dlp error (some items may still have downloaded): {err}")
            have = {strip_prefix(f.stem) for f in mp3s(d) if is_valid(f)}
            left = [(n, t) for n, t in left if not any(song_sim(h, t) >= 0.85 for h in have)]
            if not left: return []
    for n, t in list(left):
        url, why = yt_song(ytdlp, artist, t)
        if not url:
            ms = None
            if apple and n and apple.get("ms") and n <= len(apple["ms"]): ms = apple["ms"][n - 1]
            url, _ = yt_fallback(ytdlp, artist, t, ms)
        if not url: log(f"  not found on YT Music or YouTube: {t} -> {why}"); continue
        ok, err = download(ytdlp, ffmpeg, url, d, None, artist, album, year, num=n or 99)
        if ok: left.remove((n, t))
        else: log(f"  yt-dlp error for '{t}': {err}")
    for n, t in left: log(f"  STILL MISSING: {t}")
    return left

BAD_VER = re.compile(r"\b(live|remix|cover|sped[ -]?up|slowed|karaoke|instrumental|acoustic|reverb|nightcore|8d)\b", re.I)

def yt_track(ytdlp, artist, title, ms=None):
    """By-track search: 'Artist Title' song results; prefer official artist, reject alt versions, check duration."""
    data = ytj(ytdlp, "https://music.youtube.com/search?q=" + urllib.parse.quote(f"{artist} {title}") + "#songs") or {}
    ents = (data.get("entries") or [])[:10]
    allowed = {w.lower() for w in BAD_VER.findall(title)}
    best, why = None, []
    for e in ents:
        t = e.get("title") or ""
        if song_sim(clean_title(t), clean_title(title)) < 0.8 and not title_match(t, title):
            why.append(f"{t} (title)"); continue
        bad = {w.lower() for w in BAD_VER.findall(t)} - allowed
        if bad: why.append(f"{t} ({'/'.join(bad)})"); continue
        dur = e.get("duration")
        if ms and dur and abs(dur - ms / 1000) > 10: why.append(f"{t} ({int(dur)}s vs {ms // 1000}s)"); continue
        ch = " ".join(str(e.get(k) or "") for k in ("channel", "uploader", "artist"))
        score = (song_sim(ch.replace(" - Topic", ""), artist) >= 0.8 or norm(artist) in norm(ch),
                 sig(t) == sig(title), song_sim(t, title))
        url = e.get("url") or f"https://music.youtube.com/watch?v={e.get('id')}"
        if best is None or score > best[0]: best = (score, url, t)
    if best: return best[1], best[2]
    u, t = yt_fallback(ytdlp, artist, title, ms)
    if u: return u, t
    return None, "no acceptable song result; seen: " + ("; ".join(why[:4]) or "none")

def apple_playlist(url):
    """(name, [(artist, title, album, ms)]) from a music.apple.com playlist page."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    h = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
    m = re.search(r'<script[^>]*id="serialized-server-data"[^>]*>(.*?)</script>', h, re.S)
    t = re.search(r"<title>(.*?)</title>", h, re.S)
    name = re.sub(r"\s*[-\u2013\u2014].*$", "", (t.group(1) if t else "Playlist")).replace("\u200e", "").strip() or "Playlist"
    out = []
    def walk(o):
        if isinstance(o, dict):
            if "title" in o and "duration" in o and (o.get("artistName") or o.get("subtitleLinks")):
                a = o.get("artistName") or o["subtitleLinks"][0].get("title")
                al = (o.get("tertiaryLinks") or [{}])[0].get("title", "")
                k = (a, o["title"], al, o.get("duration"))
                if k[:3] not in [x[:3] for x in out]: out.append(k)
            for v in o.values(): walk(v)
        elif isinstance(o, list):
            for v in o: walk(v)
    walk(json.loads(m.group(1)))
    og = re.search(r'<meta property="og:image" content="([^"]+)"', h)
    art = re.sub(r"/[^/]+$", "/600x600bb.jpg", og.group(1)) if og else None
    return name, out, art

def playlist_mode(ytdlp, ffmpeg, root, url, name=None):
    """One folder, one compilation album (Album=playlist name, Album Artist=Various Artists, real album in Comment) + .m3u."""
    from mutagen.id3 import ID3, TIT2, TPE1, TPE2, TALB, TRCK, TCMP, COMM, APIC
    pname, songs, art_url = apple_playlist(url)
    pname = name or pname
    cover = square_jpg(ffmpeg, fetch(art_url)) if art_url else None
    log(f"  playlist cover: {'OK' if cover else 'not found, keeping song art'}")
    N = len(songs); log(f"\n=== Playlist: {pname} - {N} songs")
    dest = root / safe(pname); dest.mkdir(parents=True, exist_ok=True)
    have = {int(m.group(1)) for f in mp3s(dest) for m in [PREFIX.match(f.name)] if m and is_valid(f)}
    missing = []
    for i, (artist, title, album, ms) in enumerate(songs, 1):
        if i in have: log(f"  {i:02d}. {title} already there"); continue
        u, info = yt_track(ytdlp, artist, title, ms)
        if not u: log(f"  {i:02d}. {title} NOT FOUND: {info}"); missing.append(f"{artist} - {title}"); continue
        log(f"  {i:02d}. {title} -> {info}")
        ok, err = download(ytdlp, ffmpeg, u, dest, None, artist, pname, "", num=i)
        if not ok: log(f"  yt-dlp error for '{title}': {err}"); missing.append(f"{artist} - {title}")
    files = {int(PREFIX.match(f.name).group(1)): f for f in mp3s(dest) if PREFIX.match(f.name) and is_valid(f)}
    lines = ["#EXTM3U"]
    for i, (artist, title, album, ms) in enumerate(songs, 1):
        f = files.get(i)
        if not f: continue
        tg = ID3(f)
        for k in ("TIT2", "TPE1", "TPE2", "TALB", "TRCK", "TCMP", "COMM", "TDRC", "TYER"): tg.delall(k)
        tg.add(TIT2(encoding=3, text=asc(title))); tg.add(TPE1(encoding=3, text=asc(artist)))
        tg.add(TPE2(encoding=3, text="Various Artists")); tg.add(TALB(encoding=3, text=pname))
        tg.add(TRCK(encoding=3, text=f"{i}/{N}")); tg.add(TCMP(encoding=3, text="1"))
        tg.add(COMM(encoding=3, lang="eng", desc="", text=f"From the album: {asc(album)}"))
        pics = tg.getall("APIC")
        if cover or pics:
            sq = cover or square_jpg(ffmpeg, pics[0].data)
            if sq: tg.delall("APIC"); tg.add(APIC(encoding=0, mime="image/jpeg", type=3, desc="", data=sq))
        tg.save(f, v2_version=3)
        new = dest / f"{i:02d}. {safe(asc(title))}.mp3"
        if new != f and not new.exists(): f.rename(new); f = new
        lines += [f"#EXTINF:{(ms or 0) // 1000},{asc(artist)} - {asc(title)}", f.name]
    if cover:
        for c in ("cover.jpg", "folder.jpg", "AlbumArt.jpg"): (dest / c).write_bytes(cover)
    (dest / f"{safe(pname)}.m3u").write_text("\n".join(lines) + "\n", encoding="utf-8")
    clean_dotfiles(dest)
    got = len(lines) // 2
    log(f"  playlist file: {dest / (safe(pname) + '.m3u')}")
    if missing: return (pname, f"PARTIAL {got}/{N}", "missing: " + "; ".join(missing), False)
    return (pname, "OK", f"{N} songs (playlist)", True)

def by_track(ytdlp, ffmpeg, root, artist, album, year, apple, dry):
    """Build the album song-by-song from Apple's tracklist. Returns a summary row."""
    N, found = apple["count"], []
    log(f"  by-track: searching {N} songs individually")
    for i, t in enumerate(apple["tracks"]):
        ms = (apple.get("ms") or [None] * N)[i]
        url, info = yt_track(ytdlp, apple["artist"] or artist, t, ms)
        if url: log(f"  {i+1:02d}. {t} -> {info} {url}"); found.append((i + 1, t, url))
        else: log(f"  {i+1:02d}. {t} NOT FOUND: {info}")
    missing = [t for t in apple["tracks"] if t not in {x[1] for x in found}]
    if dry:
        if missing: return (album, f"PARTIAL {len(found)}/{N} (dry)", "missing: " + "; ".join(missing), False)
        return (album, "OK (dry)", f"{N}/{N} by-track", True)
    dest = root / safe(f"{artist}_{album}_{year}")
    errs = []
    for n, t, url in found:
        ok, err = download(ytdlp, ffmpeg, url, dest, None, artist, apple["name"], year, num=n)  # same 403 retry logic
        if not ok: errs.append(t); log(f"  yt-dlp error for '{t}': {err}")
    files = mp3s(dest) if dest.exists() else []
    if not files: return (album, "FAILED", f"0/{N} downloaded by-track", False)
    retag(files, apple, artist, year, ffmpeg)
    clean_dotfiles(dest)
    st, note, okv, dest = process_folder(dest, artist, album, year, apple, ffmpeg)
    have = [strip_prefix(f.stem) for f in mp3s(dest) if is_valid(f)]
    missing = [t for t in apple["tracks"] if not any(song_sim(h, t) >= 0.85 or title_match(h, t) for h in have)]
    if missing: return (album, f"PARTIAL {N - len(missing)}/{N}", "missing: " + "; ".join(missing), False)
    return (album, st, note + " (by-track)", okv)

def repair_folder(d, ytdlp, ffmpeg, fill_all):
    """Delete corrupt files and re-download them; fill_all also fetches Apple tracks never downloaded."""
    gone = delete_corrupt(d)
    if not gone and not fill_all: return
    meta, apple = lookup_folder(d)
    if not meta: return
    artist, album, year = meta
    want = []
    if apple:
        good = [f for f in mp3s(d) if is_valid(f)]
        pairs, _, _ = match_by_title(good, apple)
        if good and len(pairs) < 0.5 * len(good): apple = None
        else:
            have = {i for _, i in pairs}
            if fill_all: want = [(i + 1, apple["tracks"][i]) for i in range(len(apple["tracks"])) if i not in have]
            else:
                for n, t in gone:
                    i = max(range(len(apple["tracks"])), key=lambda k: song_sim(t, apple["tracks"][k]))
                    if song_sim(t, apple["tracks"][i]) >= 0.6 and i not in have: want.append((i + 1, apple["tracks"][i]))
                    else: want.append((n, t))
    if not apple: want = [(n, t) for n, t in gone]
    if not want: return
    log(f"  re-downloading {len(want)} track(s): " + ", ".join(t for _, t in want))
    fetch_tracks(d, ytdlp, ffmpeg, artist, album, year, want, apple)

def fill_missing(roots, ytdlp, ffmpeg, summary):
    for root in roots:
        for d in album_dirs(root):
            begin_album()
            try:
                log(f"\n=== {d.name} (fill-missing)")
                repair_folder(d, ytdlp, ffmpeg, fill_all=True)
            finally: end_album()

LAST = Path.home() / ".albumdl_last.json"

def save_last(summary):
    try:  # merge: albums re-checked in this run replace their old entries
        try: old = json.loads(LAST.read_text(encoding="utf-8"))
        except Exception: old = []
        new = [{"album": x[0], "status": x[1], "note": x[2], "ok": x[3],
                "path": x[4] if len(x) > 4 else ""} for x in summary]
        keys = {e["album"] for e in new} | {e["path"] for e in new}
        old = [e for e in old if e["album"] not in keys and e["path"] not in keys and Path(e["path"]).exists()]
        LAST.write_text(json.dumps(old + new, indent=1), encoding="utf-8")
        log(f"(run summary saved to {LAST})")
    except OSError: pass

def problem_paths(root):
    try: data = json.loads(LAST.read_text(encoding="utf-8"))
    except Exception: sys.exit(f"No previous run found ({LAST}). Run --fix on the card first.")
    root = Path(root).expanduser().resolve()
    out = []
    for x in data:
        if x["status"] in ("OK", "OK (no Apple)") or not x.get("path"): continue
        p = Path(x["path"])
        if root not in p.resolve().parents and p.resolve() != root: continue
        if p.exists(): out.append(p)
        else: log(f"  (previous problem folder no longer exists: {p})")
    return out

def print_summary(summary):
    log("\n%-45s %-17s %s" % ("ALBUM", "STATUS", "NOTE"))
    for x in summary: log("%-45s %-17s %s" % (x[0][:45], x[1], x[2]))
    eject_verdict(bool(summary) and all(x[3] for x in summary))

def eject_verdict(ok):
    log("\n" + ("SAFE TO EJECT" if ok else "NOT SAFE TO EJECT - fix the problems listed above"))

REQ = {"TIT2": "title", "TPE1": "artist", "TPE2": "album artist", "TALB": "album", "TDRC": "year", "TRCK": "track"}

def audit_mode(root):
    from mutagen.id3 import ID3
    log("%-50s %5s %8s %6s %9s" % ("FOLDER", "FILES", "BADTAGS", "NOART", "NONSQUARE"))
    for d in album_dirs(root):
        fs = mp3s(d); bad = noart = nonsq = 0; details = []
        for f in fs:
            try: t = ID3(f)
            except Exception: t = {}
            miss = [v for k, v in REQ.items() if not (t.getall(k) if t else None)]
            if miss: bad += 1; details.append(f"    {f.name}: missing {', '.join(miss)}")
            ap = [x for x in t.getall("APIC")] if t else []
            if not ap: noart += 1
            else:
                sz = img_size(ap[0].data)
                if not sz or sz[0] != sz[1]: nonsq += 1
        log("%-50s %5d %8d %6d %9d" % (d.name[:50], len(fs), bad, noart, nonsq))
        for x in details: log(x)

def clean_dotfiles(root):
    root = Path(root)
    if platform.system() == "Darwin" and shutil.which("dot_clean"):
        vol = root
        if str(root).startswith("/Volumes/"): vol = Path("/Volumes") / root.parts[2]
        run(["dot_clean", "-m", str(vol)], check=False)
    n = 0
    for p in root.rglob("._*"):
        try: p.unlink(); n += 1
        except OSError: pass
    return n

# ---------- main ----------
def parse_lines(lines):
    out = []
    for ln in lines:
        ln = ln.strip()
        if not ln or ln.startswith("#"): continue
        parts = [x.strip() for x in ln.split("|")]
        if len(parts) != 3: log(f"Skipping bad line (need Artist | Album | Year): {ln}"); continue
        out.append(tuple(parts))
    return out

CFG = Path.home() / ".albumdl.json"

def ask(prompt):
    try: return input(prompt).strip()
    except EOFError: return ""

def interactive(dest, dry):
    try: last = json.loads(CFG.read_text(encoding="utf-8")).get("dest", "")
    except Exception: last = ""
    if not dest:
        d = ask(f"Destination Music folder [{last}]: ").strip('"') or last
        if not d: sys.exit("No destination given.")
        dest = d
    try: CFG.write_text(json.dumps({"dest": dest}), encoding="utf-8")
    except OSError: pass
    lines = []
    while True:
        ar = ask("Artist (blank = done): ")
        if not ar: break
        al = ask("Album: "); yr = ask("Year: ")
        if al and yr: lines.append(f"{ar} | {al} | {yr}")
        else: print("  Album and Year required; skipped.")
    if not lines: sys.exit("No albums entered.")
    if not dry: dry = ask("Dry run first? [y/N]: ").lower().startswith("y")
    return lines, dest, dry

SINGLES = []  # apple-style dicts for single songs picked with 's'

def search_itunes(text):
    """Albums matching free text, plus albums of matching songs. Returns (albums, songs)."""
    def q(entity, limit):
        return http_json("https://itunes.apple.com/search?" + urllib.parse.urlencode(
            {"term": text, "entity": entity, "limit": limit, "country": "US"})).get("results", [])
    albs, seen = [], set()
    songs = [r for r in q("song", 15) if r.get("wrapperType") == "track"]
    for r in q("album", 15) + songs:
        cid = r.get("collectionId")
        if not cid or cid in seen: continue
        seen.add(cid); albs.append(r)
    return albs, songs

def _tags(r):
    nm, t = r.get("collectionName", ""), []
    if r.get("collectionArtistName") == "Various Artists" or re.search(r"\b(greatest hits|best of|collection|essential|number ones|anthology)\b", nm, re.I): t.append("compilation")
    if re.search(r"deluxe|expanded|anniversary|bonus", nm, re.I): t.append("deluxe")
    if re.search(r"-\s*single\b", nm, re.I) or r.get("trackCount", 0) <= 3: t.append("single")
    if r.get("collectionExplicitness") == "cleaned": t.append("clean")
    return f" [{', '.join(t)}]" if t else ""

def album_line(r):
    return f"{asc(r.get('artistName', ''))} | {asc(r.get('collectionName', ''))} | {(r.get('releaseDate') or '')[:4]}"

def search_pick(text, pick=None):
    """Print numbered results; return 'Artist | Album | Year' lines picked (singles go to SINGLES)."""
    try: albs, songs = search_itunes(text)
    except Exception as e: log(f"iTunes search failed: {e}"); return []
    if not albs: log(f"No results for '{text}'."); return []
    print(f"\nResults for '{text}':")
    for i, r in enumerate(albs, 1):
        print(f"  {i:2}. {asc(r.get('artistName',''))} - {asc(r.get('collectionName',''))} "
              f"({(r.get('releaseDate') or '')[:4]}, {r.get('trackCount','?')} tracks){_tags(r)}")
    if pick is None:
        if not sys.stdin.isatty(): return []
        pick = ask("Pick a number (comma-separated for several, s to also download a single song, Enter to cancel): ")
    out = []
    for tok in [x.strip() for x in str(pick).split(",") if x.strip()]:
        if tok.lower() == "s":
            if not songs: print("  no song results for that search"); continue
            for i, r in enumerate(songs, 1):
                print(f"  s{i:<2} {asc(r.get('trackName',''))} - {asc(r.get('artistName',''))} (on {asc(r.get('collectionName',''))}, {(r.get('releaseDate') or '')[:4]})")
            sp = ask("Song number(s), comma-separated (Enter = none): ") if sys.stdin.isatty() else ""
            for t in [x.strip().lstrip("sS") for x in sp.split(",") if x.strip()]:
                if t.isdigit() and 1 <= int(t) <= len(songs):
                    r = songs[int(t) - 1]
                    SINGLES.append({"name": asc(r["collectionName"]), "artist": asc(r["artistName"]), "id": r["collectionId"],
                                    "count": 1, "tracks": [asc(r["trackName"])], "ms": [r.get("trackTimeMillis")],
                                    "year": (r.get("releaseDate") or "")[:4], "genre": r.get("primaryGenreName", ""),
                                    "art": (r.get("artworkUrl100") or "").replace("100x100bb", "600x600bb")})
                    print(f"  + single: {SINGLES[-1]['tracks'][0]}")
        elif tok.isdigit() and 1 <= int(tok) <= len(albs):
            out.append(album_line(albs[int(tok) - 1])); print(f"  + {out[-1]}")
        else: print(f"  ignored '{tok}'")
    return out

def ask_dest(dest):
    try: last = json.loads(CFG.read_text(encoding="utf-8")).get("dest", "")
    except Exception: last = ""
    if not dest and sys.stdin.isatty():
        dest = ask(f"Destination Music folder [{last or 'auto-detect'}]: ").strip('"') or last
    if dest:
        try: CFG.write_text(json.dumps({"dest": dest}), encoding="utf-8")
        except OSError: pass
    return dest

def main():
    ap = argparse.ArgumentParser(description="Download full albums from YouTube Music as MP3, verified against Apple Music.")
    ap.add_argument("albums", nargs="*", help='"Artist | Album | Year" (repeatable)')
    ap.add_argument("-d", "--dest", help="Target Music folder, e.g. /Volumes/DUMBPHONE/Music or E:\\Music")
    ap.add_argument("-f", "--file", help="Text file with one 'Artist | Album | Year' per line")
    ap.add_argument("--dry-run", action="store_true", help="Search and verify only; download nothing")
    ap.add_argument("--fix", nargs="+", metavar="FOLDER", help="Retag/rename album folder(s) or a Music root, then verify")
    ap.add_argument("--audit", nargs="+", metavar="FOLDER", help="Report missing tags/art and non-square art (read-only)")
    ap.add_argument("--report-missing", nargs="+", metavar="FOLDER", help="List missing Apple tracks of partial albums (read-only)")
    ap.add_argument("--fill-missing", nargs="+", metavar="FOLDER", help="Download only missing tracks, then fix + verify")
    ap.add_argument("--only-problems", metavar="MUSIC_ROOT", help="Re-run --fix only on albums not OK in the last run")
    ap.add_argument("--fix-art", nargs="+", metavar="PATH", help="Re-embed cover as 300x300 baseline JPEG (Music root or one album folder)")
    ap.add_argument("--by-track", action="store_true", help="Build albums song-by-song from Apple's tracklist (auto on YT album MISMATCH)")
    ap.add_argument("--search", metavar="TEXT", help="Search Apple Music (albums + songs), pick by number, then download")
    ap.add_argument("--pick", metavar="N[,N]", help="With --search: pick result number(s) without prompting")
    ap.add_argument("--apple-id", help="Apple album id or link to use for --fix/--fill-missing (e.g. a Bonus edition)")
    ap.add_argument("--playlist", metavar="APPLE_URL", help="Download an Apple Music playlist as one compilation folder + .m3u")
    ap.add_argument("--playlist-name", help="Folder/album name for --playlist")
    ap.add_argument("--update", action="store_true", help="Run yt-dlp -U first")
    a = ap.parse_args()
    global APPLE_ID
    APPLE_ID = a.apple_id
    if sys.platform == "darwin" and shutil.which("caffeinate"):  # keep the Mac awake for the whole run
        subprocess.Popen(["caffeinate", "-dimsu", "-w", str(os.getpid())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if a.fix_art:
        need_mutagen()
        ff = find_tool("ffmpeg")
        if not ff: log("ffmpeg not found"); sys.exit(1)
        sys.exit(0 if fix_art([Path(x).expanduser() for x in a.fix_art], ff) else 1)
    if a.audit or a.fix or a.report_missing or a.fill_missing or a.only_problems:
        need_mutagen()
        P = lambda xs: [Path(x).expanduser() for x in xs]
        if a.audit:
            for r in P(a.audit): audit_mode(r)
        if a.report_missing: report_missing(P(a.report_missing))
        summ, targets = [], []
        if a.only_problems:
            targets = problem_paths(a.only_problems)
            log(f"Re-checking {len(targets)} album(s) from the last run that were not OK")
            if not targets: log("Nothing to do - last run had no problem albums."); return
        if a.fix: targets += P(a.fix)
        global YT
        if a.fill_missing or ((targets or a.fix) and find_tool("yt-dlp") and find_tool("ffmpeg")):
            YT = need_tools(a.update)  # enables delete+redownload of CORRUPT files
        if a.fill_missing:
            fill_missing(P(a.fill_missing), *YT, summ)
            targets += P(a.fill_missing)
        if targets: fix_mode(targets, YT[1] if YT else find_tool("ffmpeg"), summ)
        if summ:
            print_summary(summ); save_last(summ)
        return
    lines = list(a.albums)
    if a.search:
        lines += search_pick(a.search, a.pick)
        if not lines and not SINGLES: return
    elif not lines and not a.file and not a.playlist:
        while True:
            t = ask("Search (Enter = done): ")
            if not t: break
            lines += search_pick(t)
        if not lines and not SINGLES: sys.exit("Nothing picked.")
    if (a.search or not a.albums) and not a.file and not a.playlist: a.dest = ask_dest(a.dest)
    if a.file: lines += Path(a.file).read_text(encoding="utf-8").splitlines()
    if not a.dest: ap.error("--dest is required")
    jobs = parse_lines(lines)
    if not jobs and not SINGLES and not a.playlist: ap.error("no albums given")
    ytdlp, ffmpeg = need_tools(a.update)
    if not a.dry_run: need_mutagen()
    root = Path(a.dest).expanduser()
    if a.playlist:
        root.mkdir(parents=True, exist_ok=True)
        summ = [playlist_mode(ytdlp, ffmpeg, root, a.playlist, a.playlist_name)]
        print_summary(summ); return
    if not a.dry_run: root.mkdir(parents=True, exist_ok=True)
    summary = []
    for artist, album, year in jobs:
        log(f"\n=== {artist} | {album} | {year}")
        try: apple, alts = apple_album(artist, album, year)
        except Exception as e: summary.append((album, "FAILED", f"Apple lookup error: {e}", False)); continue
        if not apple:
            log("  Apple Music: no exact title match. Apple returned:", *[f"\n    - {x}" for x in alts])
            summary.append((album, "MISMATCH", "not found on Apple - nothing downloaded", False)); continue
        log(f"  Apple: {apple['name']} ({apple['year']}) - {apple['count']} songs")
        if a.by_track:
            summary.append(by_track(ytdlp, ffmpeg, root, artist, album, year, apple, a.dry_run)); continue
        q_album = apple["name"] if (album.strip().isdigit() or "apple.com" in album) else album
        cands = yt_candidates(ytdlp, apple.get("artist") or artist, q_album)
        c, items, how = pick(cands, apple, q_album)
        if not c:
            log("  No confident YouTube Music match. Candidates:")
            for x in cands: log(f"    - {x['title']} ({x['count']} songs) {x['url']}")
            log("  falling back to by-track mode")
            summary.append(by_track(ytdlp, ffmpeg, root, artist, album, year, apple, a.dry_run)); continue
        log(f"  YT match ({how}): {c['title']} ({c['count']} songs){' items ' + items if items else ''}\n  {c['url']}")
        if a.dry_run:
            summary.append((album, "OK (dry)", f"{apple['count']}/{apple['count']} {c['title']}", True)); continue
        dest = root / safe(f"{artist}_{album}_{year}")
        ok, err = download(ytdlp, ffmpeg, c["url"], dest, items, artist, apple["name"], year)
        files = mp3s(dest) if dest.exists() else []
        if not ok and not files:
            summary.append((album, "FAILED", f"0/{apple['count']} {err}", False)); continue
        got = [strip_prefix(f.stem) for f in files]
        r = titles_match_ratio(got, apple["tracks"])
        if r < 0.8:
            shutil.rmtree(dest, ignore_errors=True)
            summary.append((album, "MISMATCH", f"only {r:.0%} titles matched Apple; folder deleted", False)); continue
        retag(files, apple, artist, year, ffmpeg)
        clean_dotfiles(dest)
        st, note, okv, dest = process_folder(dest, artist, album, year, apple, ffmpeg)
        if not ok: st, note, okv = "FAILED", f"yt-dlp: {err}; {note}", False
        summary.append((album, st, note, okv))
    for sg in SINGLES:
        log(f"\n=== single: {sg['artist']} - {sg['tracks'][0]} (from {sg['name']})")
        summary.append(by_track(ytdlp, ffmpeg, root, sg["artist"], sg["name"], sg["year"], sg, a.dry_run))
    if not a.dry_run and root.exists():
        n = clean_dotfiles(root); log(f"\nCleaned {n} ._ files")
    print_summary(summary) if not a.dry_run else [log(f"{x[0]:<45} {x[1]:<15} {x[2]}") for x in summary]


if __name__ == "__main__":
    main()


#!/usr/bin/env python3
"""albumq: persistent single-terminal album pipeline. Python 3.9+, stdlib only.

No runtime import of albumdl, no automatic package installs, no existing music
replacement. See ALBUMQ.md for queue format, recovery and safety limitations.
"""
import argparse
import concurrent.futures as futures
import contextlib
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import tempfile
import time
import unicodedata
import urllib.parse
import urllib.request
import uuid

SIGNIFICANT = ["deluxe", "bonus", "live", "acoustic", "greatest hits", "best of", "anniversary",
               "expanded", "edition", "collection", "remix", "sessions", "unplugged", "demos", "instrumental",
               "essential", "anthology", "box", "studio albums", "complete", "cappella", "capella", "extended", "radio edit", "version", "demo", "mix", "slowed", "sped up", "reprise", "interlude"]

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


def safe(s):
    s = asc(s).replace(":", "-")
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", s)
    return re.sub(r"\s+", " ", s).strip()[:240].rstrip(".").strip() or "_"


PRINT_LOCK = threading.Lock()

def event(label, text):
    with PRINT_LOCK:
        print(time.strftime('%H:%M:%S %Z') + ' ' + label + ' ' + ' '.join(str(text).split()), flush=True)


def execute(cmd, timeout=180):
    """Capture noise; bound and reap the entire yt-dlp/ffmpeg process group."""
    p = subprocess.Popen([str(x) for x in cmd], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding='utf-8',
                         errors='replace', start_new_session=True)
    try:
        stdout, stderr = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.communicate()
        raise
    return subprocess.CompletedProcess(cmd, p.returncode, stdout, stderr)


def http(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'albumq/1.0'})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                return r.read()
        except Exception as e:
            # Client misses will not appear on retry; let the caller try the next URL.
            if isinstance(e, urllib.request.HTTPError) and e.code in (400, 403, 404, 410, 451):
                raise
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))


def first_http(urls):
    """Fetch the first working URL so a 404 thumbnail size is not fatal."""
    urls = [u for u in urls if u]
    last = None
    for url in urls:
        try:
            return http(url)
        except Exception as e:
            last = e
    if last is not None:
        raise last
    raise RuntimeError('official cover art unavailable')


def validate_yt_url(value):
    parsed = urllib.parse.urlparse(value)
    if (parsed.scheme != 'https' or parsed.netloc != 'music.youtube.com'
            or parsed.fragment):
        raise ValueError('--yt requires an https://music.youtube.com album URL')
    browse = re.fullmatch(r'/browse/MPRE[A-Za-z0-9_-]+', parsed.path)
    lists = urllib.parse.parse_qs(parsed.query).get('list', [])
    playlist = (parsed.path == '/playlist' and len(lists) == 1
                and re.fullmatch(r'OLAK[A-Za-z0-9_-]+', lists[0]))
    if not (browse or playlist):
        raise ValueError('--yt must be a browse/MPRE or playlist?list=OLAK album URL')
    return value


def track_yt_video_id(value):
    parsed = urllib.parse.urlparse(value)
    host = parsed.netloc.lower()
    if host.startswith('www.'):
        host = host[4:]
    if host in ('youtube.com', 'music.youtube.com') and parsed.path == '/watch':
        ids = urllib.parse.parse_qs(parsed.query).get('v', [])
        return ids[0] if len(ids) == 1 else None
    if host == 'youtu.be':
        ident = parsed.path.strip('/')
        return ident if ident and '/' not in ident else None
    return None


def validate_track_yt_url(value):
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme != 'https' or parsed.fragment:
        raise ValueError('--track-yt requires an https YouTube watch URL')
    ident = track_yt_video_id(value)
    if not ident or not re.fullmatch(r'[A-Za-z0-9_-]{11}', ident):
        raise ValueError('--track-yt must be a youtube.com/watch, youtu.be, or music.youtube.com/watch video URL')
    return value


def parse_track_yt(value):
    if '=' not in value:
        raise ValueError('--track-yt requires Track Title=URL')
    title, url = value.split('=', 1)
    title, url = title.strip(), url.strip()
    if not title or not url:
        raise ValueError('--track-yt requires Track Title=URL')
    return title, validate_track_yt_url(url)


def resolve_track_yt(apple, pairs):
    """Map --track-yt titles onto official Apple slots and exact video entries."""
    mapping = {}
    for title, url in pairs or []:
        url = validate_track_yt_url(url)
        num = re.fullmatch(r'#?(\d+)', title)
        if num and 1 <= int(num.group(1)) <= len(apple['tracks']):
            exact = [int(num.group(1)) - 1]
        else:
            exact = [i for i, t in enumerate(apple['tracks']) if title_match(title, t)]
        close = [i for i, t in enumerate(apple['tracks'])
                 if song_sim(title, t) >= .8 and sig(title) == sig(t)]
        if len(exact) == 1:
            index = exact[0]
        elif not exact and len(close) == 1:
            index = close[0]
        else:
            raise Mismatch('--track-yt title did not uniquely match an official Apple track (use #N track number): ' + title)
        if index in mapping:
            raise Mismatch('--track-yt named the same Apple track twice: ' + apple['tracks'][index])
        mapping[index] = {'url': url, 'id': track_yt_video_id(url), 'title': apple['tracks'][index]}
    return mapping


def parse_line(line, default_dest=None):
    parts = [p.strip() for p in line.strip().split('|')]
    if len(parts) < 3 or not all(parts[:3]):
        raise ValueError('need Artist | AppleId | Year')
    artist, apple_id, year = parts[:3]
    if not re.fullmatch(r'\d{4}', year):
        raise ValueError('Year must have four digits')
    dest, by_track, fill_missing, yt_url, track_yt = default_dest, False, False, None, []
    for option in parts[3:]:
        if option == '--by-track':
            by_track = True
        elif option == '--fill-missing':
            fill_missing = True
        elif option.startswith('--yt '):
            yt_url = validate_yt_url(option[len('--yt '):].strip())
        elif option.startswith('--track-yt '):
            track_yt.append(list(parse_track_yt(option[len('--track-yt '):].strip())))
        elif option.startswith('--dest '):
            raw = option[len('--dest '):].strip()
            # Accept raw paths with spaces and shell-quoted paths equally.
            if raw[:1] in ('"', "'"):
                values = shlex.split(raw)
                if len(values) != 1:
                    raise ValueError('invalid quoted destination')
                raw = values[0]
            if not raw:
                raise ValueError('empty destination')
            dest = raw
        else:
            raise ValueError('unknown option: ' + option)
    if re.fullmatch(r'(?i)none|yt', apple_id):
        apple_id = apple_id.lower()
        if not yt_url:
            raise ValueError('AppleId none/yt requires an explicit --yt album URL')
    elif not re.fullmatch(r'\d{8,}', apple_id):
        raise ValueError('AppleId must be the numeric Apple album ID or none/yt with --yt')
    return {'artist': artist, 'apple_id': apple_id, 'year': year,
            'dest': str(Path(dest).expanduser().resolve()) if dest else None,
            'by_track': by_track, 'fill_missing': fill_missing, 'yt_url': yt_url,
            'track_yt': track_yt}


class Store:
    """SQLite is the queue, active journal, completed archive and metadata cache.

    An append-only text inbox is imported by byte offset in the same transaction
    as the jobs. Partial final lines wait for their newline. Never truncate it.
    """
    def __init__(self, queue, state=None):
        self.queue = Path(queue).expanduser().resolve()
        self.path = Path(state).expanduser().resolve() if state else self.queue.with_suffix('.sqlite3')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as c:
            c.executescript('''
                CREATE TABLE IF NOT EXISTS jobs (
                  id TEXT PRIMARY KEY, line TEXT, spec TEXT, status TEXT,
                  result TEXT, created REAL, updated REAL);
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, value TEXT, stamp REAL);
            ''')

    @contextlib.contextmanager
    def db(self):
        c = sqlite3.connect(str(self.path), timeout=30)
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA synchronous=FULL')
        try:
            with c:
                yield c
        finally:
            c.close()

    def ingest(self, default_dest):
        self.queue.parent.mkdir(parents=True, exist_ok=True)
        self.queue.touch(exist_ok=True)
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            row = c.execute("SELECT value FROM meta WHERE key='inbox'").fetchone()
            previous = json.loads(row[0]) if row else {}
            with self.queue.open('rb') as f:
                st = os.fstat(f.fileno())
                identity = [st.st_dev, st.st_ino]
                offset = previous.get('offset', 0)
                if previous.get('identity') != identity or st.st_size < offset:
                    offset = 0
                f.seek(offset)
                data = f.read()
            consumed = 0
            for raw in data.splitlines(keepends=True):
                if not raw.endswith(b'\n'):
                    break
                consumed += len(raw)
                line = raw.decode('utf-8', 'replace').strip()
                if not line or line.startswith('#'):
                    continue
                jid = uuid.uuid4().hex
                result, status = None, 'queued'
                try:
                    spec = parse_line(line, default_dest)
                    if not spec['dest']:
                        raise ValueError('no destination: use start --dest or per-line --dest')
                except ValueError as e:
                    spec, status = {}, 'done'
                    result = json.dumps({'album': line, 'status': 'FAILED', 'note': str(e), 'ok': False})
                now = time.time()
                c.execute('INSERT INTO jobs VALUES (?,?,?,?,?,?,?)',
                          (jid, line, json.dumps(spec), status, result, now, now))
            c.execute('INSERT OR REPLACE INTO meta VALUES (?,?)',
                      ('inbox', json.dumps({'identity': identity, 'offset': offset + consumed})))

    def rows(self, status=None):
        with self.db() as c:
            return [dict(r) for r in c.execute('SELECT * FROM jobs' +
                    (' WHERE status=?' if status else '') + ' ORDER BY created,id',
                    (status,) if status else ())]

    def set_status(self, jid, status, result=None):
        with self.db() as c:
            c.execute('UPDATE jobs SET status=?,result=?,updated=? WHERE id=?',
                      (status, json.dumps(result) if result else None, time.time(), jid))

    def recover(self):
        with self.db() as c:
            c.execute("UPDATE jobs SET status='queued' WHERE status='active'")

    def cached(self, key, ttl, load):
        with self.db() as c:
            row = c.execute('SELECT value,stamp FROM cache WHERE key=?', (key,)).fetchone()
        if row and time.time() - row[1] < ttl:
            return json.loads(row[0])
        value = load()
        if value is not None:
            with self.db() as c:
                c.execute('INSERT OR REPLACE INTO cache VALUES (?,?,?)',
                          (key, json.dumps(value), time.time()))
        return value

    def export_results(self, path):
        # Append once per job; recover a crash between journal commit and append.
        # Lock the log so separate queue files can safely share it.
        import fcntl
        path = Path(path).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a+', encoding='utf-8') as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.seek(0)
            content = f.read()
            seen = set()
            for line in content.splitlines():
                try:
                    seen.add(json.loads(line).get('job'))
                except (ValueError, AttributeError):
                    pass  # preserve interrupted rows; append a complete repair
            f.seek(0, 2)
            if content and not content.endswith('\n'):
                f.write('\n')
            for r in self.rows('done'):
                if r['id'] not in seen:
                    result = json.loads(r['result'])
                    f.write(json.dumps(dict(result, job=r['id']), ensure_ascii=True) + '\n')
            f.flush()
            os.fsync(f.fileno())


class Mismatch(Exception):
    pass


def apple_page(cid):
    page = http('https://music.apple.com/us/album/x/' + str(cid)).decode('utf-8', 'replace')
    m = re.search(r'<script[^>]*id="serialized-server-data"[^>]*>(.*?)</script>', page, re.S)
    if not m:
        raise Mismatch('Apple page has no official tracklist')
    tracks = {}
    def walk(obj):
        if isinstance(obj, dict):
            if obj.get('trackNumber') and obj.get('title'):
                key = (obj.get('discNumber') or 1, obj['trackNumber'])
                value = (asc(obj['title']), obj.get('duration'))
                if key in tracks and tracks[key][0] != value[0]:
                    raise Mismatch('ambiguous Apple page tracklist')
                tracks[key] = value
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)
    walk(json.loads(m.group(1)))
    return [tracks[k] for k in sorted(tracks)]


def load_apple(cid):
    # Catalog trackCount may include unavailable bonus tracks. The official
    # songs actually returned are authoritative, not the advertised total.
    data = json.loads(http('https://itunes.apple.com/lookup?id=' + str(cid) + '&entity=song&country=US'))
    collections = [r for r in data.get('results', []) if r.get('wrapperType') == 'collection'
                   or r.get('collectionName') and not r.get('trackName')]
    if not collections:
        raise Mismatch('Apple ID not found')
    info = collections[0]
    if str(info.get('collectionId')) != str(cid) or not info.get('collectionName'):
        raise Mismatch('Apple did not return the requested collection ID')
    songs = sorted([r for r in data.get('results', []) if r.get('wrapperType') == 'track'
                    and r.get('trackName')], key=lambda r: (r.get('discNumber', 1), r.get('trackNumber', 0)))
    tracks = [(asc(r['trackName']), r.get('trackTimeMillis')) for r in songs]
    if not tracks:
        tracks = apple_page(cid)  # official page fallback only when no lookup songs
    if not tracks:
        raise Mismatch('no official Apple tracks returned')
    if info.get('trackCount') and info['trackCount'] != len(tracks):
        event('APPLE-NOTE', 'catalog advertises %s; using %s actual official tracks' % (info['trackCount'], len(tracks)))
    return {'name': asc(info['collectionName']), 'artist': asc(info.get('artistName', '')),
            'id': str(cid), 'count': len(tracks), 'tracks': [t[0] for t in tracks],
            'ms': [t[1] for t in tracks], 'genre': asc(info.get('primaryGenreName', '')),
            'year': (info.get('releaseDate') or '')[:4],
            'art': (info.get('artworkUrl100') or '').replace('100x100bb', '600x600bb')}


def candidate(info, url):
    entries = [e for e in info.get('entries') or [] if e]
    return {'url': url, 'title': info.get('title') or info.get('playlist_title') or '',
            'count': info.get('playlist_count') or len(entries),
            'tracks': [e.get('title') or '' for e in entries], 'entries': entries}


def is_yt_only(spec):
    return str(spec.get('apple_id') or '').lower() in ('none', 'yt')


def _yt_text(value):
    if isinstance(value, list):
        value = value[0] if value else ''
    return str(value or '').strip()


def yt_art_urls(info):
    """Album cover candidates, largest first. maxresdefault often 404s; callers fall back."""
    found = []
    seen = set()
    def add(url, width=0):
        if not url or url in seen:
            return
        seen.add(url)
        found.append((url, width or 0))
    for thumb in info.get('thumbnails') or []:
        if thumb:
            add(thumb.get('url'), thumb.get('width') or 0)
    add(info.get('thumbnail'))
    found.sort(key=lambda item: item[1], reverse=True)
    return [url for url, _ in found]


def yt_art_url(info):
    urls = yt_art_urls(info)
    return urls[0] if urls else ''


def yt_album_title(info):
    name = _yt_text(info.get('album') or info.get('title') or info.get('playlist_title'))
    name = re.sub(r'^album\s*[-–:]\s*', '', name, flags=re.I).strip()
    return asc(name) or 'Unknown Album'


def yt_album_artist(info, requested):
    raw = _yt_text(info.get('artist') or info.get('album_artist') or info.get('channel') or info.get('uploader'))
    raw = re.sub(r'\s*-\s*Topic$', '', raw).strip()
    if not raw:
        for entry in info.get('entries') or []:
            if not entry:
                continue
            raw = _yt_text(entry.get('artist') or entry.get('album_artist') or entry.get('uploader') or entry.get('channel'))
            raw = re.sub(r'\s*-\s*Topic$', '', raw).strip()
            if raw:
                break
    return asc(raw) if raw else asc(requested)


def yt_track_title(entry, index):
    raw = _yt_text(entry.get('track') or entry.get('title'))
    cleaned = clean_title(raw)
    return asc(cleaned or raw) or ('Track %s' % (index + 1))


def yt_album_metadata(info, url, spec):
    entries = [e for e in (info.get('entries') or []) if e]
    if not entries:
        raise Mismatch('forced YT album returned no tracks')
    tracks, ms = [], []
    for i, entry in enumerate(entries):
        tracks.append(yt_track_title(entry, i))
        duration = entry.get('duration')
        ms.append(int(float(duration) * 1000) if duration else None)
    art_urls = yt_art_urls(info)
    return {'name': yt_album_title(info), 'artist': yt_album_artist(info, spec['artist']),
            'id': 'none', 'count': len(tracks), 'tracks': tracks, 'ms': ms, 'genre': '',
            'year': spec['year'], 'art': art_urls[0] if art_urls else '',
            'art_urls': art_urls, 'yt_only': True, 'url': url}


def strip_version_marks(s):
    """Drop live/acoustic/(etc) parentheticals so core titles can be compared."""
    def repl(m):
        inner = m.group(1).lower()
        return ' ' if any(k in inner for k in SIGNIFICANT) else m.group(0)
    return re.sub(r'[\(\[]([^\)\]]*)[\)\]]', repl, s)


def forced_track_score(yt_title, apple_title):
    """Score an explicit --yt track against an official title.

    Brackets and parentheses are equivalent. Conflicting version tags (Live vs
    Acoustic) do not match. Matching version tags outrank a title that is
    missing the tag, so a Live YT track uniquely prefers the Live Apple slot.
    """
    yt_sig, ap_sig = sig(yt_title), sig(apple_title)
    if yt_sig and ap_sig and yt_sig != ap_sig:
        return 0.0
    core = song_sim(strip_version_marks(yt_title), strip_version_marks(apple_title))
    if core < .8:
        return 0.0
    if yt_sig == ap_sig:
        return 2.0 if core >= 1.0 else 1.0 + core
    return core


def album_title_match(a, b):
    # Harmless volume and punctuation aliases only. Removing delimiters (not
    # their contents) handles nested Apple subtitle brackets vs YT parentheses.
    a = re.sub(r'\bvolume\b', 'vol', a, flags=re.I)
    b = re.sub(r'\bvolume\b', 'vol', b, flags=re.I)
    return title_match(a, b) or title_match(re.sub(r'[()\[\]]', ' ', a),
                                          re.sub(r'[()\[\]]', ' ', b))


def pick(cands, apple):
    """Exact title/edition AND count AND ordered titles. No box-set subsets.

    The fallback's range pick accepted collections. This intentionally tightens
    it: a wrong edition/compilation is never an album substitute.
    """
    for c in cands:
        if (album_title_match(c['title'], apple['name']) and c['count'] == apple['count']
                and len(c['tracks']) == apple['count']
                and titles_match_ratio(c['tracks'], apple['tracks']) >= .9):
            return c
    return None


BAD_VER = re.compile(r'\b(live|remix|cover|sped[ -]?up|slowed|karaoke|instrumental|acoustic|reverb|nightcore|8d)\b', re.I)


def pick_track(entries, artist, title, ms):
    accepted = []
    allowed = {w.lower() for w in BAD_VER.findall(title)}
    for e in entries:
        t = e.get('title') or ''
        if song_sim(t, title) < .8 or sig(t) != sig(title):
            continue
        if {w.lower() for w in BAD_VER.findall(t)} - allowed:
            continue
        dur = e.get('duration')
        if ms and dur and abs(float(dur) - float(ms) / 1000) > 10:
            continue
        channel = ' '.join(str(e.get(k) or '') for k in ('channel', 'uploader', 'artist'))
        official = song_sim(channel.replace(' - Topic', ''), artist) >= .8 or norm(artist) in norm(channel)
        if not official:
            continue  # do not substitute an unrelated performer of the same title
        accepted.append(((official, song_sim(t, title)), e))
    return max(accepted, key=lambda x: x[0])[1] if accepted else None


def entry_url(e):
    u = e.get('url') or ''
    if u.startswith('http'):
        return u
    ident = e.get('id') or u
    if not ident:
        raise ValueError('track entry has no URL or ID')
    return 'https://music.youtube.com/watch?v=' + ident


def check_mount(root):
    # Never create a local lookalike /Volumes/CARD when a card was ejected.
    parts = Path(root).parts
    if len(parts) >= 3 and parts[1] == 'Volumes':
        volume = Path('/Volumes') / parts[2]
        if not os.path.ismount(str(volume)):
            raise RuntimeError('destination volume is not mounted: ' + str(volume))


class Pipeline:
    def __init__(self, store, args):
        self.store, self.args = store, args
        def tool(name):
            # Ripper.app sets RIPPER_BIN + a locked PATH so only bundled tools are used.
            if os.environ.get('RIPPER_BIN'):
                found = shutil.which(name)
                if not found:
                    p = Path(os.environ['RIPPER_BIN']) / name
                    found = str(p) if p.is_file() else None
                if not found:
                    raise RuntimeError(name + ' not found')
                return found
            local = Path.home() / 'bin' / name
            found = str(local) if local.is_file() else shutil.which(name)
            if not found:
                raise RuntimeError(name + ' not found')
            return found
        self.ytdlp = tool('yt-dlp')
        self.ffmpeg = tool('ffmpeg') if not args.dry_run else None
        if os.environ.get('RIPPER_BIN'):
            self.ffprobe = shutil.which('ffprobe')
        else:
            local_probe = Path.home() / 'bin/ffprobe'
            self.ffprobe = str(local_probe) if local_probe.is_file() else shutil.which('ffprobe')
        if not args.dry_run:
            self.ffprobe = str(Path(self.ffmpeg).parent / 'ffprobe')
            if not Path(self.ffprobe).is_file():
                raise RuntimeError('ffprobe must be next to ffmpeg')
        self.lookups = futures.ThreadPoolExecutor(max_workers=args.search_workers)
        self.downloads = futures.ThreadPoolExecutor(max_workers=args.downloads)
        self.gate = threading.BoundedSemaphore(args.downloads)
        self.cache_locks = {}
        self.cache_guard = threading.Lock()
        self.stage = store.path.parent / (store.path.stem + '_staging')
        self.stage.mkdir(exist_ok=True)

    def close(self):
        self.lookups.shutdown(wait=True)
        self.downloads.shutdown(wait=True)

    def cached(self, key, ttl, load):
        # Single flight per key without holding SQLite locks over network calls.
        with self.cache_guard:
            lock = self.cache_locks.setdefault(key, threading.Lock())
        with lock:
            return self.store.cached(key, ttl, load)

    def yt(self, url):
        def load():
            p = execute([self.ytdlp, '--flat-playlist', '-J', '--no-warnings',
                         '--socket-timeout', '20', '--retries', '2', url], timeout=150)
            if p.returncode:
                raise RuntimeError('yt-dlp lookup: ' + (p.stderr.strip()[-600:] or 'failed'))
            return json.loads(p.stdout)
        return self.cached('yt:' + url, 900, load)

    def candidates(self, apple):
        q = urllib.parse.quote(apple['artist'] + ' ' + apple['name'])
        data = self.yt('https://music.youtube.com/search?q=' + q + '#albums')
        urls, out, pending = [], [], []
        for e in data.get('entries') or []:
            if not e:
                continue
            u = e.get('url') or ''
            if 'MPREb' not in u or u in urls:
                continue
            urls.append(u)
            if e.get('entries'):
                out.append(candidate(e, u))
            else:
                pending.append((u, self.lookups.submit(self.yt, u)))
            if len(urls) >= self.args.candidates:
                break
        for u, future in pending:
            try:
                out.append(candidate(future.result(), u))
            except Exception as e:
                event('CANDIDATE', str(e))
        # Preserve extractor ranking despite parallel completion.
        return sorted(out, key=lambda c: urls.index(c['url']))

    def probe(self, path):
        if not self.ffprobe:
            raise RuntimeError('ffprobe is required to inspect existing MP3s, including dry runs')
        p = execute([self.ffprobe, '-v', 'error', '-show_entries',
                     'format=duration:format_tags:stream=codec_name,width,height', '-of', 'json', path], timeout=30)
        if p.returncode:
            return None
        try:
            data = json.loads(p.stdout)
            if float(data['format']['duration']) <= 0:
                return None
            if not any(s.get('codec_name') == 'mp3' for s in data.get('streams', [])):
                return None
            return data
        except (ValueError, KeyError):
            return None

    def download(self, url, directory):
        directory.mkdir(parents=True, exist_ok=True)
        complete = directory / 'audio.mp3'
        with self.gate:
            if complete.exists() and self.probe(complete):
                return complete
            # Never hand album names, brackets, percent signs, or long titles
            # to yt-dlp's template/glob machinery. Only a short ASCII scratch
            # directory and numeric basename participate in extraction.
            with tempfile.TemporaryDirectory(prefix='albumq_dl_') as scratch:
                local = Path(scratch) / 'audio.mp3'
                cmd = [self.ytdlp, '--no-playlist', '--no-progress', '--no-warnings',
                       '--socket-timeout', '20', '--retries', '3', '--fragment-retries', '3',
                       '-N', str(self.args.fragments), '-f', 'bestaudio/best',
                       '-x', '--audio-format', 'mp3', '--audio-quality', '0',
                       '--ffmpeg-location', os.environ.get('RIPPER_BIN') or str(Path(self.ffmpeg).parent),
                       '-P', scratch,
                       '-o', 'audio.%(ext)s', url]
                for attempt in range(3):
                    p = execute(cmd, timeout=self.args.track_timeout)
                    if p.returncode == 0 and self.probe(local):
                        shutil.copyfile(str(local), str(complete))
                        return complete
                    err = p.stderr[-2000:]
                    if '403' not in err or attempt == 2:
                        diagnostic = directory / 'download-error.json'
                        diagnostic.write_text(json.dumps({'command': cmd, 'returncode': p.returncode,
                            'stdout': p.stdout, 'stderr': p.stderr, 'ffprobe': self.ffprobe}, indent=2), encoding='utf-8')
                        reason = err.strip()[-600:] or 'yt-dlp returned no valid MP3 (check ffmpeg/ffprobe)'
                        raise RuntimeError(reason + '; details: ' + str(diagnostic))
                    delay = 15 * (attempt + 1) ** 2
                    event('RETRY', '403; retry %s/3 in %ss' % (attempt + 1, delay))
                    time.sleep(delay)
        raise RuntimeError('403 after 3 retries')

    def cover(self, apple, jobdir):
        cover = jobdir / 'cover.jpg'
        if cover.exists():
            return cover
        urls = [u for u in (apple.get('art_urls') or []) if u]
        if apple.get('art') and apple['art'] not in urls:
            urls.append(apple['art'])
        if not urls:
            raise RuntimeError('official cover art unavailable')
        raw = jobdir / 'cover.source'
        raw.write_bytes(first_http(urls))
        p = execute([self.ffmpeg, '-y', '-v', 'error', '-i', raw, '-vf',
                     "crop='min(iw,ih)':'min(iw,ih)',scale=300:300:flags=lanczos,format=yuvj420p",
                     '-frames:v', '1', '-q:v', '3', cover])
        if p.returncode or not cover.exists():
            raise RuntimeError('cover conversion failed: ' + p.stderr[-300:])
        return cover

    def tag(self, audio, output, apple, spec, index, cover):
        # Single metadata rewrite, audio stream copy (no second lossy encode).
        cmd = [self.ffmpeg, '-y', '-v', 'error', '-i', audio, '-i', cover,
               '-map', '0:a:0', '-map', '1:v:0', '-c', 'copy', '-map_metadata', '-1',
               '-id3v2_version', '3', '-write_id3v1', '0', '-disposition:v:0', 'attached_pic',
               '-metadata:s:v', 'title=Album cover', '-metadata:s:v', 'comment=Cover (front)']
        tags = self.official_tags(apple, spec, index)
        for key, value in tags.items():
            cmd += ['-metadata', key + '=' + str(value)]
        p = execute(cmd + [output])
        if p.returncode:
            raise RuntimeError('tagging failed: ' + p.stderr[-400:])
        return self.verify_tagged(output, tags)

    @staticmethod
    def official_tags(apple, spec, index):
        artist = asc(apple['artist'] if apple.get('yt_only') and apple.get('artist') else spec['artist'])
        tags = {'title': apple['tracks'][index], 'artist': artist,
                'album_artist': artist, 'album': apple['name'],
                'date': spec['year'], 'track': '%s/%s' % (index + 1, apple['count']),
                'disc': '1/1', 'genre': apple.get('genre') or ''}
        tags.update(spec.get('_tag_overrides', {}))
        return tags

    def verify_tagged(self, output, tags):
        data = self.probe(output)
        if not data:
            raise RuntimeError('tagged MP3 unreadable')
        got = data['format'].get('tags', {})
        got = {k.lower(): str(v) for k, v in got.items()}
        for k, v in tags.items():
            if v and got.get(k) != str(v):
                raise RuntimeError('tag verification failed: ' + k)
        with output.open('rb') as f:
            if f.read(4) != b'ID3\x03':
                raise RuntimeError('not ID3v2.3')
            f.seek(-128, 2)
            if f.read(3) == b'TAG':
                raise RuntimeError('ID3v1 remains')
        images = [s for s in data.get('streams', []) if s.get('codec_name') == 'mjpeg']
        if len(images) != 1 or images[0].get('width') != 300 or images[0].get('height') != 300:
            raise RuntimeError('cover verification failed')
        return output

    def track_search(self, apple, index):
        title = apple['tracks'][index]
        q = urllib.parse.quote(apple['artist'] + ' ' + title)
        try:
            data = self.yt('https://music.youtube.com/search?q=' + q + '#songs')
        except Exception as e:
            event('LOOKUP', 'YT Music search failed; trying YouTube: ' + str(e))
            data = {}
        e = pick_track([e for e in data.get('entries') or [] if e][:10],
                       apple['artist'], title, apple['ms'][index])
        if e:
            return e
        # Same duration-constrained regular YouTube fallback, no cover/remix guesses.
        if apple['ms'][index]:
            data = self.yt('ytsearch10:' + apple['artist'] + ' ' + title)
            entries = [e for e in data.get('entries') or [] if e and e.get('duration')
                       and abs(float(e['duration']) - apple['ms'][index] / 1000) <= 6]
            e = pick_track(entries, apple['artist'], title, apple['ms'][index])
            if e:
                event('FALLBACK', title + ' -> ' + str(e.get('title')))
                return e
        return None

    def forced_entries(self, apple, spec, result):
        url = validate_yt_url(spec['yt_url'])
        info = self.yt(url)
        c = candidate(info, url)
        result['candidates'] = [{k: c[k] for k in ('title', 'count', 'url')}]
        entries = c['entries']
        if not entries:
            raise Mismatch('forced YT album returned no tracks')
        if apple.get('yt_only'):
            mapping = {i: e for i, e in enumerate(entries)}
            event('ACCEPTED', '%s | YT-only album %s tracks | %s' % (apple['name'], apple['count'], url))
            return mapping
        scored = sorted(((forced_track_score(e.get('title', ''), title), j, i)
                         for j, e in enumerate(entries) for i, title in enumerate(apple['tracks'])),
                        reverse=True)
        used, mapping = set(), {}
        for score, j, i in scored:
            if score < .8 or j in used or i in mapping:
                continue
            mapping[i] = entries[j]
            used.add(j)
        if len(used) != len(entries):
            raise Mismatch('forced YT tracks could not all be uniquely matched to Apple: ' +
                           '; '.join(e.get('title', '?') for j, e in enumerate(entries) if j not in used))
        event('ACCEPTED', '%s | explicit YT album %s/%s Apple tracks | %s' %
              (apple['name'], len(mapping), apple['count'], url))
        return mapping

    @staticmethod
    def accepted_result(result, apple, present, wanted, dry=False):
        count = len(set(present) & set(wanted))
        complete = count == len(wanted)
        status = ('OK-ACCEPTED %s/%s' % (count, apple['count'])) if complete else ('PARTIAL %s/%s (accepted subset)' % (count, len(wanted)))
        if apple.get('yt_only'):
            note = 'no Apple listing; tagged from YT Music album'
            if not complete:
                missing = [apple['tracks'][i] for i in sorted(set(wanted) - set(present)) if i < len(apple['tracks'])]
                if missing:
                    note += '; missing: ' + '; '.join(missing)
            if dry:
                note += '; no audio downloaded'
        else:
            note = ('explicit YT version: %s/%s accepted tracks; Apple has %s%s' %
                    (count, len(wanted), apple['count'], '; no audio downloaded' if dry else ''))
        result.update(status=status + (' (dry)' if dry else ''), ok=complete, note=note)
        return result

    @contextlib.contextmanager
    def album_lock(self, dest):
        """Serialize album edits across workers/runners sharing the state directory."""
        import fcntl
        folder = self.store.path.parent / '.albumq-locks'
        folder.mkdir(exist_ok=True)
        key = hashlib.sha256(str(dest.resolve()).encode()).hexdigest()
        with (folder / key).open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def existing_tracks(self, dest, apple):
        """Read-only inventory: unique official slots, not a raw file count."""
        slots, common = {}, {}
        for path in sorted(dest.iterdir()):
            if path.name.startswith('.') or path.suffix.lower() != '.mp3':
                continue
            data = self.probe(path)
            if not data:
                raise RuntimeError('existing MP3 unreadable; preserved: ' + path.name)
            tags = {k.lower(): str(v) for k, v in data['format'].get('tags', {}).items()}
            title = tags.get('title', '')
            number = re.fullmatch(r'(\d+)(?:/(\d+))?', tags.get('track', '').strip())
            matches = [i for i, t in enumerate(apple['tracks']) if title_match(title, t)] if title else []
            if number:
                index = int(number.group(1)) - 1
                if number.group(2) and int(number.group(2)) != apple['count']:
                    raise Mismatch('existing track total differs from Apple; preserved: ' + path.name)
                if index not in matches:
                    raise Mismatch('existing track number/title conflict; preserved: ' + path.name)
            elif len(matches) == 1:
                index = matches[0]
            else:
                raise Mismatch('cannot identify existing Apple track; preserved: ' + path.name)
            if index in slots:
                raise Mismatch('duplicate existing Apple track; preserved: ' + path.name)
            if tags.get('album') and not album_title_match(tags['album'], apple['name']):
                raise Mismatch('existing album edition differs from Apple; preserved: ' + path.name)
            for key in ('artist', 'album_artist'):
                if tags.get(key) and song_sim(tags[key], apple['artist']) < .8:
                    raise Mismatch('existing artist differs from Apple; preserved: ' + path.name)
            for key in ('artist', 'album_artist', 'album', 'date', 'disc', 'genre'):
                if tags.get(key):
                    if key in common and common[key] != tags[key]:
                        raise Mismatch('inconsistent existing ' + key + ' tags; files preserved')
                    common[key] = tags[key]
            slots[index] = path
        return slots, common

    def fill_existing(self, dest, apple, spec, jobdir, result):
        """Add only missing slots; all pre-existing files remain byte-for-byte intact."""
        slots, common = self.existing_tracks(dest, apple)
        forced = self.forced_entries(apple, spec, result) if spec.get('yt_url') else None
        overrides = resolve_track_yt(apple, spec.get('track_yt'))
        wanted = set(forced) if forced is not None else set(range(apple['count']))
        want = sorted(wanted - set(slots))
        if not want:
            if forced is not None:
                return self.accepted_result(result, apple, slots, wanted, self.args.dry_run)
            result.update(status='OK (dry)' if self.args.dry_run else 'OK',
                          note='already complete; %s songs; no downloads' % apple['count'], ok=True)
            return result
        event('FILL', '%s | have %s/%s; searching only %s missing tracks' %
              (apple['name'], len(slots), apple['count'], len(want)))
        fill_spec = dict(spec, _tag_overrides=common)
        entries = {i: forced[i] for i in want} if forced is not None else {}
        for i in want:
            if i in overrides:
                entries[i] = overrides[i]
        # Fill mode always tries an album first, even when a requeued line has
        # --by-track. No existing song is searched, downloaded, or retagged.
        try:
            cands = self.candidates(apple) if forced is None else []
            if forced is None:
                result['candidates'] = [{k: c[k] for k in ('title', 'count', 'url')} for c in cands]
            for c in cands:
                event('CANDIDATE', '%s | %s songs | %s' % (c['title'], c['count'], c['url']))
            chosen = pick(cands, apple)
            if chosen:
                entries = {i: chosen['entries'][i] for i in want}
        except Exception as e:
            event('FILL', 'album lookup failed; trying missing songs: ' + str(e))
        pending = {i: self.lookups.submit(self.track_search, apple, i) for i in want if i not in entries and forced is None}
        for i, future in pending.items():
            try:
                entry = future.result()
                if entry:
                    entries[i] = entry
            except Exception as e:
                event('MISSING', apple['tracks'][i] + ': ' + str(e))
        if self.args.dry_run:
            if forced is not None:
                return self.accepted_result(result, apple, set(slots) | set(entries), wanted, True)
            found = len(slots) + len(entries)
            result.update(status='OK (dry)' if found == apple['count'] else
                          'PARTIAL %s/%s (dry)' % (found, apple['count']),
                          note='%s existing; %s missing sources found; no files changed' % (len(slots), len(entries)),
                          ok=found == apple['count'])
            return result
        if entries:
            # Reuse the existing embedded front cover so new tags/art match.
            cover = jobdir / 'fill-cover.jpg'
            if slots:
                sample = next(iter(slots.values()))
                p = execute([self.ffmpeg, '-y', '-v', 'error', '-i', sample,
                             '-map', '0:v:0', '-c:v', 'copy', '-frames:v', '1', cover])
                if p.returncode:
                    cover.unlink(missing_ok=True)  # this job's new local staging only
            if not cover.exists():
                cover = self.cover(apple, jobdir)
            built = jobdir / 'fill'
            built.mkdir(exist_ok=True)
            def one(i, entry):
                path = built / ('%02d. %s.mp3' % (i + 1, safe(apple['tracks'][i])))
                try:
                    audio = self.download(entry_url(entry), jobdir / ('track_%03d' % (i + 1)))
                    self.tag(audio, path, apple, fill_spec, i, cover)
                    return path
                except Exception as e:
                    # If the album's individual video is unavailable, retry just
                    # this missing slot via YT Music then duration-gated YouTube.
                    event('FILL-RETRY', apple['tracks'][i] + ': ' + str(e))
                    try:
                        if forced is not None or i in overrides:
                            return None  # explicit URL means no silent source substitutions
                        alternative = self.track_search(apple, i)
                        if alternative and entry_url(alternative) != entry_url(entry):
                            audio = self.download(entry_url(alternative), jobdir / ('fallback_%03d' % (i + 1)))
                            self.tag(audio, path, apple, fill_spec, i, cover)
                            return path
                    except Exception as retry_error:
                        event('MISSING', apple['tracks'][i] + ': ' + str(retry_error))
                    return None
            work = {i: self.downloads.submit(one, i, e) for i, e in entries.items()}
            for i, future in work.items():
                source = future.result()
                if source is None:
                    continue
                check_mount(dest)
                # Re-scan before every publish to notice additions by another
                # writer, and never overwrite even when a filename collides.
                current, _ = self.existing_tracks(dest, apple)
                if i in current:
                    continue
                target = dest / source.name
                try:
                    with source.open('rb') as src, target.open('xb') as dst:
                        shutil.copyfileobj(src, dst)
                        dst.flush()
                        os.fsync(dst.fileno())
                    event('FILLED', target.name)
                except FileExistsError:
                    event('MISSING', 'filename occupied; preserved: ' + target.name)
                # Do not touch old artwork, receipt, dotfiles, or any old MP3.
        final, _ = self.existing_tracks(dest, apple)
        missing = [t for i, t in enumerate(apple['tracks']) if i not in final]
        if forced is not None:
            if hasattr(os, 'sync'):
                os.sync()
            return self.accepted_result(result, apple, final, wanted)
        result.update(status='OK' if not missing else 'PARTIAL %s/%s' % (len(final), apple['count']),
                      note='filled missing tracks; %s songs' % apple['count'] if not missing else 'missing: ' + '; '.join(missing),
                      ok=not missing)
        if hasattr(os, 'sync'):
            os.sync()
        return result

    def run(self, job):
        spec = json.loads(job['spec'])
        jid = job['id']
        label = spec['artist'] + ' | ' + spec['apple_id']
        result = {'album': label, 'status': 'FAILED', 'note': '', 'ok': False,
                  'candidates': [], 'path': '', 'dry_run': self.args.dry_run}
        jobdir = self.stage / jid
        jobdir.mkdir(exist_ok=True)
        locks = contextlib.ExitStack()
        try:
            if not self.args.dry_run:
                check_mount(spec['dest'])
            if is_yt_only(spec):
                event('YT', label)
                apple = yt_album_metadata(self.yt(validate_yt_url(spec['yt_url'])), spec['yt_url'], spec)
                result['album'] = apple['name']
                if apple.get('artist') and song_sim(apple['artist'], spec['artist']) < .8:
                    raise Mismatch('requested artist differs from YT Music album: ' + apple['artist'])
            else:
                event('APPLE', label)
                apple = self.cached('apple-v2:' + spec['apple_id'], self.args.apple_ttl,
                                    lambda: load_apple(spec['apple_id']))
                result['album'] = apple['name']
                if not apple['artist'] or song_sim(apple['artist'], spec['artist']) < .8:
                    raise Mismatch('requested artist differs from Apple: ' + apple['artist'])
            root = Path(spec['dest'])
            dest = root / safe('%s_%s_%s' % (spec['artist'], apple['name'], spec['year']))
            result['path'] = str(dest)
            locks.enter_context(self.album_lock(dest))
            receipt = dest / '.albumq.json'
            if dest.exists():
                if receipt.exists() and not self.args.dry_run and not spec.get('fill_missing'):
                    previous = json.loads(receipt.read_text())
                    if previous.get('job') == jid and previous.get('result', {}).get('status') == 'OK':
                        saved = previous['result']
                        files = list(dest.glob('*.mp3'))
                        partial = re.fullmatch(r'PARTIAL (\d+)/(\d+)', saved['status'])
                        expected = int(partial.group(1)) if partial else apple['count']
                        if len(files) != expected:
                            raise RuntimeError('committed output count changed; no existing music changed')
                        verified = 0
                        for i, title in enumerate(apple['tracks']):
                            path = dest / ('%02d. %s.mp3' % (i + 1, safe(title)))
                            if path.exists():
                                self.verify_tagged(path, self.official_tags(apple, spec, i))
                                verified += 1
                        if verified != expected:
                            raise RuntimeError('committed output filenames changed; no existing music changed')
                        if not partial:
                            return saved
                return self.fill_existing(dest, apple, spec, jobdir, result)
            if spec.get('fill_missing'):
                event('FILL', 'destination absent; creating album from official tracklist')
            forced = self.forced_entries(apple, spec, result) if spec.get('yt_url') else None
            overrides = resolve_track_yt(apple, spec.get('track_yt'))
            entries = [forced.get(i) for i in range(apple['count'])] if forced is not None else []
            if forced is None and not spec['by_track']:
                cands = self.candidates(apple)
                result['candidates'] = [{k: c[k] for k in ('title', 'count', 'url')} for c in cands]
                for c in cands:
                    event('CANDIDATE', '%s | %s songs | %s' % (c['title'], c['count'], c['url']))
                chosen = pick(cands, apple)
                if chosen:
                    entries = list(chosen['entries'])
                    event('MATCH', '%s | %s tracks' % (apple['name'], len(entries)))
                else:
                    event('BY-TRACK', apple['name'] + ': no safe album match; using official tracklist')
            if overrides:
                if not entries:
                    entries = [None] * apple['count']
                else:
                    entries = list(entries)
                    if len(entries) < apple['count']:
                        entries.extend([None] * (apple['count'] - len(entries)))
                for i, entry in overrides.items():
                    entries[i] = entry
            if forced is None and (not entries or any(e is None for e in entries)):
                if not entries:
                    entries = [None] * apple['count']
                pending = {i: self.lookups.submit(self.track_search, apple, i)
                           for i in range(apple['count']) if entries[i] is None}
                for i, f in pending.items():
                    try:
                        entries[i] = f.result()
                    except Exception as e:
                        event('MISSING', apple['tracks'][i] + ': ' + str(e))
                        entries[i] = None
            found = sum(e is not None for e in entries)
            if self.args.dry_run:
                if forced is not None:
                    return self.accepted_result(result, apple, forced, forced, True)
                result.update(status='OK (dry)' if found == apple['count'] else
                              'PARTIAL %s/%s (dry)' % (found, apple['count']),
                              note='%s/%s tracks found; no audio downloaded' % (found, apple['count']),
                              ok=found == apple['count'])
                return result
            cover = self.cover(apple, jobdir)
            built = jobdir / 'album'
            if built.exists():
                shutil.rmtree(str(built))  # regenerate only this job's staged tags
            built.mkdir()
            errors = {}
            def one(i, entry):
                try:
                    audio = self.download(entry_url(entry), jobdir / ('track_%03d' % (i + 1)))
                    out = built / ('%02d. %s.mp3' % (i + 1, safe(apple['tracks'][i])))
                    self.tag(audio, out, apple, spec, i, cover)
                    event('TRACK', '%s | %s/%s %s' % (apple['name'], i + 1, apple['count'], apple['tracks'][i]))
                    return i
                except Exception as e:
                    # Delete only our incomplete staging output, never existing music.
                    out = built / ('%02d. %s.mp3' % (i + 1, safe(apple['tracks'][i])))
                    out.unlink(missing_ok=True)
                    errors[i] = str(e)
                    event('ERROR', apple['tracks'][i] + ': ' + str(e))
                    return None
            pending = [self.downloads.submit(one, i, e) for i, e in enumerate(entries) if e]
            good = {n for n in (f.result() for f in pending) if n is not None}
            missing = [t for i, t in enumerate(apple['tracks']) if i not in good]
            if not good:
                raise RuntimeError('0/%s downloaded; %s' % (apple['count'], '; '.join(apple['tracks'][i] + ': ' + errors[i] for i in sorted(errors)[:2])))
            result.update(status='OK' if not missing else 'PARTIAL %s/%s' % (len(good), apple['count']),
                          note=('%s songs' % apple['count']) if not missing else 'missing: ' + '; '.join(missing),
                          ok=not missing)
            if forced is not None:
                self.accepted_result(result, apple, good, forced)
            for name in ('cover.jpg', 'folder.jpg', 'AlbumArt.jpg'):
                shutil.copyfile(str(cover), str(built / name))
            (built / '.albumq.json').write_text(json.dumps({'job': jid, 'result': result}), encoding='utf-8')
            check_mount(root)
            root.mkdir(parents=True, exist_ok=True)
            incoming = root / ('.albumq-' + jid)
            if incoming.exists():
                shutil.rmtree(str(incoming))  # only this job's interrupted copy
            shutil.copytree(str(built), str(incoming))
            for p in incoming.rglob('._*'):
                if p.is_file():
                    p.unlink()
            if dest.exists():
                raise RuntimeError('destination appeared during download; refusing replacement')
            incoming.rename(dest)
            # copytree closes each file; sync before reporting removable media idle.
            if hasattr(os, 'sync'):
                os.sync()
            shutil.rmtree(str(jobdir))
        except Mismatch as e:
            result.update(status='MISMATCH', note=str(e), ok=False)
        except Exception as e:
            result.update(status='FAILED', note=str(e), ok=False)
        finally:
            locks.close()
        return result


def status_text(store):
    rows = store.rows()
    counts = {k: sum(r['status'] == k for r in rows) for k in ('queued', 'active', 'done')}
    tail = []
    for r in rows:
        if r['status'] == 'active':
            tail.append('ACTIVE ' + r['line'].split('|')[0].strip())
    for r in [r for r in rows if r['status'] == 'done'][-5:]:
        x = json.loads(r['result'])
        tail.append(x['album'] + ': ' + x['status'])
    return 'queued={queued} active={active} done={done}'.format(**counts) + (' | ' + '; '.join(tail) if tail else '')


@contextlib.contextmanager
def daemon_lock(path):
    # macOS/Linux; file descriptor lock releases automatically after crash.
    import fcntl
    lock = Path(str(path) + '.lock').open('a')
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('a queue runner is already active for this state file')
        yield
    finally:
        lock.close()


def run_queue(store, args):
    with daemon_lock(store.path):
        store.recover()
        store.ingest(args.dest)
        store.export_results(args.results)
        pipe = Pipeline(store, args)
        stopping = threading.Event()
        def stop(signum, frame):
            stopping.set()
            event('STOP', 'draining active albums; queued jobs remain for next start')
        previous = {s: signal.signal(s, stop) for s in (signal.SIGTERM, signal.SIGINT)}
        caffeinate = None
        if sys.platform == 'darwin' and shutil.which('caffeinate'):
            caffeinate = subprocess.Popen(['caffeinate', '-dimsu', '-w', str(os.getpid())],
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        event('START', '%s albums / %s downloads / %s fragments each; %s' %
              (args.workers, args.downloads, args.fragments, store.queue))
        active, idle_printed, last_status = {}, False, ''
        try:
            with futures.ThreadPoolExecutor(max_workers=args.workers) as albums:
                while True:
                    store.ingest(args.dest)
                    for jid, future in list(active.items()):
                        if future.done():
                            try:
                                result = future.result()
                            except Exception as e:
                                result = {'album': jid, 'status': 'FAILED', 'note': str(e), 'ok': False}
                            store.set_status(jid, 'done', result)
                            store.export_results(args.results)
                            event('RESULT', '%s | %s | %s' % (result['album'], result['status'], result['note']))
                            del active[jid]
                    queued = store.rows('queued')
                    if not stopping.is_set():
                        for job in queued[:max(0, args.workers - len(active))]:
                            store.set_status(job['id'], 'active')
                            active[job['id']] = albums.submit(pipe.run, job)
                            idle_printed = False
                    queued = store.rows('queued')
                    current = status_text(store)
                    if current != last_status:
                        event('STATUS', current)
                        last_status = current
                    if not queued and not active and not idle_printed:
                        event('IDLE', ('DRY RUN — ' if args.dry_run else '') +
                              'SAFE TO EJECT — queue empty; no writes active. Results may include failures.')
                        idle_printed = True
                    if stopping.is_set() and not active:
                        break
                    if args.once and not queued and not active:
                        break
                    # A short coordinator tick starts completed jobs' successors
                    # immediately (~100ms), and imports inbox lines well within 2s.
                    stopping.wait(.1) if not stopping.is_set() else time.sleep(.1)
        finally:
            pipe.close()
            if caffeinate:
                caffeinate.terminate()
                caffeinate.wait()
            for s, handler in previous.items():
                signal.signal(s, handler)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    def paths(p):
        p.add_argument('--queue', default=str(Path.home() / 'bin/dj_queue.txt'))
        p.add_argument('--state', help='default: queue filename with .sqlite3 suffix')
    start = sub.add_parser('start', help='run in this Terminal; keep watching when idle')
    paths(start)
    start.add_argument('--dest', default=str(Path.home() / 'Desktop/DJ Music'))
    start.add_argument('--results', default=str(Path.home() / 'bin/dj_results.log'))
    start.add_argument('--workers', type=int, default=2)
    start.add_argument('--downloads', type=int, default=4, help='global track process cap, shared by all albums')
    start.add_argument('--search-workers', type=int, default=6)
    start.add_argument('--fragments', type=int, default=2, help='yt-dlp -N; max fragments = downloads * fragments')
    start.add_argument('--candidates', type=int, default=6)
    start.add_argument('--apple-ttl', type=float, default=86400)
    start.add_argument('--track-timeout', type=float, default=900)
    start.add_argument('--dry-run', action='store_true')
    start.add_argument('--once', action='store_true', help='exit when drained (testing/batch use)')
    add = sub.add_parser('add', help='append a job; never opens a window')
    paths(add)
    add.add_argument('line')
    add.add_argument('--dest')
    add.add_argument('--yt', help='explicitly accept this exact YT Music album URL')
    add.add_argument('--track-yt', action='append', metavar='TITLE=URL',
                     help='download this exact YouTube video for a named official Apple track (repeatable)')
    add.add_argument('--by-track', action='store_true')
    add.add_argument('--fill-missing', action='store_true', help='add only missing Apple tracks to an existing album')
    status = sub.add_parser('status', help='read queue and journal without starting downloads')
    paths(status)
    args = parser.parse_args(argv)
    if args.command == 'add':
        line = args.line.strip()
        if '\n' in line or '\r' in line:
            parser.error('one album per add command')
        if args.dest:
            if '|' in args.dest or '\n' in args.dest:
                parser.error('invalid destination')
            line += ' | --dest ' + shlex.quote(args.dest)
        if args.by_track:
            line += ' | --by-track'
        if args.fill_missing:
            line += ' | --fill-missing'
        if args.yt:
            if any(c in args.yt for c in ('\n', '\r', '|')):
                parser.error('invalid --yt URL')
            line += ' | --yt ' + args.yt
        for item in args.track_yt or []:
            if any(c in item for c in ('\n', '\r', '|')):
                parser.error('invalid --track-yt value')
            line += ' | --track-yt ' + item
        try:
            parse_line(line)
        except ValueError as e:
            parser.error(str(e))
        queue = Path(args.queue).expanduser()
        queue.parent.mkdir(parents=True, exist_ok=True)
        # One append syscall; advisory lock serializes concurrent add invocations.
        import fcntl
        with queue.open('ab', buffering=0) as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.write((line + '\n').encode('utf-8'))
            os.fsync(f.fileno())
        event('QUEUED', line)
        return 0
    if args.command == 'start':
        for key in ('workers', 'downloads', 'search_workers', 'fragments', 'candidates', 'track_timeout'):
            if getattr(args, key) < 1:
                parser.error('--' + key.replace('_', '-') + ' must be positive')
    if args.command == 'start' and args.dry_run:
        if args.state is None:
            args.state = str(Path(args.queue).expanduser().with_suffix('.dry.sqlite3'))
        if args.results == str(Path.home() / 'bin/dj_results.log'):
            args.results = str(Path(args.state).with_suffix('.results.log'))
    store = Store(args.queue, args.state)
    if args.command == 'status':
        # Do not ingest here: destination is the active runner's responsibility.
        with store.db() as c:
            row = c.execute("SELECT value FROM meta WHERE key='inbox'").fetchone()
        offset = json.loads(row[0]).get('offset', 0) if row else 0
        inbox = Path(args.queue).expanduser()
        unread = 0
        if inbox.exists():
            with inbox.open('rb') as f:
                info = json.loads(row[0]) if row else {}
                st = os.fstat(f.fileno())
                if info.get('identity') != [st.st_dev, st.st_ino] or st.st_size < offset:
                    offset = 0
                f.seek(offset)
                unread = sum(bool(s.strip()) and not s.lstrip().startswith(b'#')
                             for s in f.read().splitlines(keepends=True) if s.endswith(b'\n'))
        print(status_text(store) + ' | inbox_pending=%s' % unread)
        for r in store.rows():
            x = json.loads(r['result']) if r['result'] else {}
            print('%s %s %s %s' % (r['id'][:8], r['status'], x.get('status', ''), r['line']))
        return 0
    try:
        run_queue(store, args)
    except Exception as e:
        event('FATAL', str(e))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())


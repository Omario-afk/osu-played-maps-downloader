"""Core download logic for osu! beatmaps from a player's most-played history.

Adapted from dlOsuMapsFromHistory.py. All configuration (the uppercase
variables) comes from a .env file next to this module — load it with
load_env() and pass the values into BeatmapDownloader. See main.py for
the tkinter UI that manages .env for you.
"""

import os
import time
import threading
import zipfile

import requests

# Defaults — used when the corresponding key is missing from .env
DEFAULT_USER_ID = ""
DEFAULT_BASE_URL = "https://osu.ppy.sh/users/USER_ID/beatmapsets/most_played?"
DEFAULT_DOWNLOAD_URL = "https://osu.ppy.sh/beatmapsets/{}/download"
DEFAULT_DOWNLOAD_DIR = r"D:\osu!\Songs"

# .env keys, in the order the UI shows them
SETTING_KEYS = ("BASE_URL", "DOWNLOAD_URL", "USER_ID", "DOWNLOAD_DIR", "OSU_SESSION")


def load_env(env_path):
    """Load a minimal .env file into a dict (comments/blank lines ignored)."""
    settings = {}
    if not os.path.isfile(env_path):
        return settings
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            settings[key.strip()] = value.strip().strip('"').strip("'")
    return settings


def save_env(env_path, settings):
    """Write settings dict to a .env file."""
    env_dir = os.path.dirname(os.path.abspath(env_path))
    os.makedirs(env_dir, exist_ok=True)
    with open(env_path, "w", encoding="utf-8") as f:
        for key, value in settings.items():
            f.write(f"{key}={value}\n")


def sanitize_filename(filename):
    """Remove Windows-invalid characters from a filename."""
    for char in ['<', '>', ':', '"', '/', '\\', '|', '?', '*']:
        filename = filename.replace(char, '')
    return filename


def extract_user_id(user_id):
    """Accept a bare id ('123456') or a full profile URL and return the digits."""
    uid = (user_id or "").strip()
    if "/users/" in uid:
        uid = uid.split("/users/", 1)[1]
    for sep in ("/", "?", "#"):
        uid = uid.split(sep, 1)[0]
    return uid.strip()


class BeatmapDownloader:
    """Downloads every beatmapset in a player's most-played history."""

    def __init__(self, base_url=DEFAULT_BASE_URL, download_url=DEFAULT_DOWNLOAD_URL,
                 download_dir=DEFAULT_DOWNLOAD_DIR, osu_session=None, user_id=DEFAULT_USER_ID):
        self.base_url = base_url
        self.download_url = download_url
        self.download_dir = download_dir
        self.osu_session = osu_session
        self.user_id = extract_user_id(user_id)
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }
        self._stop = threading.Event()
        self.stats = {"downloaded": 0, "skipped": 0, "failed": 0}

    # -- control -----------------------------------------------------------

    def request_stop(self):
        self._stop.set()

    @property
    def stop_requested(self):
        return self._stop.is_set()

    # -- osu API -----------------------------------------------------------

    # Number of entries fetched per history page.
    PAGE_SIZE = 51

    def get_beatmaps(self, page_number):
        """Fetch one page of most-played beatmaps. Raises on HTTP errors."""
        # The offset must advance by the FULL page size. Stepping by less
        # (the old offset=page*50 with limit=51) makes the boundary entry
        # come back on two consecutive pages, so it gets handled twice.
        params = {"limit": self.PAGE_SIZE,
                  "offset": page_number * self.PAGE_SIZE}
        url = self.base_url.replace("USER_ID", self.user_id or "")
        response = requests.get(url, params=params, timeout=30)
        response.raise_for_status()
        return response.json()

    # -- downloads ----------------------------------------------------------

    def _cookies(self):
        return {"osu_session": self.osu_session} if self.osu_session else None

    @staticmethod
    def _is_valid_osz(path):
        """A .osz is just a ZIP archive — verify it's a real one."""
        try:
            return zipfile.is_zipfile(path)
        except Exception:
            return False

    @staticmethod
    def _entry_set_id(name):
        """Return the beatmapset id encoded in a Songs entry name, or None.

        osu! extracts a downloaded .osz into a directory named
        "<id> <artist> - <title>", and this downloader saves files as
        "<id> <artist> - <title>.osz", so the id is always the first
        whitespace-delimited token. Matching that whole token — instead of
        searching for the id as a substring — keeps set 141 from matching a
        "1414 ..." or "Station Earth 141 ..." entry.
        """
        stem = name[:-4] if name.lower().endswith(".osz") else name
        token = stem.split(" ", 1)[0].strip()
        return token if token.isdigit() else None

    def _find_existing(self, beatmapset_id, log):
        """Look for copies of a beatmapset already present in Songs.

        Returns (have_valid, corrupt_paths).

        An imported map shows up as a DIRECTORY (osu! extracts the .osz and
        keeps the difficulty files inside), so directories must never be
        treated as corrupt files. A directory only counts as a valid copy
        when it actually holds a .osu difficulty file; an empty one is an
        incomplete import that we leave untouched and re-download.
        """
        have_valid = False
        corrupt = []
        target = str(beatmapset_id)

        for folder in (self.download_dir,
                       os.path.join(self.download_dir, "failed")):
            if not os.path.isdir(folder):
                continue
            for name in os.listdir(folder):
                # A .part is this app's own in-flight sidecar, not a map.
                if name.lower().endswith(".part"):
                    continue
                if self._entry_set_id(name) != target:
                    continue
                path = os.path.join(folder, name)
                if os.path.isdir(path):
                    if any(f.lower().endswith(".osu")
                           for f in os.listdir(path)):
                        have_valid = True
                    else:
                        log(f"⚠ Incomplete map folder (no .osu inside), "
                            f"will re-download: {name}")
                    continue
                if self._is_valid_osz(path):
                    have_valid = True
                else:
                    corrupt.append(path)

        return have_valid, corrupt

    @staticmethod
    def _discard(path):
        try:
            os.remove(path)
        except OSError:
            pass

    @staticmethod
    def _junk_payload_message(head):
        """Explain what the server sent instead of a map, from the payload.

        The Content-Type header is not trustworthy on its own: an expired
        cookie can make osu! serve the beatmap info page with a generic
        content type, and that page used to get written to disk as a broken
        .osz. The payload itself is the reliable signal.
        """
        text = head.decode("utf-8", "replace").lower()
        if "<!doctype" in text or "<html" in text:
            if "sign in" in text or "guest" in text or "log in" in text:
                return ("✗ osu! returned the beatmap info page (signed out) instead "
                        "of the map — the osu_session cookie is missing or expired. "
                        "Re-copy it in Settings → OSU_SESSION, then re-run.")
            return ("✗ osu! returned an HTML page instead of the map — the mapset "
                    "may no longer be downloadable. Nothing was saved.")
        return ("✗ Server sent something that isn't a map archive — discarded, "
                "no file was written.")

    def download_beatmap(self, beatmapset_id, beatmap_name, log):
        """Download one beatmapset. Returns 'downloaded' | 'exists' | 'failed'."""
        try:
            # Look for a copy we already have, including in osu!'s
            # Songs\failed quarantine folder: keep valid archives and
            # imported map folders, delete corrupt ones (HTML pages or
            # truncated downloads left by earlier bugs/expired cookies), and
            # skip the download only if at least one valid copy remains.
            have_valid, corrupt_paths = self._find_existing(beatmapset_id, log)

            for path in corrupt_paths:
                log(f"⚠ Corrupt existing file, removing: {os.path.basename(path)}")
                try:
                    os.remove(path)
                except OSError as e:
                    # Not fatal: the fresh download overwrites the target
                    # path anyway, and a stale leftover in Songs\failed is
                    # harmless.
                    log(f"⚠ Could not delete corrupt file: {e}")

            if have_valid:
                log(f"⊘ {beatmap_name}  [Already exists]")
                return "exists"

            url = self.download_url.format(beatmapset_id)
            log(f"↓ Downloading {beatmap_name}...")

            headers = dict(self.headers)
            headers["Referer"] = f"https://osu.ppy.sh/beatmapsets/{beatmapset_id}"

            os.makedirs(self.download_dir, exist_ok=True)
            safe_name = sanitize_filename(beatmap_name)
            filepath = os.path.join(self.download_dir, f"{beatmapset_id} {safe_name}.osz")
            # Write to a .part sidecar and only rename on success, so a run
            # that is stopped, crashes, or drops mid-transfer can never leave
            # a broken .osz behind for osu! to choke on.
            part = filepath + ".part"

            try:
                with requests.get(
                    url, headers=headers, cookies=self._cookies(),
                    stream=True, allow_redirects=True, timeout=30,
                ) as response:
                    if response.status_code == 401:
                        log("✗ 401 Unauthorized — osu! requires a valid osu_session "
                            "cookie to download maps. Paste it in Settings → "
                            "OSU_SESSION and click Save.")
                        return "failed"
                    if response.status_code != 200:
                        log(f"✗ Failed (status {response.status_code})")
                        return "failed"

                    ctype = response.headers.get("Content-Type", "")
                    if "html" in ctype.lower():
                        log("✗ Got an HTML page instead of a map — osu! sent the "
                            "beatmap info page. The osu_session cookie is missing or "
                            "expired (re-copy it in Settings), or the mapset is no "
                            "longer downloadable. Nothing was saved.")
                        return "failed"

                    # A .osz is a ZIP, so the first bytes must be "PK". Probe
                    # the payload before trusting it, then stream the rest.
                    head = b""
                    verified = False
                    with open(part, "wb") as f:
                        for chunk in response.iter_content(chunk_size=8192):
                            if not chunk:
                                continue
                            if not verified:
                                head += chunk
                                if len(head) < 4:
                                    continue
                                if not head.startswith(b"PK"):
                                    log(self._junk_payload_message(head))
                                    return "failed"
                                f.write(head)
                                verified = True
                                continue
                            f.write(chunk)

                    if not verified:
                        log(self._junk_payload_message(head)
                            if head else
                            "✗ Server sent an empty response — discarded.")
                        return "failed"

                # validate: expected size (when the server sends it) + real archive
                # Content-Length describes the bytes on the wire, so it only
                # matches what we decoded when the body was not compressed.
                # Comparing against a gzip-encoded length would throw away a
                # perfectly good map.
                encoding = (response.headers.get("Content-Encoding", "") or "").lower()
                expected = None if encoding not in ("", "identity") \
                    else response.headers.get("Content-Length")
                actual = os.path.getsize(part)
                if expected:
                    try:
                        if actual != int(expected):
                            log(f"✗ Size mismatch ({actual} of {expected} bytes) — "
                                "truncated download, discarded")
                            return "failed"
                    except ValueError:
                        pass

                if not self._is_valid_osz(part):
                    log("✗ Downloaded file is not a valid map archive — discarded")
                    return "failed"

                os.replace(part, filepath)
                size_mb = os.path.getsize(filepath) / (1024 * 1024)
                log(f"✓ Saved {os.path.basename(filepath)}  ({size_mb:.2f} MB)")
                return "downloaded"

            finally:
                # Always sweep the sidecar: success renamed it away, and every
                # failure path (including a mid-stream exception) leaves
                # nothing behind.
                if os.path.exists(part):
                    self._discard(part)

        except Exception as e:
            log(f"✗ Error: {e}")
            return "failed"

    def download_all(self, log, on_progress=None):
        """Download every map in the history.

        log(msg)      — called for each status line
        on_progress(s) — called after each beatmap with the stats dict
        Returns the final stats dict.
        """
        self._stop.clear()
        self.stats = {"downloaded": 0, "skipped": 0, "failed": 0}

        if not self.user_id:
            log("✗ USER_ID is not set. Open Settings and paste your osu! profile "
                "ID (the digits in osu.ppy.sh/users/<id>).")
            return self.stats

        page = 0
        seen_sets = set()

        while not self._stop.is_set():
            log(f"—— Fetching page {page} ...")
            try:
                beatmaps = self.get_beatmaps(page)
            except Exception as e:
                log(f"✗ Page fetch error: {e}")
                break

            if not beatmaps:
                log("No more beatmaps found.")
                break

            for item in beatmaps:
                if self._stop.is_set():
                    log("— Stop requested.")
                    return self.stats

                beatmapset_id = item["beatmap"]["beatmapset_id"]
                beatmap_name = f"{item['beatmapset']['artist']} - {item['beatmapset']['title']}"

                # The history ranks individual difficulties, so one set can
                # show up several times. A set is downloaded once, not once
                # per difficulty.
                if beatmapset_id in seen_sets:
                    continue
                seen_sets.add(beatmapset_id)

                result = self.download_beatmap(beatmapset_id, beatmap_name, log)
                if result == "downloaded":
                    self.stats["downloaded"] += 1
                    time.sleep(1)  # cooldown only after real downloads
                elif result == "exists":
                    self.stats["skipped"] += 1
                else:
                    self.stats["failed"] += 1
                    time.sleep(1)  # and after failures too

                if on_progress:
                    on_progress(self.stats)

            page += 1

        return self.stats

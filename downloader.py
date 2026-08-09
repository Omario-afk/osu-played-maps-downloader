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

    def get_beatmaps(self, page_number):
        """Fetch one page of most-played beatmaps. Raises on HTTP errors."""
        params = {"limit": 51, "offset": page_number * 50}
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
    def _discard(path):
        try:
            os.remove(path)
        except OSError:
            pass

    def download_beatmap(self, beatmapset_id, beatmap_name, log):
        """Download one beatmapset. Returns 'downloaded' | 'exists' | 'failed'."""
        try:
            # Scan every file containing this set id (including osu!'s
            # Songs\failed quarantine folder): keep valid archives, delete
            # any corrupt ones (from earlier bugs/expired cookies), and skip
            # the download only if at least one valid copy remains.
            matches = []
            for folder in (self.download_dir,
                           os.path.join(self.download_dir, "failed")):
                if os.path.isdir(folder):
                    matches += [os.path.join(folder, f) for f in os.listdir(folder)
                                if str(beatmapset_id) in f]
            have_valid = False
            for path in matches:
                if self._is_valid_osz(path):
                    have_valid = True
                else:
                    log(f"⚠ Corrupt existing file, removing: {os.path.basename(path)}")
                    try:
                        os.remove(path)
                    except OSError as e:
                        log(f"✗ Could not delete corrupt file: {e}")
                        return "failed"
            if have_valid:
                log(f"⊘ {beatmap_name}  [Already exists]")
                return "exists"

            url = self.download_url.format(beatmapset_id)
            log(f"↓ Downloading {beatmap_name}...")

            headers = dict(self.headers)
            headers["Referer"] = f"https://osu.ppy.sh/beatmapsets/{beatmapset_id}"
            response = requests.get(
                url, headers=headers, cookies=self._cookies(),
                stream=True, allow_redirects=True, timeout=30,
            )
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
                log("✗ Got an HTML page instead of a map — osu! redirected "
                    "the download to the beatmap page. The mapset may no "
                    "longer be downloadable, or the osu_session cookie is "
                    "invalid/expired (re-copy it in Settings).")
                return "failed"

            os.makedirs(self.download_dir, exist_ok=True)
            safe_name = sanitize_filename(beatmap_name)
            filepath = os.path.join(self.download_dir, f"{beatmapset_id} {safe_name}.osz")

            with open(filepath, "wb") as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)

            # validate: expected size (when the server sends it) + real archive
            expected = response.headers.get("Content-Length")
            actual = os.path.getsize(filepath)
            if expected:
                try:
                    if actual != int(expected):
                        log(f"✗ Size mismatch ({actual} of {expected} bytes) — "
                            "truncated download, discarded")
                        self._discard(filepath)
                        return "failed"
                except ValueError:
                    pass

            if not self._is_valid_osz(filepath):
                log("✗ Downloaded file is not a valid map archive — discarded")
                self._discard(filepath)
                return "failed"

            size_mb = os.path.getsize(filepath) / (1024 * 1024)
            log(f"✓ Saved {os.path.basename(filepath)}  ({size_mb:.2f} MB)")
            return "downloaded"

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

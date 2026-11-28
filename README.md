# osu! Maps Downloader — Player History

A small Windows desktop tool that downloads **every beatmap in a player's osu!
"most played" history** as `.osz` files, straight into their Songs folder.

Built with Python + tkinter. Ships as a single-file exe — no Python install needed.

## Features

- Fetches the full most-played history (paginated until there's nothing left)
- **Skips maps you already have** — matches by beatmapset ID in the Songs folder, so re-runs are instant.
  Both layouts count as "already have it": the extracted map **folder** osu! creates
  (`<id> <artist> - <title>/`) and a valid `.osz` archive
- **Validates every download** — checks the payload itself (a `.osz` must start with `PK`, the ZIP signature), so an HTML page can never be saved as a map even if the server mislabels its content type. Writes to a `.part` sidecar and only renames it on success, so a stopped or dropped run leaves nothing broken behind
- **Names the real cause when a download fails** — tells a signed-out / expired `osu_session` apart from a mapset that is genuinely no longer downloadable
- **Self-heals corrupt files** — automatically replaces corrupt `.osz` files it finds, including in osu!'s `Songs\Failed` quarantine folder
- Downloads each set **once** — the history ranks individual difficulties, so one set can appear several times
- 1-second cooldown between actual downloads (stays polite to the server)
- Live log with per-map status: `↓ downloading` / `✓ saved` / `⊘ already exists` / `✗ failed`
- Running counters for downloaded / skipped / failed
- **Stop button** to interrupt mid-run; nothing partially-written is kept
- Settings tab persisted to a local `.env` file (never hardcoded)

## How it works

The app uses the same public web endpoints the osu! website itself uses:

1. Fetch a page of the player's history:
   `GET https://osu.ppy.sh/users/<USER_ID>/beatmapsets/most_played?limit=51&offset=<page*51>`
   (the offset advances by the full page size, so no entry is fetched twice)
2. For each beatmapset, download the map:
   `GET https://osu.ppy.sh/beatmapsets/<id>/download`
   (sends the `Referer` header too — without it, osu! answers with the beatmap
   **info page** instead of the file. That page is why the app checks the
   payload's `PK` signature before accepting a download: an info page is HTML,
   and HTML must never be saved as a `.osz`)
3. Save as `<beatmapset_id> <artist> - <title>.osz` (Windows-unsafe chars stripped)

Downloads require being signed in, so the app sends your own `osu_session`
cookie with each request — the same cookie your browser uses on osu.ppy.sh.

## Settings

| Key | What it is |
|---|---|
| `USER_ID` | The digits in your profile URL: `osu.ppy.sh/users/<id>` — paste the bare ID or the whole URL, it extracts the digits |
| `BASE_URL` | History page template (`USER_ID` is filled in automatically). Only touch if osu! changes their API |
| `DOWNLOAD_URL` | Download template (`{}` = beatmapset id). Only touch if osu! changes their API |
| `DOWNLOAD_DIR` | Folder where `.osz` files are saved (default `D:\osu!\Songs`) |
| `OSU_SESSION` | Your osu.ppy.sh session cookie — **required for downloads**; it expires periodically, re-copy it when downloads start failing with 401/403 |

The two URL fields are marked red on purpose — leave them alone unless osu!
changes their endpoints.

**Getting the cookie:** open osu.ppy.sh while logged in → DevTools (F12) →
Application → Cookies → `osu.ppy.sh` → copy the `osu_session` value.

## Run

- **Release exe** (recommended): grab `osuMapsDownloader.exe` from the
  [Releases](https://github.com/Omario-afk/osu-played-maps-downloader/releases)
  page and run it. No Python required.
- **From source:**
  ```
  pip install -r requirements.txt
  python main.py
  ```

Settings are saved to `.env` next to the exe (or next to `main.py` when
running from source).

## Build the exe yourself

```
pip install pyinstaller
pyinstaller --noconfirm --onefile --windowed --name osuMapsDownloader ^
  --icon app.ico --add-data "app.ico;." --version-file version_info.txt main.py
```

Output: `dist\osuMapsDownloader.exe`

## Notes

- Uses the website's own endpoints with **your own account cookie**; the
  1-second cooldown keeps it rate-limit friendly.
- The exe is **unsigned** (no code-signing cert) — Windows SmartScreen may
  show a "Windows protected your PC" warning when you first run a downloaded
  copy. That's the standard behavior for small open-source tools; click
  "More info → Run anyway". Build from source if you'd rather not.

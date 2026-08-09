"""tkinter UI for downloading osu! beatmaps from a player's most-played history.

Tabs:
  - Download: start/stop the bulk download, live log + counters
  - Settings: edit the uppercase config vars, persisted to .env next to main.py
"""

import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

from downloader import (
    DEFAULT_BASE_URL,
    DEFAULT_DOWNLOAD_DIR,
    DEFAULT_DOWNLOAD_URL,
    DEFAULT_USER_ID,
    SETTING_KEYS,
    BeatmapDownloader,
    load_env,
    save_env,
)

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if getattr(sys, "frozen", False):
    # PyInstaller onefile: bundled assets live in the temp _MEIPASS dir,
    # but user settings must persist next to the .exe itself
    RUNTIME_DIR = os.path.dirname(os.path.abspath(sys.executable))
    BUNDLE_DIR = getattr(sys, "_MEIPASS", RUNTIME_DIR)
else:
    RUNTIME_DIR = APP_DIR
    BUNDLE_DIR = APP_DIR
ENV_PATH = os.path.join(RUNTIME_DIR, ".env")
ICON_PATH = os.path.join(BUNDLE_DIR, "app.ico")


class DownloadTab(ttk.Frame):
    """Start/stop button, live log, and running counters."""

    def __init__(self, master, app):
        super().__init__(master, padding=10)
        self.app = app
        self._build()

    def _build(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        # summary bar
        bar = ttk.Frame(self)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.lbl_done = ttk.Label(bar, text="Downloaded: 0")
        self.lbl_done.pack(side="left", padx=(0, 14))
        self.lbl_skip = ttk.Label(bar, text="Skipped: 0")
        self.lbl_skip.pack(side="left", padx=(0, 14))
        self.lbl_fail = ttk.Label(bar, text="Failed: 0")
        self.lbl_fail.pack(side="left", padx=(0, 14))
        self.lbl_state = ttk.Label(bar, text="Idle", foreground="gray")
        self.lbl_state.pack(side="right")

        # log area
        self.log = scrolledtext.ScrolledText(
            self, state="disabled", height=18, wrap="word",
            font=("Consolas", 9),
        )
        self.log.grid(row=1, column=0, sticky="nsew")
        self.log.tag_configure("err", foreground="#c0392b")
        self.log.tag_configure("ok", foreground="#27ae60")
        self.log.tag_configure("warn", foreground="#b9770e")
        self.log.tag_configure("info", foreground="#2471a3")

        # buttons
        btns = ttk.Frame(self)
        btns.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.btn_start = ttk.Button(btns, text="Start Download", command=self.app.start_download)
        self.btn_start.pack(side="left")
        self.btn_stop = ttk.Button(
            btns, text="Stop", command=self.app.stop_download, state="disabled"
        )
        self.btn_stop.pack(side="left", padx=(8, 0))

    # -- helpers ------------------------------------------------------------

    def append_log(self, msg):
        self.log.configure(state="normal")
        if msg.startswith("✗"):
            tag = "err"
        elif msg.startswith("✓"):
            tag = "ok"
        elif msg.startswith("⊘"):
            tag = "warn"
        elif msg.startswith(("↓", "——", "—")):
            tag = "info"
        else:
            tag = None
        self.log.insert("end", msg + "\n", tag or ())
        self.log.configure(state="disabled")
        self.log.see("end")

    def reset(self, download_dir):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self.append_log("Saving .osz files to:")
        self.append_log(f"  {download_dir}")
        self.append_log("")
        self.update_counts({"downloaded": 0, "skipped": 0, "failed": 0})

    def update_counts(self, stats):
        self.lbl_done.config(text=f"Downloaded: {stats['downloaded']}")
        self.lbl_skip.config(text=f"Skipped: {stats['skipped']}")
        self.lbl_fail.config(text=f"Failed: {stats['failed']}")

    def set_running(self, running):
        self.btn_start.configure(state="disabled" if running else "normal")
        self.btn_stop.configure(state="normal" if running else "disabled")
        self.lbl_state.config(text="Running…" if running else "Finished", foreground="gray")


class SettingsTab(ttk.Frame):
    """Form for the uppercase config vars, saved to .env."""

    HINTS = {
        "USER_ID": "Your osu! profile ID — the digits in osu.ppy.sh/users/<id>, "
                   "or paste the whole profile URL and we'll pull them out",
        "BASE_URL": "History page template — USER_ID is filled in automatically. "
                    "Only change this if osu! changes their API",
        "DOWNLOAD_URL": "Download template — {} is replaced with the beatmapset id",
        "DOWNLOAD_DIR": "Folder where .osz files are saved",
        "OSU_SESSION": "osu_session cookie (optional, but downloads need it)",
    }

    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app = app
        self.vars = {}
        self.lbl_saved = None
        self._build()
        self.load_from_env()

    def _build(self):
        self.columnconfigure(1, weight=1)

        # each field takes two rows: (label + entry) then the hint caption below
        row = 0
        browse_row = None
        for key in SETTING_KEYS:
            ttk.Label(self, text=key, font=("Segoe UI", 9, "bold")).grid(
                row=row, column=0, sticky="w", pady=(10, 2)
            )
            var = tk.StringVar()
            if key in ("BASE_URL", "DOWNLOAD_URL"):
                # tk.Entry (not ttk) so the light-red background actually
                # renders — the Windows vista theme ignores fieldbackground
                entry = tk.Entry(self, textvariable=var, bg="#f8d7da")
            else:
                entry = ttk.Entry(self, textvariable=var)
            entry.grid(row=row, column=1, sticky="ew", padx=(10, 4), pady=(10, 2))
            self.vars[key] = var
            hint = ttk.Label(
                self, text=self.HINTS[key], foreground="gray", font=("Segoe UI", 8)
            )
            hint.grid(
                row=row + 1, column=1, columnspan=2, sticky="w",
                padx=(10, 0), pady=(0, 2),
            )
            if key == "DOWNLOAD_URL":
                # warning banner right under the two URL fields
                ttk.Label(
                    self,
                    text="⚠ These two fields are tied to the osu! API — "
                         "leave them alone unless osu! changes its endpoints.",
                    foreground="#c0392b",
                    font=("Segoe UI", 8, "bold"),
                ).grid(
                    row=row + 2, column=1, columnspan=2, sticky="w",
                    padx=(10, 0), pady=(2, 0),
                )
                row += 1
            if key == "DOWNLOAD_DIR":
                browse_row = row
            row += 2

        # browse button beside the DOWNLOAD_DIR entry only
        self.btn_browse = ttk.Button(self, text="Browse…", command=self._browse_dir)
        self.btn_browse.grid(row=browse_row, column=2, sticky="w", padx=(0, 4), pady=(10, 2))

        note = (
            "• Settings are saved to .env next to main.py\n"
            "• OSU_SESSION is your osu.ppy.sh session cookie "
            "(DevTools → Application → Cookies)\n"
            "• It expires periodically — re-copy it if downloads start "
            "failing with 401/403\n"
            "• Clear a field to fall back to its default"
        )
        ttk.Label(self, text=note, foreground="gray", wraplength=560, justify="left").grid(
            row=row, column=0, columnspan=3, sticky="w", pady=(18, 4)
        )

        row_btns = row + 1
        self.btn_save = ttk.Button(self, text="Save Settings", command=self.app.save_settings)
        self.btn_save.grid(row=row_btns, column=0, sticky="w", pady=(10, 0))
        self.lbl_saved = ttk.Label(self, text="", foreground="#27ae60")
        self.lbl_saved.grid(row=row_btns, column=1, columnspan=2, sticky="w", padx=(10, 0))

    # -- helpers ------------------------------------------------------------

    def load_from_env(self):
        env = load_env(ENV_PATH)
        defaults = {
            "USER_ID": DEFAULT_USER_ID,
            "BASE_URL": DEFAULT_BASE_URL,
            "DOWNLOAD_URL": DEFAULT_DOWNLOAD_URL,
            "DOWNLOAD_DIR": DEFAULT_DOWNLOAD_DIR,
            "OSU_SESSION": "",
        }
        for key, var in self.vars.items():
            var.set(env.get(key, defaults[key]))

    def _browse_dir(self):
        initial = self.vars["DOWNLOAD_DIR"].get() or None
        chosen = filedialog.askdirectory(initialdir=initial)
        if chosen:
            self.vars["DOWNLOAD_DIR"].set(chosen)


class App(tk.Tk):
    """Main window: notebook of Download + Settings tabs."""

    def __init__(self):
        # Give this process a unique AppUserModelID so Windows shows our icon
        # on the taskbar instead of the generic python.exe one. Must happen
        # before the window is created.
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "com.osu.mapsdownloader.app"
            )
        except Exception:
            pass

        super().__init__()
        self.title("osu! Maps Downloader — Player History")
        self.geometry("780x600")
        self.minsize(680, 500)

        if os.path.isfile(ICON_PATH):
            try:
                # default= is required on Windows for the ROOT window icon;
                # forward slashes keep Tcl from mis-parsing backslash paths
                self.iconbitmap(default=ICON_PATH.replace(os.sep, "/"))
            except tk.TclError:
                pass

        self.log_q = queue.Queue()
        self.downloader = None
        self.worker = None

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True)
        self.tab_download = DownloadTab(nb, self)
        self.tab_settings = SettingsTab(nb, self)
        nb.add(self.tab_download, text=" Download ")
        nb.add(self.tab_settings, text=" Settings ")

        self.after(100, self._poll_queue)

    # -- settings ------------------------------------------------------------

    def _read_settings(self):
        env = load_env(ENV_PATH)
        return {
            "user_id": env.get("USER_ID", DEFAULT_USER_ID),
            "base_url": env.get("BASE_URL", DEFAULT_BASE_URL),
            "download_url": env.get("DOWNLOAD_URL", DEFAULT_DOWNLOAD_URL),
            "download_dir": env.get("DOWNLOAD_DIR", DEFAULT_DOWNLOAD_DIR),
            "osu_session": env.get("OSU_SESSION", "") or None,
        }

    def save_settings(self):
        settings = {}
        for key in SETTING_KEYS:
            value = self.tab_settings.vars[key].get().strip()
            if value:  # empty fields fall back to defaults at load time
                settings[key] = value
        save_env(ENV_PATH, settings)
        self.tab_settings.lbl_saved.config(
            text=f"Saved {len(settings)} setting(s) to .env"
        )
        self.after(4000, lambda: self.tab_settings.lbl_saved.config(text=""))

    # -- download lifecycle ---------------------------------------------------

    def start_download(self):
        if self.worker and self.worker.is_alive():
            return
        cfg = self._read_settings()
        if not cfg["user_id"].strip():
            messagebox.showerror(
                "Missing setting",
                "USER_ID is not set. Go to the Settings tab and paste the digits "
                "from your osu! profile URL (osu.ppy.sh/users/<id>).",
            )
            return
        if not cfg["download_dir"]:
            messagebox.showerror(
                "Missing setting",
                "DOWNLOAD_DIR is not set. Go to the Settings tab and save one.",
            )
            return

        self.downloader = BeatmapDownloader(**cfg)
        self.tab_download.reset(cfg["download_dir"])
        self.tab_download.set_running(True)
        self.worker = threading.Thread(target=self._worker_run, daemon=True)
        self.worker.start()

    def stop_download(self):
        if self.downloader:
            self.downloader.request_stop()

    def _worker_run(self):
        stats = self.downloader.download_all(
            log=lambda msg: self.log_q.put(("log", msg)),
            on_progress=lambda s: self.log_q.put(("stats", dict(s))),
        )
        self.log_q.put(("done", stats))

    # -- queue pump (UI thread) -------------------------------------------------

    def _poll_queue(self):
        try:
            while True:
                kind, payload = self.log_q.get_nowait()
                if kind == "log":
                    self.tab_download.append_log(payload)
                elif kind == "stats":
                    self.tab_download.update_counts(payload)
                elif kind == "done":
                    self._on_finished(payload)
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    def _on_finished(self, stats):
        tab = self.tab_download
        tab.set_running(False)
        tab.update_counts(stats)
        tab.append_log("")
        tab.append_log("=" * 50)
        tab.append_log(
            f"Done — Downloaded: {stats['downloaded']}  "
            f"Skipped: {stats['skipped']}  Failed: {stats['failed']}"
        )
        tab.append_log("=" * 50)
        self.worker = None


def main():
    App().mainloop()


if __name__ == "__main__":
    main()

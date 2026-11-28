"""Watch folders; once a download has finished, ask the AI and file it away."""
import argparse
import logging
from logging.handlers import RotatingFileHandler
import sys
import threading
import time
import subprocess
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from . import autostart, brain, extractor, storage, web

log = logging.getLogger("organizer")

TEMP_SUFFIXES = {".crdownload", ".part", ".partial", ".download", ".opdownload", ".tmp"}
DEFAULT_FOLDERS = ["~/Downloads", "~/Desktop", "~/Pictures/Screenshots"]


def is_temp(path: Path) -> bool:
    """Browser partials, hidden scratch files (.goutputstream-*, .~lock.*#), Office locks (~$*)."""
    return path.suffix.lower() in TEMP_SUFFIXES or path.name.startswith((".", "~$"))


def has_temp_sibling(path: Path) -> bool:
    """Firefox keeps an empty `name` next to `name.part` until the download ends."""
    return any(path.with_name(path.name + s).exists() for s in TEMP_SUFFIXES)


def wait_until_stable(path: Path, interval: float = 2.0) -> bool:
    """True once size is unchanged for `interval` seconds; False if the file vanished.

    No timeout: a file whose size keeps changing is still being written.
    """
    last = None
    while True:
        try:
            size = path.stat().st_size
        except FileNotFoundError:
            return False  # renamed/deleted; a later event picks up the new name
        if has_temp_sibling(path):
            size = None  # still downloading, keep waiting
        if size is not None and size == last:
            return True
        last = size
        time.sleep(interval)


class Handler(FileSystemEventHandler):
    def __init__(self, folders, on_ready, interval=2.0):
        self.folders = set(folders)
        self.on_ready = on_ready
        self.interval = interval
        self.pending = set()
        self.lock = threading.Lock()

    def on_created(self, event):
        if not event.is_directory:
            self.submit(Path(event.src_path))

    def on_moved(self, event):  # Chrome/Firefox finish with a rename
        if not event.is_directory:
            self.submit(Path(event.dest_path))

    def submit(self, path: Path):
        # Only top-level files: Week 3 moves files into subfolders of these same dirs.
        if is_temp(path) or path.parent not in self.folders:
            return
        with self.lock:
            if path in self.pending:
                return
            self.pending.add(path)
        # ponytail: one thread per in-flight file; fine for desktop volumes, use a pool if it ever isn't.
        threading.Thread(target=self._wait, args=(path,), daemon=True).start()

    def _wait(self, path: Path):
        try:
            if wait_until_stable(path, self.interval):
                self.on_ready(path)
        except Exception:
            log.exception("Failed on %s", path)
        finally:
            with self.lock:
                self.pending.discard(path)


def watch(folders, on_ready, interval=2.0) -> Observer:
    folders = [Path(f).resolve() for f in folders]
    handler = Handler(folders, on_ready, interval)
    observer = Observer()
    for folder in folders:
        observer.schedule(handler, str(folder), recursive=False)
    observer.start()
    return observer


_ai_lock = threading.Lock()  # one file at a time: local GPU models handle one request well


def ext_of(path: Path) -> str:
    return ".tar" + path.suffix if path.stem.lower().endswith(".tar") else path.suffix


RETRY_SECONDS = 60
MAX_RETRIES = 30  # ~30 min: covers a local model that starts after login


def process(path: Path, dry_run=False) -> bool:
    """Returns True if worth retrying later (AI unreachable or rate-limited)."""
    if storage.was_undone(path):
        log.info("Skipping (you undid it before): %s", path.name)
        return False
    with _ai_lock:
        if not path.exists():
            return False
        folders = sorted(p.name for p in path.parent.iterdir() if p.is_dir() and not p.name.startswith("."))
        try:
            result = brain.classify(path, extractor.extract(path), folders)
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as e:
            http = isinstance(e, urllib.error.HTTPError)
            if not http:
                brain.forget()  # server down or swapped: detect again next time
            brain.last_error = brain.explain(e)
            log.error("AI failed for %s, left untouched: %s (check the AI on the dashboard)",
                      path.name, brain.last_error)
            return not http or e.code in (429, 500, 502, 503)
        brain.last_error = ""
        new_name = result["filename"] + ext_of(path).lower()
        if dry_run:
            log.info("Would move: %s -> %s/%s  (%s)", path.name, result["folder"], new_name, result["summary"])
            return False
        dst = storage.move(path, path.parent / result["folder"], new_name, result["summary"])
        log.info("Moved: %s -> %s/%s  (%s)", path.name, result["folder"], dst.name, result["summary"])
        return False


class Organizer:
    """The running app: watcher + pause switch. The dashboard drives it."""

    def __init__(self, folders, dry_run=False):
        self.dry_run = dry_run
        self.paused_until = 0.0
        self.folders = []
        self.handler = Handler([], self.on_ready)
        self.observer = Observer()
        self.set_folders(folders)
        self.observer.start()

    def set_folders(self, folders) -> list:
        good = []
        for f in folders:
            path = Path(f).expanduser().resolve()
            if path.is_dir():
                good.append(path)
            else:
                log.warning("Skipping missing folder: %s", path)
        self.observer.unschedule_all()
        for path in good:
            self.observer.schedule(self.handler, str(path), recursive=False)
        self.handler.folders = set(good)
        self.folders = good
        log.info("Watching%s: %s", " (dry run, nothing will move)" if self.dry_run else "",
                 ", ".join(map(str, good)) or "nothing")
        return good

    @property
    def paused(self) -> bool:
        return time.time() < self.paused_until

    def on_ready(self, path: Path, attempt=0):
        if self.paused:
            log.info("Paused, left alone: %s", path.name)
            return
        if path.parent not in self.handler.folders:
            return  # folder no longer watched
        log.info("Ready to process: %s", path)
        if process(path, self.dry_run) and attempt < MAX_RETRIES:
            log.info("Will retry %s in %ds", path.name, RETRY_SECONDS)
            t = threading.Timer(RETRY_SECONDS, self.on_ready, (path, attempt + 1))
            t.daemon = True
            t.start()


def already_running() -> bool:
    try:
        with urllib.request.urlopen(web.URL + "/ping", timeout=2) as r:
            return r.read() == b"smart-organizer"
    except OSError:
        return False


def run(args, parser):
    if not args.no_dashboard and already_running():
        log.info("Already running, opening the dashboard: %s", web.URL)
        webbrowser.open(web.URL)  # double-clicking the app again just shows it
        return
    first_run = not storage.CONFIG_PATH.exists()
    cfg = storage.load_config()
    brain.configure(cfg)
    org = Organizer(args.folders or cfg.get("folders") or DEFAULT_FOLDERS, args.dry_run)
    if not org.folders:
        parser.error("no folders to watch")
    if not args.no_dashboard:
        if web.start(org) and first_run:
            webbrowser.open(web.URL)  # first time: show the setup page
    try:
        while org.observer.is_alive():
            org.observer.join(1)
    except KeyboardInterrupt:
        org.observer.stop()
    org.observer.join()


def show(rows):
    for r in rows:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["ts"]))
        state = "undone" if r["undone"] else ""
        print(f"#{r['id']:<4} {when}  {Path(r['src']).name}  ->  {Path(r['dst']).parent.name}/{Path(r['dst']).name}"
              f"  {state}\n       {r['summary']}")
    if not rows:
        print("(nothing yet)")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="organizer", description="AI file organizer.")
    sub = parser.add_subparsers(dest="cmd")
    p_run = sub.add_parser("run", help="watch folders and organize new files (default)")
    p_run.add_argument("folders", nargs="*", help=f"default: {', '.join(DEFAULT_FOLDERS)}")
    p_run.add_argument("--dry-run", action="store_true", help="only print what would happen")
    p_run.add_argument("--no-dashboard", action="store_true", help=f"don't serve http://127.0.0.1:{web.PORT}")
    p_undo = sub.add_parser("undo", help="put a file back (default: the latest move)")
    p_undo.add_argument("id", nargs="?", type=int)
    sub.add_parser("history", help="recent moves")
    p_search = sub.add_parser("search", help="find moved files by name or summary")
    p_search.add_argument("query")
    sub.add_parser("install-autostart", help="start automatically when you log in")
    sub.add_parser("uninstall-autostart", help="stop starting at login")

    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] not in sub.choices and argv[0] not in ("-h", "--help"):
        argv = ["run", *argv]  # `organizer` alone = run
    args = parser.parse_args(argv)
    handlers = [logging.StreamHandler()] if sys.stderr else []  # windowed .exe has no console
    if args.cmd == "run":
        storage.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(storage.DB_PATH.with_name("organizer.log"), maxBytes=1_000_000,
                                            backupCount=1, encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", handlers=handlers)

    if args.cmd == "run":
        run(args, parser)
    elif args.cmd == "undo":
        try:
            print("Restored", storage.undo(args.id))
        except (LookupError, OSError) as e:
            sys.exit(f"Can't undo: {e}")
    elif args.cmd == "history":
        show(storage.history())
    elif args.cmd == "search":
        show(storage.history(50, args.query))
    elif args.cmd in ("install-autostart", "uninstall-autostart"):
        try:
            print(autostart.install() if args.cmd == "install-autostart" else autostart.uninstall())
        except (OSError, subprocess.CalledProcessError) as e:
            sys.exit(f"Auto-start failed: {e}")


if __name__ == "__main__":
    main()

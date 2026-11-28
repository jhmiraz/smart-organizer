"""Weeks 3-4: collision-safe move, SQLite history, undo and search."""
import json
import os
import sqlite3
import time
from pathlib import Path


def _data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
    return Path(base) / "smart-organizer"


DB_PATH = _data_dir() / "history.db"
CONFIG_PATH = _data_dir() / "config.json"


def load_config() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text())
    except (FileNotFoundError, ValueError):
        return {}


def save_config(cfg: dict):
    """Holds the API key: owner-only permissions, written atomically."""
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, CONFIG_PATH)


def _db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("""CREATE TABLE IF NOT EXISTS moves (
        id INTEGER PRIMARY KEY, ts REAL, src TEXT, dst TEXT, summary TEXT,
        created_dir INTEGER, undone INTEGER DEFAULT 0)""")
    return con


def free_path(path: Path) -> Path:
    """report.pdf -> report_1.pdf -> report_2.pdf ... never overwrite."""
    # ponytail: check-then-move can race with another writer; fine for one user's desktop.
    stem, ext, n = path.stem, path.suffix, 1
    while path.exists():
        path = path.with_name(f"{stem}_{n}{ext}")
        n += 1
    return path


def move(src: Path, folder: Path, filename: str, summary: str) -> Path:
    created = not folder.exists()
    folder.mkdir(parents=True, exist_ok=True)
    dst = free_path(folder / filename)
    os.rename(src, dst)  # same drive (subfolder of src's folder), so this is atomic
    with _db() as con:
        con.execute("INSERT INTO moves (ts, src, dst, summary, created_dir) VALUES (?,?,?,?,?)",
                    (time.time(), str(src), str(dst), summary, int(created)))
    return dst


def undo(record_id=None) -> str:
    """Put a file back where it came from. No id = the latest move."""
    with _db() as con:
        q = "SELECT * FROM moves WHERE undone=0 AND " + ("id=?" if record_id else "1=1 ORDER BY id DESC LIMIT 1")
        row = con.execute(q, (record_id,) if record_id else ()).fetchone()
        if not row:
            raise LookupError("nothing to undo" if not record_id else f"no undoable move #{record_id}")
        dst, src = Path(row["dst"]), Path(row["src"])
        if not dst.exists():
            raise FileNotFoundError(f"{dst} is gone (moved or deleted by hand)")
        back = free_path(src)
        os.rename(dst, back)
        con.execute("UPDATE moves SET undone=1, src=? WHERE id=?", (str(back), row["id"]))
    if row["created_dir"]:
        try:
            dst.parent.rmdir()  # only succeeds if empty
        except OSError:
            pass
    return f"#{row['id']}: {dst} -> {back}"


def was_undone(path: Path) -> bool:
    """The user put this file back on purpose: leave it alone."""
    with _db() as con:
        return con.execute("SELECT 1 FROM moves WHERE undone=1 AND src=?", (str(path),)).fetchone() is not None


def history(limit=20, query=None) -> list:
    with _db() as con:
        if query:
            like = f"%{query}%"
            return con.execute("SELECT * FROM moves WHERE dst LIKE ? OR summary LIKE ? OR src LIKE ? "
                               "ORDER BY id DESC LIMIT ?", (like, like, like, limit)).fetchall()
        return con.execute("SELECT * FROM moves ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

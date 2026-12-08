"""Daily SQLite backup: keeps the last 7 copies."""
import logging
import shutil
from datetime import date
from pathlib import Path

log = logging.getLogger(__name__)
BACKUP_DIR = Path("backups")
KEEP = 7


def run_backup(db_path: str, today: date) -> Path:
    BACKUP_DIR.mkdir(exist_ok=True)
    dest = BACKUP_DIR / f"{today.isoformat()}.db"
    shutil.copy2(db_path, dest)
    log.info("Backed up database to %s", dest)
    _prune()
    return dest


def _prune() -> None:
    backups = sorted(BACKUP_DIR.glob("*.db"))
    for old in backups[:-KEEP]:
        old.unlink()
        log.info("Pruned old backup %s", old)

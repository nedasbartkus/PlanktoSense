# scripts/init_db.py
import os, sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get("PLANKTO_DATA", ROOT / "data")) / "plankto.db"

def main():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.execute("PRAGMA foreign_keys = ON")
    current = con.execute("PRAGMA user_version").fetchone()[0]

    for path in sorted((ROOT / "db" / "migrations").glob("*.sql")):
        number = int(path.name.split("_")[0])
        if number <= current:
            continue
        print(f"applying {path.name}")
        con.executescript(path.read_text(encoding="utf-8"))
        con.execute(f"PRAGMA user_version = {number}")
        con.commit()
    con.close()

if __name__ == "__main__":
    main()

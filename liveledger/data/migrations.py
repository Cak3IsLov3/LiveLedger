"""Schema history. Never edit a released entry, always add a new one at the end."""

import sqlite3
from contextlib import closing
from pathlib import Path

MIGRATIONS = [
    # 1
    """
    CREATE TABLE card (
        id INTEGER PRIMARY KEY, item_id TEXT NOT NULL UNIQUE COLLATE NOCASE, name TEXT NOT NULL,
        set_name TEXT NOT NULL, number TEXT NOT NULL, category TEXT NOT NULL, grade TEXT NOT NULL,
        cost TEXT NOT NULL, location TEXT NOT NULL, status TEXT NOT NULL
    );
    CREATE TABLE show (id INTEGER PRIMARY KEY, name TEXT NOT NULL, day TEXT NOT NULL, hours TEXT);
    CREATE TABLE sale (
        id INTEGER PRIMARY KEY,
        show_id INTEGER NOT NULL REFERENCES show(id), card_id INTEGER REFERENCES card(id),
        key TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, order_id TEXT NOT NULL, title TEXT NOT NULL,
        sku TEXT NOT NULL, buyer TEXT NOT NULL, sold_at TEXT NOT NULL, price TEXT NOT NULL,
        order_total TEXT NOT NULL, fee TEXT NOT NULL, fee_estimated INTEGER NOT NULL, net TEXT,
        method TEXT NOT NULL, score INTEGER NOT NULL
    );
    CREATE INDEX sale_show ON sale(show_id);
    CREATE INDEX sale_card ON sale(card_id);
    CREATE TABLE setting (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    """,
    # 2: shipping per card
    "ALTER TABLE card ADD COLUMN shipping TEXT;",
    # 3: lineups and the live event log
    """
    CREATE TABLE lineup (id INTEGER PRIMARY KEY, name TEXT NOT NULL, goal TEXT NOT NULL);
    CREATE TABLE lineup_item (
        id INTEGER PRIMARY KEY, lineup_id INTEGER NOT NULL REFERENCES lineup(id),
        card_id INTEGER NOT NULL REFERENCES card(id), position INTEGER NOT NULL, start_price TEXT NOT NULL,
        UNIQUE (lineup_id, card_id)
    );
    CREATE TABLE live_event (
        id INTEGER PRIMARY KEY, lineup_id INTEGER NOT NULL REFERENCES lineup(id),
        kind TEXT NOT NULL, at TEXT NOT NULL, data TEXT NOT NULL
    );
    CREATE INDEX live_event_lineup ON live_event(lineup_id);
    ALTER TABLE show ADD COLUMN lineup_id INTEGER REFERENCES lineup(id);
    """,
    # 4: ledger lines for the payout check
    """
    CREATE TABLE ledger_line (
        id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, created TEXT NOT NULL, kind TEXT NOT NULL,
        order_id TEXT NOT NULL, message TEXT NOT NULL, amount TEXT NOT NULL, completed INTEGER NOT NULL
    );
    """,
    # 5: more than one of the same item, for sealed products and supplies
    """
    ALTER TABLE card ADD COLUMN quantity INTEGER NOT NULL DEFAULT 1;
    ALTER TABLE card ADD COLUMN sold INTEGER NOT NULL DEFAULT 0;
    UPDATE card SET sold = 1 WHERE status = 'sold';
    ALTER TABLE sale ADD COLUMN quantity INTEGER NOT NULL DEFAULT 1;
    ALTER TABLE lineup_item ADD COLUMN quantity INTEGER NOT NULL DEFAULT 1;
    """,
]


def migrate(path: Path) -> None:
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
        row = db.execute("SELECT version FROM schema_version").fetchone()
        version = row[0] if row else 0
        if version > len(MIGRATIONS):
            raise RuntimeError("This database was made by a newer LiveLedger. Update the app to open it.")
        if version == len(MIGRATIONS):
            return
        if version:
            with closing(sqlite3.connect(f"{path}.bak-v{version}")) as backup:
                db.backup(backup)
        else:
            db.execute("INSERT INTO schema_version VALUES (0)")
        for number, script in enumerate(MIGRATIONS[version:], version + 1):
            try:
                db.executescript(f"BEGIN; {script} UPDATE schema_version SET version = {number}; COMMIT;")
            except sqlite3.Error:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise

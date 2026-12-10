"""
Kleine Daten-Migrationen, die beim Start laufen (idempotent).
"""
from sqlalchemy import text

from app.config import MWST_NORMAL, MWST_REDUZIERT


def migrate_mwst_2024(db) -> int:
    """MwSt-Sätze der Stammdaten auf die seit 1.1.2024 gültigen Werte setzen.

    Betrifft nur Artikel und Vertragsarten (daraus entstehen künftige Belege).
    Bestehende Rechnungen und Kassenbelege bleiben unverändert.
    """
    changed = 0
    for table in ("artikel.articles", "vertraege.contract_types"):
        changed += db.execute(
            text(f"UPDATE {table} SET vat_rate = :neu WHERE vat_rate = 7.7"),
            {"neu": MWST_NORMAL},
        ).rowcount
        changed += db.execute(
            text(f"UPDATE {table} SET vat_rate = :neu WHERE vat_rate = 2.5"),
            {"neu": MWST_REDUZIERT},
        ).rowcount
    db.commit()
    return changed


def add_missing_columns(db) -> list:
    """Spalten ergänzen, die im Modell neu sind, in der Datenbank aber fehlen.

    Base.metadata.create_all() legt nur fehlende Tabellen an, ergänzt aber
    keine neuen Spalten in bestehenden Tabellen. Ergänzt werden nur einfache
    Spalten (kein Primärschlüssel, nicht UNIQUE) – das kann SQLite per
    ALTER TABLE.
    """
    from app.database import Base, engine

    added = []
    for table in Base.metadata.sorted_tables:
        schema = table.schema or "main"
        existing = {
            row[1] for row in db.execute(text(f'PRAGMA "{schema}".table_info("{table.name}")'))
        }
        if not existing:
            continue  # Tabelle fehlt ganz → legt create_all an
        for col in table.columns:
            if col.name in existing or col.primary_key or col.unique:
                continue
            col_type = col.type.compile(dialect=engine.dialect)
            ddl = f'ALTER TABLE "{schema}"."{table.name}" ADD COLUMN "{col.name}" {col_type}'
            default = col.default.arg if col.default is not None and col.default.is_scalar else None
            if isinstance(default, bool):
                ddl += f" DEFAULT {int(default)}"
            elif isinstance(default, (int, float)):
                ddl += f" DEFAULT {default}"
            elif isinstance(default, str):
                ddl += " DEFAULT '" + default.replace("'", "''") + "'"
            db.execute(text(ddl))
            added.append(f"{schema}.{table.name}.{col.name}")
    db.commit()
    return added


def drop_stale_foreign_keys(db) -> list:
    """Tabellen mit Fremdschlüsseln auf Tabellen anderer Datenbankdateien neu aufbauen.

    Ältere Datenbanken enthalten z.B. in finanzen.invoices noch
    "FOREIGN KEY(member_id) REFERENCES members". Seit die Daten auf mehrere
    Dateien verteilt sind (members liegt in stammdaten.db), findet SQLite diese
    Tabelle nicht mehr – mit PRAGMA foreign_keys=ON scheitert dann jedes
    INSERT ("no such table: finanzen.members"). Die Tabelle wird nach dem
    aktuellen Modell (ohne diese Schlüssel) neu angelegt, die Daten kopiert.
    Vorher wird die betroffene Datei nach BACKUPS_DIR gesichert.
    Idempotent: ohne verwaiste Schlüssel passiert nichts.
    """
    import os
    import sqlite3
    from datetime import datetime
    from sqlalchemy import MetaData
    from sqlalchemy.schema import CreateTable
    from app.database import Base, engine, DB_PATHS
    from app.config import BACKUPS_DIR

    todo = []
    for table in Base.metadata.sorted_tables:
        schema = table.schema or "main"
        names = {r[0] for r in db.execute(text(
            f"SELECT name FROM \"{schema}\".sqlite_master WHERE type='table'"))}
        if table.name not in names:
            continue
        fks = db.execute(text(f'PRAGMA "{schema}".foreign_key_list("{table.name}")')).fetchall()
        if not any(fk[2] not in names for fk in fks):
            continue
        old_cols = [r[1] for r in db.execute(text(f'PRAGMA "{schema}".table_info("{table.name}")'))]
        if not set(old_cols) <= {c.name for c in table.columns}:
            print(f"Migration: {schema}.{table.name} übersprungen (Spalten weichen vom Modell ab)")
            continue
        todo.append((schema, table, old_cols))
    db.commit()
    if not todo:
        return []

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    for schema in sorted({s for s, _, _ in todo}):
        src_path = DB_PATHS.get(schema)
        if src_path and os.path.exists(src_path):
            os.makedirs(BACKUPS_DIR, exist_ok=True)
            dst_path = os.path.join(BACKUPS_DIR, f"vor_fk_migration_{stamp}_{os.path.basename(src_path)}")
            src, dst = sqlite3.connect(src_path), sqlite3.connect(dst_path)
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()

    fixed = []
    raw = engine.raw_connection()
    try:
        cur = raw.cursor()
        cur.execute("PRAGMA foreign_keys=OFF")
        for schema, table, old_cols in todo:
            tmp_name = f"{table.name}__neu"
            md = MetaData()
            for fk in table.foreign_keys:  # Zieltabellen mitkopieren (fürs DDL)
                fk.column.table.to_metadata(md)
            tmp = table.to_metadata(md, name=tmp_name)
            ddl = str(CreateTable(tmp).compile(dialect=engine.dialect))
            indexes = [r[0] for r in cur.execute(
                f"SELECT sql FROM \"{schema}\".sqlite_master "
                f"WHERE type='index' AND tbl_name=? AND sql IS NOT NULL", (table.name,))]
            cols = ", ".join(f'"{c}"' for c in old_cols)
            try:
                cur.execute("BEGIN")
                cur.execute(f'DROP TABLE IF EXISTS "{schema}"."{tmp_name}"')
                cur.execute(ddl)
                cur.execute(f'INSERT INTO "{schema}"."{tmp_name}" ({cols}) '
                            f'SELECT {cols} FROM "{schema}"."{table.name}"')
                cur.execute(f'DROP TABLE "{schema}"."{table.name}"')
                cur.execute(f'ALTER TABLE "{schema}"."{tmp_name}" RENAME TO "{table.name}"')
                for idx_sql in indexes:
                    for kw in ("CREATE UNIQUE INDEX ", "CREATE INDEX "):
                        if idx_sql.upper().startswith(kw):
                            idx_sql = kw + f'"{schema}".' + idx_sql[len(kw):]
                            break
                    cur.execute(idx_sql)
                cur.execute("COMMIT")
                fixed.append(f"{schema}.{table.name}")
            except Exception as e:
                cur.execute("ROLLBACK")
                print(f"Migration: {schema}.{table.name} konnte nicht neu aufgebaut werden: {e}")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()
    finally:
        raw.close()
    return fixed


def backfill_checkin_contract(db) -> dict:
    """Alte Check-ins nachträglich mit dem Vertrag verknüpfen (CheckIn.contract_id).

    Nur Zeilen mit contract_id NULL. Kandidaten: Verträge des Mitglieds, die
    zum Check-in-Zeitpunkt gültig waren (Laufzeit, kein Time-Stop, nicht vorher
    beendet, Zeitfenster – app/services/checkin_vertrag.gueltig_am). Eine
    Punktekarte gilt als aufgebraucht, sobald ihr so viele Check-ins zugeordnet
    sind, wie sie Punkte hat. Mehrere Kandidaten → dieselbe Regel wie am Kiosk
    (Zeit-Abo vor Punktekarte, dann der zuerst endende Vertrag). Kein Kandidat →
    bleibt NULL (z.B. Zutritt verweigert). Idempotent; vor der ersten Änderung
    wird checkin.db nach BACKUPS_DIR gesichert (vor_checkin_vertrag_…).

    Betrachtet werden nur Check-ins bis zur höchsten Id beim ersten Lauf
    (Einstellung «checkin_vertrag_bis_id»): neuere Check-ins mit NULL hat der
    Kiosk bewusst ohne Vertrag erfasst (Zutritt verweigert) – die dürfen nicht
    nachträglich z.B. einer aufgebrauchten Karte zugeordnet werden. Noch nicht
    zuordenbare alte Check-ins werden bei jedem Start erneut geprüft (z.B. wenn
    ein Vertrag nachträglich erfasst wurde).
    """
    import os
    import sqlite3
    from collections import defaultdict
    from datetime import datetime
    from app.config import BACKUPS_DIR
    from app.database import DB_PATHS
    from sqlalchemy import func
    from app.models.buchhaltung import FibuEinstellung
    from app.models.checkin import CheckIn
    from app.models.contract import MemberContract
    from app.services import checkin_vertrag as cv

    stats = {"offen": 0, "eindeutig": 0, "mehrdeutig": 0, "ohne": 0}
    db.execute(text('CREATE INDEX IF NOT EXISTS "checkin"."ix_checkin_checkins_contract_id" '
                    'ON "checkins" ("contract_id")'))
    marke = db.get(FibuEinstellung, "checkin_vertrag_bis_id")
    if marke is None:
        marke = FibuEinstellung(schluessel="checkin_vertrag_bis_id",
                                wert=str(db.query(func.max(CheckIn.id)).scalar() or 0))
        db.add(marke)
    db.commit()
    bis_id = int(marke.wert or 0)
    member_ids = [r[0] for r in db.query(CheckIn.member_id).filter(
        CheckIn.contract_id.is_(None), CheckIn.id <= bis_id).distinct()]
    if not member_ids:
        return stats

    vertraege = defaultdict(list)
    for c in db.query(MemberContract).filter(MemberContract.member_id.in_(member_ids)).all():
        vertraege[c.member_id].append(c)

    updates = []                                    # (checkin_id, contract_id)
    for mid in member_ids:
        verbraucht = defaultdict(int)               # Punktekarte → zugeordnete Check-ins
        for ci in db.query(CheckIn).filter(CheckIn.member_id == mid).order_by(CheckIn.checkin_time, CheckIn.id):
            if ci.contract_id is not None:
                verbraucht[ci.contract_id] += 1
                continue
            if ci.id > bis_id:
                continue
            stats["offen"] += 1
            kand = []
            for c in vertraege.get(mid, []):
                if not cv.gueltig_am(c, ci.checkin_time):
                    continue
                if cv.ist_punktekarte(c) and verbraucht[c.id] >= (c.contract_type.punkte_total or 0):
                    continue
                kand.append(c)
            if not kand:
                stats["ohne"] += 1
                continue
            stats["eindeutig" if len(kand) == 1 else "mehrdeutig"] += 1
            wahl = cv.waehle(kand)
            verbraucht[wahl.id] += 1
            updates.append((ci.id, wahl.id))
    db.rollback()                                   # nur gelesen; Sitzung freigeben vor dem Backup
    if not updates:
        return stats

    src_path = DB_PATHS.get("checkin")
    if src_path and os.path.exists(src_path):
        os.makedirs(BACKUPS_DIR, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dst_path = os.path.join(BACKUPS_DIR, f"vor_checkin_vertrag_{stamp}_{os.path.basename(src_path)}")
        src, dst = sqlite3.connect(src_path), sqlite3.connect(dst_path)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()

    for cid, vid in updates:
        db.execute(text('UPDATE "checkin"."checkins" SET contract_id = :v WHERE id = :i AND contract_id IS NULL'),
                   {"v": vid, "i": cid})
    db.commit()
    return stats


def run_all(db) -> None:
    for col in add_missing_columns(db):
        print(f"Migration: Spalte {col} ergänzt")
    for tbl in drop_stale_foreign_keys(db):
        print(f"Migration: verwaiste Fremdschlüssel in {tbl} entfernt (Tabelle neu aufgebaut)")
    n = migrate_mwst_2024(db)
    if n:
        print(f"Migration: MwSt-Satz bei {n} Artikel(n)/Vertragsart(en) aktualisiert")
    st = backfill_checkin_contract(db)
    if st["eindeutig"] + st["mehrdeutig"]:
        # nur ASCII/Latin-1 ausgeben: die Windows-Konsole (cp1252) bricht sonst den Start ab
        print(f"Migration: {st['offen']} Check-ins ohne Vertrag geprüft, zugeordnet "
              f"{st['eindeutig'] + st['mehrdeutig']} (eindeutig {st['eindeutig']}, nach Regel "
              f"{st['mehrdeutig']}), ohne gültigen Vertrag {st['ohne']}")

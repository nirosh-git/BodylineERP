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


def run_all(db) -> None:
    for col in add_missing_columns(db):
        print(f"Migration: Spalte {col} ergänzt")
    n = migrate_mwst_2024(db)
    if n:
        print(f"Migration: MwSt-Satz bei {n} Artikel(n)/Vertragsart(en) aktualisiert")

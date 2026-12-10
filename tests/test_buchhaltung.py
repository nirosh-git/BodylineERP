"""Tests Finanzbuchhaltung (portiert aus TechPrax tests/test_zahlungen.py,
test_rechnen.py, ergaenzt um Abo-Abgrenzung, Rueckerstattung, 10er-Karte,
Periodensperre, Vorsteuer, Methodenwechsel und Treuhand-Export).

Laeuft mit pytest oder ohne:  .venv\\Scripts\\python tests\\test_buchhaltung.py
Arbeitet in einem temporaeren Datenordner – nie mit den echten Datenbanken.
"""
import io
import os
import random
import sys
import tempfile
import zipfile
from datetime import date, datetime, timedelta
from types import SimpleNamespace

_TMP = tempfile.mkdtemp(prefix="bl-fibu-test-")
for _k in ("BODYLINE_DATA_DIR", "BODYLINE_UPLOADS_DIR", "BODYLINE_BACKUPS_DIR"):
    os.environ[_k] = os.path.join(_TMP, _k.split("_")[1].lower())
    os.makedirs(os.environ[_k], exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app.main  # noqa: E402,F401  (registriert alle Modelle)
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.models.buchhaltung import Buchung, Periodensperre  # noqa: E402
from app.models.checkin import CheckIn  # noqa: E402
from app.models.contract import ContractType, MemberContract  # noqa: E402
from app.models.invoice import Invoice, Payment  # noqa: E402
from app.models.member import Member  # noqa: E402
from app.services import buchhaltung as bh  # noqa: E402
from app.services import buchhaltung_abo as ba  # noqa: E402
from app.services import buchhaltung_export as bx  # noqa: E402
from app.services import buchhaltung_mwst as bmw  # noqa: E402

assert "bl-fibu-test-" in str(engine.url), engine.url
Base.metadata.create_all(bind=engine)

Y = date.today().year - 1          # abgeschlossenes Jahr → alle Monate buchbar


# ── Hilfen ───────────────────────────────────────────────────────────────────
def _inv(items, total, inkl=True, sub=None, vat=None, nr="T1", d=date(2026, 1, 1)):
    return SimpleNamespace(items=items, total=total, prices_include_vat=inkl, subtotal=sub, vat_amount=vat,
                           invoice_nr=nr, date=d)


def _it(preis, satz, menge=1, inkl=True):
    return {"description": "x", "quantity": menge, "unit_price": preis, "vat_rate": satz, "price_incl_vat": inkl}


def _sum(zeilen, soll=None, haben=None):
    return round(sum(z["betrag"] for z in zeilen if (soll is None or z["soll"] == soll)
                     and (haben is None or z["haben"] == haben)), 2)


_db = None


def db():
    global _db
    if _db is None:
        _db = SessionLocal()
        bh.ensure_setup(_db)
    return _db


_seq = [0]


def _member():
    _seq[0] += 1
    m = Member(vorname="Test", nachname=f"Mitglied{_seq[0]}")
    db().add(m)
    db().flush()
    return m


def _typ(name="Jahresabo", preis=1200.0, monate=12, punkte=None):
    t = ContractType(name=name, price=preis, duration_months=monate, is_punktekarte=bool(punkte),
                     punkte_total=punkte or 0)
    db().add(t)
    db().flush()
    return t


def _vertrag(t, start, ende, member=None):
    m = member or _member()
    c = MemberContract(member_id=m.id, contract_type_id=t.id, start_date=start, end_date=ende, is_active=True)
    db().add(c)
    db().flush()
    return c


def _abo_rechnung(c, d, betrag=1200.0, satz=8.1, zahlart="bar"):
    _seq[0] += 1
    netto = round(betrag / (1 + satz / 100), 2)
    inv = Invoice(member_id=c.member_id, invoice_nr=f"T-{_seq[0]}", date=d, due_date=d,
                  items=[_it(betrag, satz)], subtotal=netto, vat_amount=round(betrag - netto, 2), total=betrag,
                  paid_amount=betrag if zahlart else 0, status="paid" if zahlart else "sent",
                  notes=f"Vertrag #{c.id}")
    db().add(inv)
    db().flush()
    if zahlart:
        db().add(Payment(invoice_id=inv.id, amount=betrag, date=d, payment_method=zahlart))
    db().commit()
    return inv


def _offen(cid, stichtag):
    z = next(z for z in ba.stand(db(), stichtag)["zeilen"] if z["v"].id == cid)
    return round(z["offen_exakt"], 2), round(z["offen_journal"], 2)


# ── Rechnen (TechPrax-Testvektoren) ──────────────────────────────────────────
def test_mischsatz_kaufmaennisch():
    t = {x["code"]: x for x in bh.rechnung_teile(_inv([_it(100, 8.1), _it(50, 2.6)], 150.0))}
    assert (t["normal"]["netto"], t["normal"]["mwst"]) == (92.51, 7.49)
    assert (t["reduziert"]["netto"], t["reduziert"]["mwst"]) == (48.73, 1.27)
    assert round(sum(x["brutto"] for x in t.values()), 2) == 150.0


def test_minuszeile():
    z = bh.rechnung_zeilen(_inv([_it(200, 8.1), _it(-50, 2.6)], 150.0))
    assert _sum(z, "1100", "3400") == 185.01 and _sum(z, "1100", "2200") == 14.99
    assert _sum(z, "3400", "1100") == 48.73 and _sum(z, "2200", "1100") == 1.27
    assert round(_sum(z, soll="1100") - _sum(z, haben="1100"), 2) == 150.0


def test_gutschrift():
    z = bh.rechnung_zeilen(_inv([_it(-100, 8.1)], -100.0))
    assert _sum(z, "2200", "1100") == 7.49 and _sum(z, "3400", "1100") == 92.51


def test_zufall_debitor_gleich_total():
    rnd = random.Random(42)
    for _ in range(500):
        items = [_it(round(rnd.uniform(-80, 400), 2), rnd.choice([8.1, 2.6, 3.8, 0]), rnd.randint(1, 3),
                     inkl=True) for _ in range(rnd.randint(1, 5))]
        brutto = round(sum(i["unit_price"] * i["quantity"] for i in items), 2)
        if not brutto:
            continue
        z = bh.rechnung_zeilen(_inv(items, brutto))
        assert round(_sum(z, soll="1100") - _sum(z, haben="1100"), 2) == brutto
        # Nettopreise (manuelle Rechnung)
        items_n = [dict(i, price_incl_vat=False) for i in items]
        sub = round(sum(i["unit_price"] * i["quantity"] for i in items_n), 2)
        vat = round(sum(i["unit_price"] * i["quantity"] * i["vat_rate"] / 100 for i in items_n), 2)
        z = bh.rechnung_zeilen(_inv(items_n, round(sub + vat, 2), inkl=False, sub=sub, vat=vat))
        assert round(_sum(z, soll="1100") - _sum(z, haben="1100"), 2) == round(sub + vat, 2)


def test_zahlung_geldkonten():
    for art, konto in (("bar", "1000"), ("karte", "1030"), ("twint", "1030"), ("bank", "1020"), ("qr", "1020")):
        z = bh.zahlung_zeilen(SimpleNamespace(id=1, amount=50.0, date=date(2026, 1, 1), payment_method=art),
                              _inv([], 50.0), ks=bh.EINSTELLUNG_VORGABEN)
        assert (z[0]["soll"], z[0]["haben"], z[0]["betrag"]) == (konto, "1100", 50.0), art


def test_datev_format():
    b = SimpleNamespace(betrag=1234.5, soll="1100", haben="3400", datum=date(2026, 3, 7), beleg_nr="X" * 40,
                        herkunft="rechnung:1", text="T" * 80)
    lines = bx.datev_bytes([b]).decode("utf-8-sig").splitlines()
    assert lines[0].startswith("Umsatz (ohne Soll/Haben-Kennzeichen);Soll/Haben-Kennzeichen;WKZ Umsatz")
    f = lines[1].split(";")
    assert f[:3] == ["1234,50", "S", "CHF"] and f[6:8] == ["1100", "3400"] and f[9] == "0703"
    assert len(f[10]) == 36 and len(f[13]) == 60


# ── Abo-Abgrenzung im Journal ────────────────────────────────────────────────
def test_abo_jahresabo_bar_1_3():
    t = _typ()
    a = _vertrag(t, date(Y, 3, 1), date(Y + 1, 3, 1))           # Jahrestag: letzter Tag 28.2.
    b = _vertrag(t, date(Y, 1, 1), date(Y + 1, 1, 1))           # Kalenderjahr
    ia = _abo_rechnung(a, date(Y, 3, 1))
    _abo_rechnung(b, date(Y, 3, 1))
    st = bh.sync(db())
    assert st["neu"] > 0
    netto = 1110.08                                              # 1200 / 1.081
    # MWST sofort voll geschuldet (89.92 je Rechnung)
    mw = db().query(Buchung).filter(Buchung.herkunft == f"rechnung:{ia.id}", Buchung.haben == "2200").one()
    assert mw.betrag == 89.92 and mw.datum == date(Y, 3, 1)
    tage = (date(Y + 1, 3, 1) - date(Y, 3, 1)).days               # 365 (oder 366)
    rest_a = round(netto * (tage - 122) / tage, 2)               # 1.3.–30.6. = 122 Tage verbraucht
    assert _offen(a.id, date(Y, 6, 30)) == (rest_a, rest_a)
    tage_b = (date(Y + 1, 1, 1) - date(Y, 1, 1)).days
    rest_b = round(netto * (tage_b - 181) / tage_b, 2)           # 184/365 offen
    assert _offen(b.id, date(Y, 6, 30)) == (rest_b, rest_b)
    if tage == 365:
        assert (rest_a, rest_b) == (739.04, 559.60)
    s = ba.stand(db(), date(Y, 6, 30))
    assert abs(s["differenz"]) < 0.005 and abs(s["saldo_konto"] - s["summe_journal"]) < 0.005
    # Idempotenz: zweiter Abgleich bucht nichts
    st2 = bh.sync(db())
    assert st2["neu"] == 0 and st2["storniert"] == 0
    assert not [x for x in bh.pruefungen(db()) if x["art"] == "fehler"]


def test_abo_rueckerstattung():
    t = _typ()
    c = _vertrag(t, date(Y, 4, 1), date(Y + 1, 4, 1))
    _abo_rechnung(c, date(Y, 4, 1), zahlart="bank")
    bh.sync(db())
    exakt, _ = _offen(c.id, date(Y, 9, 30))
    mw_vorher = -bh.saldo(db(), "2200")
    brutto = round(exakt * 1.081, 2)
    r = ba.rueckerstattung(db(), c.id, brutto, "bar", date(Y, 9, 30), beenden=True)
    bh.sync(db())
    assert _offen(c.id, date(Y, 12, 31)) == (0.0, 0.0)
    assert round(mw_vorher - (-bh.saldo(db(), "2200")), 2) == r["mwst"] > 0
    gut = db().query(Buchung).filter(Buchung.beleg_nr == r["gutschrift"], Buchung.storniert == False).all()  # noqa
    assert any(b.soll == "2030" and b.haben == "1100" for b in gut)
    assert any(b.soll == "1100" and b.haben == "1000" and b.betrag == brutto for b in gut)


def test_abo_pause_verlaengert():
    t = _typ()
    c = _vertrag(t, date(Y, 1, 1), date(Y + 1, 1, 1))
    c.paused_from, c.paused_to = date(Y, 5, 1), date(Y, 5, 31)
    _abo_rechnung(c, date(Y, 1, 1))
    bh.sync(db())
    v = ba.vertraege(db(), bh.kontoset(db()), True, "ausgenommen")[c.id]
    assert v.ende == date(Y, 12, 31) + timedelta(days=31)
    assert v.ertrag_kum(date(Y, 5, 31)) == v.ertrag_kum(date(Y, 4, 30))   # Ertrag ruht


def test_zehnerkarte_eintritte():
    t = _typ("10er Karte", 120.0, 12, punkte=10)
    c = _vertrag(t, date(Y, 3, 27), date(Y + 1, 3, 27))
    _abo_rechnung(c, date(Y, 3, 27), 120.0, zahlart="karte")
    for d in (date(Y, 4, 3), date(Y, 4, 10), date(Y, 4, 17), date(Y, 5, 5)):
        db().add(CheckIn(member_id=c.member_id, checkin_time=datetime.combine(d, datetime.min.time())))
    db().commit()
    bh.sync(db())
    v = ba.vertraege(db(), bh.kontoset(db()), True, "ausgenommen")[c.id]
    assert v.methode == "eintritte"
    assert _offen(c.id, date(Y, 5, 31)) == (66.61, 66.61)        # 111.01 × 6/10 offen
    assert _offen(c.id, date(Y + 1, 3, 26))[0] == 0.0            # Rest bei Ablauf


def test_periodensperre_gegenbuchung():
    t = _typ()
    c = _vertrag(t, date(Y, 1, 1), date(Y + 1, 1, 1))
    inv = _abo_rechnung(c, date(Y, 1, 1))
    bh.sync(db())
    db().add(Periodensperre(gesperrt_bis=date(Y, 6, 30), gesperrt_von="test"))
    db().commit()
    try:
        inv.status = "cancelled"
        db().commit()
        st = bh.sync(db())
        assert st["gegenbuchungen"] > 0
        gb = db().query(Buchung).filter(Buchung.herkunft == f"rechnung:{inv.id}",
                                        Buchung.storno_von_id != None).all()  # noqa: E711
        assert gb and all(b.datum == date(Y, 7, 1) for b in gb)
        try:
            bh.manuell_buchen(db(), date(Y, 5, 1), "", "x", "6000", "1000", 10)
            raise AssertionError("gesperrte Periode muss abgelehnt werden")
        except bh.BuchungsFehler:
            db().rollback()
    finally:
        db().query(Periodensperre).delete()
        db().commit()
        bh.sync(db())


def test_vorsteuer_und_methodenwechsel():
    d1, d2 = date(Y, 2, 10), date(Y, 11, 10)
    z = bh.manuell_buchen(db(), d1, "E-1", "Reinigungsmittel", "6000", "1020", 108.10, "normal", "inkl")
    assert sorted((b.soll, b.haben, b.betrag) for b in z) == [("1171", "1020", 8.1), ("6000", "1020", 100.0)]
    z = bh.manuell_buchen(db(), d1, "E-2", "Getränke Einkauf", "4200", "1020", 102.60, "reduziert", "inkl")
    assert ("1170", "1020", 2.6) in [(b.soll, b.haben, b.betrag) for b in z]
    e = bmw.berechnen(db(), date(Y, 1, 1), date(Y, 3, 31))
    assert e["methode"] == "effektiv" and e["ziffern"]["405"] >= 8.1 and e["ziffern"]["400"] >= 2.6
    # Wechsel auf Saldosteuersatz ab 1.10. – fruehere Perioden bleiben effektiv
    bh.einstellung_ab(db(), "abrechnungsart", "saldo", date(Y, 10, 1))
    db().commit()
    try:
        assert bmw.methode(db(), d1) == "effektiv" and bmw.methode(db(), d2) == "saldo"
        assert bmw.berechnen(db(), date(Y, 1, 1), date(Y, 3, 31))["methode"] == "effektiv"
        z = bh.manuell_buchen(db(), d2, "E-3", "Reinigungsmittel", "6000", "1020", 108.10, "normal", "inkl")
        assert [(b.soll, b.betrag) for b in z] == [("6000", 108.1)]      # kein Vorsteuerabzug
    finally:
        bh.einstellung_setzen(db(), "abrechnungsart_verlauf", "[]")
        bh.einstellung_setzen(db(), "abrechnungsart", "effektiv")
        db().commit()


def test_treuhand_zip():
    bh.sync(db())
    data = bx.treuhand_zip(db(), date(Y, 1, 1), date(Y, 12, 31), str(Y), "test")
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    for n in ("buchungsjournal.csv", "kontenplan.csv", "saldenliste.csv", "debitoren.csv", "abo-abgrenzung.csv",
              "mwst.txt", "INDEX.txt", f"buchhaltung-{Y}.xlsx", "berichte/bilanz-erfolgsrechnung.pdf",
              "berichte/saldenliste.pdf"):
        assert n in names, n
    assert not any(n.startswith("datev") for n in names)
    zf = zipfile.ZipFile(io.BytesIO(data))
    kopf = zf.read("buchungsjournal.csv").decode("utf-8-sig").splitlines()[0]
    assert kopf == "Datum;Beleg-Nr;Soll;Haben;Betrag;MWST-Code;MWST-Satz;MWST-Betrag;Text;Herkunft;Kostenstelle"
    assert "(ausgeglichen)" in zf.read("INDEX.txt").decode("utf-8")
    data = bx.treuhand_zip(db(), date(Y, 1, 1), date(Y, 12, 31), str(Y), "test",
                           formate=bx.STANDARD_FORMATE + ["datev"])
    assert f"datev-buchungsstapel-{Y}.csv" in zipfile.ZipFile(io.BytesIO(data)).namelist()


def test_journal_ausgeglichen():
    sl = bh.saldenliste(db(), date(Y, 1, 1), date(Y + 1, 12, 31))
    assert not sl["differenz"] and sl["total_soll"] == sl["total_haben"]


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items(), key=lambda x: 0) if n.startswith("test_") and callable(f)]
    fehler = 0
    for n, f in tests:
        try:
            f()
            print(f"ok    {n}")
        except Exception as e:  # noqa: BLE001
            fehler += 1
            import traceback
            print(f"FAIL  {n}: {e!r}")
            traceback.print_exc()
    print(f"\n{len(tests) - fehler}/{len(tests)} Tests bestanden")
    sys.exit(1 if fehler else 0)

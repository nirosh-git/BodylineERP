"""Tests Bankanbindung: camt-Parser, EBICS-Client (Versionswahl), Bankabgleich.

Portiert aus erp-techprax tests/test_bank_parser_camt08.py und tests/test_camt_version.py,
ergänzt um Sammelbuchungen, camt.054, Dedup, Auto-Zuordnung per QR-Referenz,
Vorschläge, Rückgängig, CSV und «Sidecar nicht erreichbar».

Läuft mit pytest oder ohne:  .venv\\Scripts\\python tests\\test_bank.py
Arbeitet in einem temporären Datenordner – nie mit den echten Datenbanken.
Die Beispieldateien sind von Hand geschrieben (erfundene Namen und IBAN).
"""
import io
import os
import sys
import tempfile
import zipfile
from datetime import date, timedelta

_TMP = tempfile.mkdtemp(prefix="bl-bank-test-")
for _k in ("BODYLINE_DATA_DIR", "BODYLINE_UPLOADS_DIR", "BODYLINE_BACKUPS_DIR"):
    os.environ[_k] = os.path.join(_TMP, _k.split("_")[1].lower())
    os.makedirs(os.environ[_k], exist_ok=True)
os.environ["EBICS_SIDECAR_URL"] = "http://127.0.0.1:9"      # dort läuft nichts
os.environ["EBICS_KEYRING_PASSWORD"] = "test-passwort-123"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app.main  # noqa: E402,F401  (registriert alle Modelle)
import app.routers.bank  # noqa: E402,F401  (Bank-Modelle)
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.models.bank import BankBewegung, EbicsVerbindung  # noqa: E402
from app.models.invoice import Invoice, Payment  # noqa: E402
from app.models.member import Member  # noqa: E402
from app.services import bankabgleich as ba  # noqa: E402
from app.services.bankkanal import Abruf, ebics  # noqa: E402
from app.services.bankkanal.camt import normalisiere_referenz, parse_camt  # noqa: E402
from app.services.bankkanal.datei import DateiKanal  # noqa: E402
from app.services.bankkanal.ebics import EbicsSidecarError  # noqa: E402

assert "bl-bank-test-" in str(engine.url), engine.url
Base.metadata.create_all(bind=engine)

IBAN = "CH9300762011623852957"
QRR = "210000000003139471430009017"


# ── Beispieldateien ──────────────────────────────────────────────────────────
def _partei(tag, name, version, bank=False):
    if not name:
        return ""
    if bank:
        return f"<{tag}><Agt><FinInstnId><Nm>{name}</Nm></FinInstnId></Agt></{tag}>"
    if version in ("08", "10"):
        return f"<{tag}><Pty><Nm>{name}</Nm></Pty></{tag}>"
    return f"<{tag}><Nm>{name}</Nm></{tag}>"


def _tx(betrag=None, richtung=None, text="", ref="", dbtr="", cdtr="", dbtr_iban="", version="08",
        dbtr_bank=False, acct_ref="", e2e=""):
    rmt = ((f"<Strd><CdtrRefInf><Tp><CdOrPrtry><Prtry>QRR</Prtry></CdOrPrtry></Tp><Ref>{ref}</Ref></CdtrRefInf></Strd>"
            if ref else "") + (f"<Ustrd>{text}</Ustrd>" if text else ""))
    konto = f"<DbtrAcct><Id><IBAN>{dbtr_iban}</IBAN></Id></DbtrAcct>" if dbtr_iban else ""
    parteien = _partei("Dbtr", dbtr, version, dbtr_bank) + konto + _partei("Cdtr", cdtr, version)
    refs = (f"<Refs>{f'<AcctSvcrRef>{acct_ref}</AcctSvcrRef>' if acct_ref else ''}"
            f"{f'<EndToEndId>{e2e}</EndToEndId>' if e2e else ''}</Refs>") if (acct_ref or e2e) else ""
    amt = f'<Amt Ccy="CHF">{betrag:.2f}</Amt>' if betrag is not None else ""
    cdi = f"<CdtDbtInd>{richtung}</CdtDbtInd>" if richtung else ""
    return (f"<TxDtls>{refs}{amt}{cdi}{f'<RltdPties>{parteien}</RltdPties>' if parteien else ''}"
            f"{f'<RmtInf>{rmt}</RmtInf>' if rmt else ''}</TxDtls>")


def _zeile(betrag, richtung, tag="2026-11-16", txs=None, ntry_ref="", batch=0, **kw):
    txs = txs if txs is not None else [_tx(**kw)]
    btch = f"<Btch><NbOfTxs>{batch}</NbOfTxs></Btch>" if batch else ""
    return (f'<Ntry><Amt Ccy="CHF">{betrag:.2f}</Amt><CdtDbtInd>{richtung}</CdtDbtInd><Sts><Cd>BOOK</Cd></Sts>'
            f'<BookgDt><Dt>{tag}</Dt></BookgDt><ValDt><Dt>{tag}</Dt></ValDt>'
            f'{f"<AcctSvcrRef>{ntry_ref}</AcctSvcrRef>" if ntry_ref else ""}'
            f'<NtryDtls>{btch}{"".join(txs)}</NtryDtls></Ntry>')


def _auszug(zeilen, version="08", typ="053"):
    huelle, block = {"053": ("BkToCstmrStmt", "Stmt"), "054": ("BkToCstmrDbtCdtNtfctn", "Ntfctn"),
                     "052": ("BkToCstmrAcctRpt", "Rpt")}[typ]
    return (f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.{typ}.001.{version}"><{huelle}>'
            f'<GrpHdr><MsgId>MSG-{typ}-{version}</MsgId></GrpHdr><{block}><Id>STMT-1</Id>'
            f'<Acct><Id><IBAN>{IBAN}</IBAN></Id></Acct>{"".join(zeilen)}</{block}></{huelle}></Document>')


def _zeilen(version):
    """Eingang mit QR-Referenz, Eingang ohne Referenz, Ausgang an Lieferanten, Bankspesen ohne Gegenpartei."""
    return [
        _zeile(1871.00, "CRDT", text="Rechnung INV20260031", ref=QRR, dbtr="Alpenbau Muster AG",
               dbtr_iban="CH5604835012345678009", version=version),
        _zeile(250.00, "CRDT", text="Anzahlung Service", dbtr="Reto Beispiel", dbtr_iban="CH4431999123000889012",
               version=version),
        _zeile(480.50, "DBIT", text="Lieferung 4471", cdtr="Hydraulik Probe GmbH", version=version),
        _zeile(12.00, "DBIT", text="Kontoführung November", version=version),
    ]


def _namen(erg):
    return [b["gegenpartei"] for b in erg["bewegungen"]]


# ── Parser (portiert aus test_bank_parser_camt08.py) ─────────────────────────
def test_name_der_gegenpartei_in_jeder_version():
    for version in ("04", "08", "10"):
        e = parse_camt(_auszug(_zeilen(version), version))
        assert e["typ"] == "camt.053" and e["version"] == version and e["konten"] == [IBAN]
        assert _namen(e) == ["Alpenbau Muster AG", "Reto Beispiel", "Hydraulik Probe GmbH", ""], (version, _namen(e))
        a, b, c, d = e["bewegungen"]
        assert (a["betrag"], a["richtung"], a["referenz"], a["referenz_typ"], a["gegenpartei_iban"]) == (
            1871.00, "CRDT", QRR, "QRR", "CH5604835012345678009")
        assert (b["betrag"], b["referenz"], b["text"]) == (250.00, "", "Anzahlung Service")
        assert (c["betrag"], c["richtung"], c["gegenpartei_iban"]) == (480.50, "DBIT", "")
        assert (d["betrag"], d["text"], d["buchungsdatum"]) == (12.00, "Kontoführung November", date(2026, 11, 16))


def test_version_04_und_08_ergeben_dieselben_zeilen():
    def ohne_typ(e):
        return [{k: v for k, v in b.items() if k not in ("camt_typ",)} for b in e["bewegungen"]]
    alt = ohne_typ(parse_camt(_auszug(_zeilen("04"), "04")))
    neu = ohne_typ(parse_camt(_auszug(_zeilen("08"), "08")))
    assert alt == neu          # auch derselbe Dedup-Schlüssel → kein Doppel bei Versionswechsel


def test_gegenpartei_ist_eine_bank():
    e = parse_camt(_auszug([_zeile(900.00, "CRDT", text="Gutschrift", dbtr="Berner Musterbank AG", dbtr_bank=True)]))
    assert _namen(e) == ["Berner Musterbank AG"]


def test_richtung_bestimmt_die_gegenpartei():
    e = parse_camt(_auszug([
        _zeile(100.00, "CRDT", dbtr="Zahler AG", cdtr="Fitnesszentrum Bodyline GmbH"),
        _zeile(100.00, "DBIT", dbtr="Fitnesszentrum Bodyline GmbH", cdtr="Empfänger GmbH"),
    ]))
    assert _namen(e) == ["Zahler AG", "Empfänger GmbH"]


# ── Parser: Erweiterungen ────────────────────────────────────────────────────
def test_sammelbuchung_wird_aufgeteilt():
    e = parse_camt(_auszug([_zeile(300.00, "CRDT", ntry_ref="SAMMEL-1", batch=2, txs=[
        _tx(120.00, "CRDT", ref="000000000000000000000012345", dbtr="Anna Muster"),
        _tx(180.00, "CRDT", ref="000000000000000000000067890", dbtr="Bruno Beispiel"),
    ])]))
    bs = e["bewegungen"]
    assert [(b["betrag"], b["gegenpartei"]) for b in bs] == [(120.00, "Anna Muster"), (180.00, "Bruno Beispiel")]
    assert len({b["dedup_key"] for b in bs}) == 2 and not any(b["sammel"] for b in bs)


def test_sammelbuchung_ohne_details_ist_markiert():
    e = parse_camt(_auszug([_zeile(300.00, "CRDT", ntry_ref="SAMMEL-2", batch=3, txs=[])]))
    assert len(e["bewegungen"]) == 1 and e["bewegungen"][0]["sammel"]


def test_camt054_und_camt052():
    e = parse_camt(_auszug([_zeile(50.00, "CRDT", ref=QRR, dbtr="Clara Test")], "08", "054"))
    assert e["typ"] == "camt.054" and e["camt_typ"] == "camt.054.001.08" and _namen(e) == ["Clara Test"]
    vorgemerkt = _zeile(10.00, "CRDT", dbtr="X").replace("<Cd>BOOK</Cd>", "<Cd>PDNG</Cd>")
    e = parse_camt(_auszug([vorgemerkt, _zeile(20.00, "CRDT", dbtr="Y")], "08", "052"))
    assert e["typ"] == "camt.052" and [b["betrag"] for b in e["bewegungen"]] == [20.00]


def test_dedup_schluessel():
    gleiche = [_zeile(100.00, "CRDT", text="Rechnung", dbtr="Anna Muster"),
               _zeile(100.00, "CRDT", text="Rechnung", dbtr="Anna Muster")]
    k1 = [b["dedup_key"] for b in parse_camt(_auszug(gleiche))["bewegungen"]]
    k2 = [b["dedup_key"] for b in parse_camt(_auszug(gleiche))["bewegungen"]]
    assert len(set(k1)) == 2 and k1 == k2           # zwei echte Zahlungen, stabil beim zweiten Abruf
    mit_ref = parse_camt(_auszug([_zeile(5.0, "CRDT", acct_ref="BANK-REF-77")]))["bewegungen"][0]
    gleich = parse_camt(_auszug([_zeile(5.0, "CRDT", acct_ref="BANK-REF-77", tag="2026-11-17")]))["bewegungen"][0]
    assert mit_ref["acct_svcr_ref"] == "BANK-REF-77" and mit_ref["dedup_key"] == gleich["dedup_key"]


def test_referenz_normalisieren():
    assert normalisiere_referenz("21 00000 00003 13947 14300 09017") == normalisiere_referenz(QRR)
    assert normalisiere_referenz("rf18 5390 0754 7034") == "RF18539007547034"


def test_ungueltiges_xml():
    try:
        parse_camt(b"<kaputt")
    except ValueError as e:
        assert "XML" in str(e)
    else:
        raise AssertionError("Fehler erwartet")


def test_zip_upload_wird_entpackt():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("a.xml", _auszug(_zeilen("08")))
        zf.writestr("readme.txt", "kein camt")
    abruf = DateiKanal([("auszug.zip", buf.getvalue())]).auszuege_holen()
    assert [n for n, _ in abruf.dateien] == ["a.xml"]


# ── EBICS-Client (portiert aus test_camt_version.py) ─────────────────────────
class _Patch:
    def __init__(self, antworten):
        self.antworten, self.log, self.alt = antworten, [], None

    def __enter__(self):
        self.alt = ebics.download

        def download(v, btf, start=None, end=None, parser_format=None):
            self.log.append((btf["ServiceName"], btf["Scope"], btf["MsgName"], btf["MsgNameVersion"]))
            a = self.antworten[btf["MsgNameVersion"]]
            if isinstance(a, Exception):
                raise a
            return a
        ebics.download = download
        return self.log

    def __exit__(self, *a):
        ebics.download = self.alt


def test_version_08_zuerst():
    with _Patch({"08": [b"<camt/>"], "04": [b"alt"]}) as log:
        erg = ebics.camt053_abholen(object())
    assert erg == {"dateien": [b"<camt/>"], "version": "08", "versuche": []}
    assert log == [("EOP", "CH", "camt.053", "08")]


def test_rueckfall_auf_04_wenn_08_abgelehnt():
    with _Patch({"08": EbicsSidecarError("Auftragsart unzulässig", code="091005"), "04": [b"alt"]}) as log:
        erg = ebics.camt053_abholen(object())
    assert erg["dateien"] == [b"alt"] and erg["version"] == "04"
    assert erg["versuche"][0][0] == "08" and "unzulässig" in erg["versuche"][0][1]
    assert [a[3] for a in log] == ["08", "04"]


def test_keine_daten_ist_kein_fehler_und_kein_rueckfall():
    with _Patch({"08": EbicsSidecarError("No download data", code="090005",
                                         meaning="EBICS_NO_DOWNLOAD_DATA_AVAILABLE"),
                 "04": AssertionError("darf nicht aufgerufen werden")}) as log:
        erg = ebics.camt053_abholen(object())
    assert erg == {"dateien": [], "version": "08", "versuche": []} and len(log) == 1


def test_beide_abgelehnt_wirft_fehler():
    with _Patch({"08": EbicsSidecarError("unzulässig 08"), "04": EbicsSidecarError("unzulässig 04")}):
        try:
            ebics.camt053_abholen(object())
        except EbicsSidecarError as e:
            assert "04" in str(e)
        else:
            raise AssertionError("Fehler erwartet")


def test_sidecar_nicht_erreichbar():
    v = EbicsVerbindung(connection_id="t", host_id="H", host_url="https://bank.example", partner_id="P", user_id="U")
    s = ebics.erreichbar()
    assert s["ok"] is False and "nicht erreichbar" in s["fehler"]
    try:
        ebics.camt053_abholen(v)
    except EbicsSidecarError as e:
        assert e.unerreichbar and "test-passwort-123" not in str(e)
    else:
        raise AssertionError("Fehler erwartet")


# ── Bankabgleich mit Datenbank ───────────────────────────────────────────────
_db = None


def db():
    global _db
    if _db is None:
        _db = SessionLocal()
    return _db


_seq = [0]


def _rechnung(total, ref=None, vorname="Anna", nachname="Muster", knr=None, status="sent"):
    _seq[0] += 1
    m = Member(vorname=vorname, nachname=nachname, kundennummer=knr)
    db().add(m)
    db().flush()
    inv = Invoice(member_id=m.id, invoice_nr=f"2026-T{_seq[0]:03d}", date=date(2026, 11, 1),
                  due_date=date(2026, 11, 30), items=[], total=total, paid_amount=0.0, status=status,
                  payment_reference=ref)
    db().add(inv)
    db().commit()
    return inv


def _import(xml, name="auszug.xml"):
    return ba.importieren(db(), Abruf(dateien=[(name, xml.encode("utf-8") if isinstance(xml, str) else xml)]),
                          "test")


def test_import_idempotent_und_auto_zuordnung():
    inv = _rechnung(1871.00, ref=QRR)
    xml = _auszug(_zeilen("08"))
    s1 = _import(xml)
    assert (s1["neu"], s1["doppelt"], s1["auto"], s1["ausgang"]) == (4, 0, 1, 2), s1
    db().refresh(inv)
    assert inv.status == "paid" and inv.paid_amount == 1871.00
    p = db().query(Payment).filter(Payment.invoice_id == inv.id).one()
    assert (p.payment_method, p.date, p.amount) == ("qr", date(2026, 11, 16), 1871.00)
    # derselbe Auszug nochmals (auch als Version 04): nichts Neues, keine zweite Zahlung
    s2 = _import(xml)
    s3 = _import(_auszug(_zeilen("04"), "04"))
    assert (s2["neu"], s2["doppelt"], s3["neu"], s3["doppelt"]) == (0, 4, 0, 4)
    assert db().query(Payment).filter(Payment.invoice_id == inv.id).count() == 1
    ausg = db().query(BankBewegung).filter(BankBewegung.richtung == "DBIT").all()
    assert {b.status for b in ausg} == {"ausgabe"} and all(b.invoice_id is None for b in ausg)


def test_teilzahlung_und_rueckgaengig():
    ref = "000000000000000000000055551"
    inv = _rechnung(500.00, ref=ref, status="overdue")
    _import(_auszug([_zeile(200.00, "CRDT", ref=ref, dbtr="Teil Zahler", tag="2026-11-20")]), "teil.xml")
    db().refresh(inv)
    assert inv.status == "partial" and inv.paid_amount == 200.00
    bew = db().query(BankBewegung).filter(BankBewegung.invoice_id == inv.id).one()
    assert bew.status == "zugeordnet" and bew.zuordnung_art == "auto" and "Teilzahlung" in (bew.notiz or "")
    ba.rueckgaengig(db(), bew, "test")
    db().commit()
    db().refresh(inv)
    assert inv.status == "overdue" and inv.paid_amount == 0 and bew.status == "offen" and bew.auto_gesperrt
    assert db().query(Payment).filter(Payment.invoice_id == inv.id).count() == 0
    assert ba.auto_zuordnen(db(), "test") == 0          # nach Rückgängig nicht wieder automatisch


def test_vorschlag_name_betrag_und_manuell():
    inv = _rechnung(89.00, vorname="Lea", nachname="Vorschlag", knr="10077")
    andere = _rechnung(89.00, vorname="Max", nachname="Anders")
    _import(_auszug([_zeile(89.00, "CRDT", dbtr="Lea Vorschlag", text="Abo Kundennr 10077", tag="2026-11-21")]),
            "name.xml")
    bew = db().query(BankBewegung).filter(BankBewegung.gegenpartei == "Lea Vorschlag").one()
    assert bew.status == "offen"
    vs = ba.vorschlaege(bew, ba.offene_rechnungen(db()), ba.rechnungen_je_ref(db()))
    assert vs["treffer"][0][0].id == inv.id, vs
    assert "Name" in vs["treffer"][0][2] and "Kundennummer" in vs["treffer"][0][2]
    assert all(t[0].id != andere.id or t[1] < vs["treffer"][0][1] for t in vs["treffer"])
    ba.zuordnen(db(), bew, inv, "test", art="manuell")
    db().commit()
    db().refresh(inv)
    assert inv.status == "paid" and bew.zuordnung_art == "manuell"
    assert db().query(Payment).filter(Payment.invoice_id == inv.id).one().payment_method == "bank"


def test_ignorieren_und_wieder_oeffnen():
    _import(_auszug([_zeile(7.00, "CRDT", dbtr="Unbekannt", tag="2026-11-22")]), "ign.xml")
    bew = db().query(BankBewegung).filter(BankBewegung.gegenpartei == "Unbekannt").one()
    ba.ignorieren(db(), bew, "test")
    assert bew.status == "ignoriert"
    ba.wieder_oeffnen(db(), bew)
    assert bew.status == "offen"
    db().commit()


def test_csv_import():
    inv = _rechnung(66.00, ref="000000000000000000000077770")
    csv = ("Datum;Betrag;Referenz;Auftraggeber\n"
           "23.11.2026;66.00;00 00000 00000 00000 00000 77770;Csv Zahler\n"
           "23.11.2026;12.50;Spende;Jemand\n").encode("utf-8")
    s1 = ba.csv_importieren(db(), "konto.csv", csv, "test")
    s2 = ba.csv_importieren(db(), "konto.csv", csv, "test")
    assert (s1["neu"], s1["auto"], s2["neu"], s2["doppelt"]) == (2, 1, 0, 2), (s1, s2)
    db().refresh(inv)
    assert inv.status == "paid"


def test_abruf_ohne_aktive_verbindung():
    try:
        ba.abrufen_ebics(db(), benutzer="test")
    except ba.AbgleichFehler as e:
        assert "eingerichtet" in str(e)
    else:
        raise AssertionError("Fehler erwartet")


def test_abruf_ebics_mit_attrappe():
    v = ba.verbindung_speichern(db(), {"host_id": "H", "host_url": "https://bank.example/ebics", "partner_id": "P",
                                       "user_id": "U", "bank_name": "Testbank"})
    ba.stufe_setzen(v, "aktiv")
    db().commit()
    xml = _auszug([_zeile(33.00, "CRDT", dbtr="Ebics Zahler", tag=(date.today() - timedelta(days=1)).isoformat())])
    with _Patch({"08": EbicsSidecarError("unzulässig", code="091005"), "04": [xml.encode("utf-8")]}):
        s = ba.abrufen_ebics(db(), benutzer="test")
        s2 = ba.abrufen_ebics(db(), benutzer="test")
    assert s["neu"] == 1 and s2["neu"] == 0 and any("Version 04" in h for h in s["hinweise"])
    db().refresh(v)
    assert v.letzte_version == "04" and v.letzter_abruf is not None and v.status == "aktiv"


if __name__ == "__main__":
    tests = [(n, f) for n, f in list(globals().items()) if n.startswith("test_") and callable(f)]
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

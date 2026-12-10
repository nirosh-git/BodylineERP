"""
Abo-Abgrenzung: im Voraus bezahlte Abos sind eine Schuld gegenueber dem Mitglied.

Buchungslogik (laufend, nicht erst am Jahresende):
- Abo-Rechnung (Notiz «Vertrag #<id>…»): Debitor an 2030 «Vorauszahlungen Kunden
  (Abos)» netto + 2200 MWST. Die MWST ist sofort geschuldet (vereinbartes
  Entgelt: bei Rechnungsstellung; MWSTG Art. 40) – nur der Ertrag wird verteilt.
- Ertragsaufloesung 2030 an 3400 je Vertrag und Monat, herkunft
  `abgrenzung:<vertrag>:<JJJJ-MM>`, datiert auf das Monatsende (bzw. das
  Vertragsende im letzten Monat). Betrag = kumulierter Ertrag per Monatsende −
  kumuliert per Vormonatsende. Gebucht werden abgeschlossene Monate und der
  Monat, in dem der Vertrag (vor heute) endet – der laufende Monat bleibt eine
  berechnete Ansicht («Stand per Datum»), damit nichts gebucht wird, das sich
  bis zum Monatsende noch aendert.

Kumulierter Ertrag R(t) = min(E(t), fakturiert netto bis t), nie negativ:
- Zeit-Abo: E(t) = Vertragsertrag × Leistungstage bis t / Leistungstage total,
  taggenau; Pausen (paused_from..paused_to) zaehlen nicht und verschieben den
  Ertrag. Vertragsende: Jahrestag (1.3.2026 → 1.3.2027) gilt als exklusiv
  (letzter Leistungstag 28.2.2027), sonst inklusiv.
- Vorzeitig beendet (Vertrag inaktiv, Ende vor dem planmaessigen Ende): Tagessatz
  ueber die geplante Dauer, Rest wird am Vertragsende aufgeloest. Rueckerstattung
  = Gutschrift (Rechnung mit Minusbetrag, «Vertrag #<id>») + negative Zahlung →
  2030 an Debitor/Kasse und MWST-Korrektur 2200; die Aufloesung folgt automatisch.
- Mehrfach-/Punktekarte (ContractType.is_punktekarte): E(t) = Vertragsertrag ×
  Eintritte bis t / Punkte total, Rest bei Ablauf. Eintritte = Check-ins mit
  CheckIn.contract_id = dieser Vertrag (der Kiosk speichert den Vertrag, der den
  Zutritt gewaehrt hat; alte Check-ins ordnet die Start-Migration zu). Fuer
  Check-ins ohne Vertragsbezug (contract_id NULL) im Gueltigkeitszeitraum gilt
  die alte Heuristik: ohne weiteren Vertrag des Mitglieds zaehlen sie als
  Eintritte dieser Karte; hat das Mitglied im selben Zeitraum einen weiteren
  Vertrag, sind sie nicht zuordenbar und es wird pro rata temporis aufgeloest
  (Fallback, in der Ansicht markiert) – nur dann, nicht mehr bei jeder
  Ueberlappung.
"""
from __future__ import annotations

import calendar
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.buchhaltung import Buchung
from app.services import buchhaltung as bh
from app.services.buchhaltung import dez, rappen

_VERTRAG_RE = re.compile(r"^\s*Vertrag #(\d+)\b")


def vertrag_id(notiz: Optional[str]) -> Optional[int]:
    m = _VERTRAG_RE.match(notiz or "")
    return int(m.group(1)) if m else None


def _add_months(d: date, months: int) -> date:
    m = d.month - 1 + int(months)
    y, mo = d.year + m // 12, m % 12 + 1
    return date(y, mo, min(d.day, calendar.monthrange(y, mo)[1]))


def _letzter_tag(start: date, ende: Optional[date]) -> Optional[date]:
    """Letzter Leistungstag: Jahrestag-Ende exklusiv, sonst inklusiv."""
    if ende is None:
        return None
    if ende > start and ende.day == start.day:
        return ende - timedelta(days=1)
    return ende


def monatsende(d: date) -> date:
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


class Vertrag:
    """Ertragsplan eines Vertrags."""

    def __init__(self, c, ct, rechnungen: List, netto: Dict[int, Decimal], checkins=None, ueberlappt=False):
        self.c, self.ct = c, ct
        self.id = c.id
        self.rechnungen = rechnungen
        self.netto = netto                         # invoice_id → netto auf 2030 (Gutschrift negativ)
        self.start = c.start_date
        plan = _letzter_tag(self.start, _add_months(self.start, ct.duration_months)) \
            if ct is not None and ct.duration_months else None
        ende = _letzter_tag(self.start, c.end_date) or plan
        self.ende = ende                           # letzter Leistungstag (effektiv)
        # Vorzeitige Beendigung: Tagessatz ueber die geplante Dauer, Rest am Ende
        self.vorzeitig = bool(plan and ende and ende < plan and not c.is_active)
        self.pause = (c.paused_from, c.paused_to) if c.paused_from and c.paused_to \
            and c.paused_to >= c.paused_from else None
        # Pause verlaengert die Leistung: Ertrag ruht waehrend der Pause, das
        # Aufloesungsende verschiebt sich um die Pausentage (Tagessatz bleibt).
        self.pausentage = 0
        if self.pause and ende:
            self.pausentage = max(0, (min(self.pause[1], ende) - max(self.pause[0], self.start)).days + 1)
            if self.pausentage:
                ende = ende + timedelta(days=self.pausentage)
                if self.vorzeitig:
                    plan = plan + timedelta(days=self.pausentage)
                self.ende = ende
        self.plan_ende = plan if self.vorzeitig else ende
        self.punktekarte = bool(ct is not None and ct.is_punktekarte)
        self.punkte = (int(getattr(c, 'menge', None) or 0) or int(ct.punkte_total or 0)) if self.punktekarte else 0
        self.checkins = sorted(checkins or [])
        if self.punktekarte and self.punkte > 0 and not ueberlappt:
            self.methode = "eintritte"
        elif self.punktekarte:
            self.methode = "zeit_fallback"
        else:
            self.methode = "zeit"
        self.P = sum((v for v in netto.values() if v > 0), Decimal(0))     # Vertragsertrag

    # ── Anteil und kumulierter Ertrag ──
    def _pausetage(self, bis: date) -> int:
        if not self.pause:
            return 0
        a, b = max(self.pause[0], self.start), min(self.pause[1], bis)
        return max(0, (b - a).days + 1)

    def anteil(self, t: date) -> Decimal:
        if self.ende is None or t < self.start:
            return Decimal(0)
        if t >= self.ende:
            return Decimal(1)
        if self.methode == "eintritte":
            n = sum(1 for d in self.checkins if d <= t)
            return min(Decimal(1), Decimal(n) / Decimal(self.punkte))
        total = (self.plan_ende - self.start).days + 1 - self._pausetage(self.plan_ende)
        tage = (t - self.start).days + 1 - self._pausetage(t)
        if total <= 0:
            return Decimal(1)
        return min(Decimal(1), Decimal(max(tage, 0)) / Decimal(total))

    def fakturiert(self, t: date) -> Decimal:
        return sum((self.netto[i.id] for i in self.rechnungen if i.date <= t), Decimal(0))

    def ertrag_kum(self, t: date) -> float:
        """R(t) = min(E(t), fakturiert bis t), auf den Rappen, nie negativ."""
        e = self.P * self.anteil(t)
        return rappen(max(Decimal(0), min(e, self.fakturiert(t))))

    def monate(self, heute: date) -> List[tuple]:
        """[(JJJJ-MM, buchungsdatum)] der buchbaren Monate bis heute."""
        if not self.rechnungen:
            return []
        erster = min([self.start] + [i.date for i in self.rechnungen])
        letzter = max([self.ende or self.start] + [i.date for i in self.rechnungen])
        out = []
        m = date(erster.year, erster.month, 1)
        while m <= letzter:
            me = monatsende(m)
            stichtag = me
            if self.ende and m.year == self.ende.year and m.month == self.ende.month:
                stichtag = self.ende
            if me < heute or (stichtag < heute and self.ende and stichtag == self.ende):
                out.append((f"{m:%Y-%m}", stichtag))
            m = me + timedelta(days=1)
        return out


def vertraege(db: Session, ks: dict, pflichtig, null_code: str) -> Dict[int, Vertrag]:
    """Alle Vertraege mit gestellten Abo-Rechnungen."""
    from app.models.checkin import CheckIn
    from app.models.contract import ContractType, MemberContract
    from app.models.invoice import Invoice
    je = defaultdict(list)
    for inv in db.query(Invoice).filter(Invoice.status.notin_(("draft", "cancelled"))).all():
        cid = vertrag_id(inv.notes)
        if cid:
            je[cid].append(inv)
    if not je:
        return {}
    vertr = {c.id: c for c in db.query(MemberContract).filter(MemberContract.id.in_(list(je))).all()}
    typen = {t.id: t for t in db.query(ContractType).all()}
    alle = defaultdict(list)
    for c in db.query(MemberContract).filter(MemberContract.member_id.in_({c.member_id for c in vertr.values()})):
        alle[c.member_id].append(c)
    vk = ks["konto_abo_voraus"]
    out = {}
    for cid, invs in je.items():
        c = vertr.get(cid)
        if c is None:
            continue                 # Vertrag geloescht → Rechnung bucht direkt auf Ertrag
        ct = typen.get(c.contract_type_id)
        netto = {}
        for inv in invs:
            pfl = pflichtig(inv.date) if callable(pflichtig) else pflichtig
            zs = bh.rechnung_zeilen(inv, "", pfl, vk, ks, null_code)
            netto[inv.id] = sum((dez(z["betrag"]) if z["haben"] == vk else -dez(z["betrag"])
                                 for z in zs if vk in (z["haben"], z["soll"])), Decimal(0))
        checkins, ueberlappt = [], False
        if ct is not None and ct.is_punktekarte:
            ende = _letzter_tag(c.start_date, c.end_date) or date.max
            for o in alle[c.member_id]:
                if o.id == c.id:
                    continue
                o_ende = _letzter_tag(o.start_date, o.end_date) or date.max
                if o.start_date <= ende and o_ende >= c.start_date:
                    ueberlappt = True
                    break
            # Verknuepfte Check-ins zaehlen immer; ohne Vertragsbezug (NULL) nur im
            # Gueltigkeitszeitraum und nur, wenn eindeutig (kein weiterer Vertrag).
            checkins = [r[0].date() for r in db.query(CheckIn.checkin_time)
                        .filter(CheckIn.contract_id == c.id).all()]
            von = datetime.combine(c.start_date, datetime.min.time())
            q = db.query(CheckIn.checkin_time).filter(CheckIn.member_id == c.member_id,
                                                      CheckIn.contract_id.is_(None),
                                                      CheckIn.checkin_time >= von)
            if ende != date.max:
                q = q.filter(CheckIn.checkin_time < datetime.combine(ende + timedelta(days=1),
                                                                     datetime.min.time()))
            ohne_bezug = [r[0].date() for r in q.all()]
            if ueberlappt:
                # nicht zuordenbar → Fallback nur, wenn es solche Check-ins gibt
                ueberlappt = bool(ohne_bezug)
            else:
                checkins += ohne_bezug
        out[cid] = Vertrag(c, ct, sorted(invs, key=lambda i: (i.date, i.id)), netto, checkins, ueberlappt)
    return out


def aufloesung_zeilen(v: Vertrag, heute: date, ks: dict) -> Dict[str, List[dict]]:
    """{herkunft: [zeile]} je buchbarem Monat (leere Liste = nichts aufzuloesen)."""
    out = {}
    vorher = 0.0
    name = v.c.member.display_name if getattr(v.c, "member", None) else ""
    typ = v.ct.name if v.ct is not None else "Abo"
    for monat, stichtag in v.monate(heute):
        kum = v.ertrag_kum(stichtag)
        betrag = rappen(dez(kum) - dez(vorher))
        vorher = kum
        h = f"abgrenzung:{v.id}:{monat}"
        if not betrag:
            out[h] = []
            continue
        text_ = f"Ertragsauflösung {typ} {monat} Vertrag #{v.id} {name}".strip()
        out[h] = [bh._zeile(stichtag, f"V{v.id}-{monat}", text_, ks["konto_abo_voraus"],
                            ks["konto_abo_ertrag"], betrag)]
    return out


def stand(db: Session, stichtag: date) -> dict:
    """Abo-Verbindlichkeiten per Stichtag: je Vertrag fakturiert, aufgeloest
    (exakt per Stichtag und laut Journal), offene Schuld; Abstimmung mit 2030."""
    ks = bh.kontoset(db)
    vk = ks["konto_abo_voraus"]
    vs = vertraege(db, ks, lambda d: bh.mwst_pflichtig(db, d), bh.einstellung(db, "null_satz_code"))
    inv_cid = {i.id: v.id for v in vs.values() for i in v.rechnungen}
    gebucht = defaultdict(Decimal)          # cid → Saldo 2030 laut Journal (Haben − Soll)
    uebrige = Decimal(0)
    for b in (db.query(Buchung).filter(Buchung.storniert == False, Buchung.datum <= stichtag,  # noqa: E712
                                       (Buchung.soll == vk) | (Buchung.haben == vk)).all()):
        betrag = dez(b.betrag) if b.haben == vk else -dez(b.betrag)
        cid = None
        h = b.herkunft or ""
        if h.startswith("abgrenzung:"):
            try:
                cid = int(h.split(":")[1])
            except (IndexError, ValueError):
                cid = None
        elif h.startswith("rechnung:"):
            cid = inv_cid.get(int(h.split(":")[1]))
        if cid is None:
            uebrige += betrag
        else:
            gebucht[cid] += betrag
    zeilen = []
    for v in sorted(vs.values(), key=lambda v: (v.start, v.id)):
        fakt = v.fakturiert(stichtag)
        r = dez(v.ertrag_kum(stichtag))
        offen_exakt = fakt - r
        offen_journal = gebucht.get(v.id, Decimal(0))
        if not (fakt or offen_journal or v.P):
            continue
        zeilen.append({"v": v, "member": v.c.member, "typ": v.ct, "fakturiert": float(fakt), "P": float(v.P),
                       "aufgeloest": float(r), "offen_exakt": float(offen_exakt),
                       "offen_journal": float(offen_journal), "anteil": float(v.anteil(stichtag)),
                       "eintritte": sum(1 for d in v.checkins if d <= stichtag) if v.punktekarte else None})
    saldo = dez(bh.saldo(db, vk, stichtag)) * -1           # Passivkonto: Haben − Soll
    summe_journal = sum((dez(z["offen_journal"]) for z in zeilen), Decimal(0))
    return {"stichtag": stichtag, "zeilen": zeilen, "konto": vk, "saldo_konto": float(saldo),
            "summe_journal": float(summe_journal),
            "summe_exakt": float(sum((dez(z["offen_exakt"]) for z in zeilen), Decimal(0))),
            "uebrige": float(uebrige), "differenz": float(saldo - summe_journal - uebrige)}


def signatur_teile(db: Session):
    """Fuer die Aenderungserkennung: Vertraege, Check-ins, laufender Monat."""
    from app.models.checkin import CheckIn
    from app.models.contract import MemberContract
    teile = [date.today().strftime("%Y-%m-%d")]
    try:
        teile.append(tuple(db.query(func.count(MemberContract.id), func.max(MemberContract.id),
                                    func.group_concat(MemberContract.end_date),
                                    func.group_concat(MemberContract.paused_from),
                                    func.group_concat(MemberContract.paused_to),
                                    func.sum(MemberContract.is_active)).one()))
        teile.append(tuple(db.query(func.count(CheckIn.id), func.max(CheckIn.id),
                                    func.count(CheckIn.contract_id), func.sum(CheckIn.contract_id)).one()))
    except Exception:  # noqa: BLE001
        pass
    return teile


def rueckerstattung(db: Session, vertrag_id_: int, betrag_brutto: float, zahlungsart: str, datum: date,
                    beenden: bool = True, benutzer: str = "") -> dict:
    """Vorzeitige Beendigung mit Rueckerstattung: Gutschrift (Rechnung mit
    Minusbetrag, «Vertrag #<id> - Gutschrift», Satz der Abo-Rechnungen) und
    negative Zahlung. Buchungen daraus (sync): Gutschrift 2030/2200 an Debitor,
    Rueckzahlung Debitor an Kasse/Bank → per Saldo 2030 an Geldkonto mit
    MWST-Korrektur. Optional Vertrag beenden (Ende = Datum, inaktiv)."""
    from app.models.contract import ContractType, MemberContract
    from app.models.invoice import Invoice, Payment
    c = db.get(MemberContract, vertrag_id_)
    if c is None:
        raise bh.BuchungsFehler("Vertrag nicht gefunden.")
    betrag = rappen(betrag_brutto)
    if betrag <= 0:
        raise bh.BuchungsFehler("Betrag muss grösser als 0 sein.")
    if zahlungsart not in bh.GELDKONTO_KEY:
        raise bh.BuchungsFehler("Ungültige Zahlungsart.")
    if bh.ist_gesperrt(datum, bh.sperre_bis(db)):
        raise bh.BuchungsFehler("Das Datum liegt in einer gesperrten Periode.")
    invs = [i for i in db.query(Invoice).filter(Invoice.status.notin_(("draft", "cancelled"))).all()
            if vertrag_id(i.notes) == c.id]
    if not invs:
        raise bh.BuchungsFehler("Zu diesem Vertrag gibt es keine Abo-Rechnung.")
    brutto_ges = sum((dez(i.total or 0) for i in invs), Decimal(0))
    if dez(betrag) > brutto_ges:
        raise bh.BuchungsFehler(f"Rückerstattung grösser als die Abo-Rechnungen (CHF {brutto_ges}).")
    satz = next((float(it.get("vat_rate") or 0) for i in invs for it in (i.items or [])), 0.0)
    ct = db.get(ContractType, c.contract_type_id)
    netto = rappen(dez(betrag) / (1 + dez(satz) / 100))
    n = 1
    while db.query(Invoice.id).filter(Invoice.invoice_nr == f"G-{c.id}-{n}").first():
        n += 1
    gs = Invoice(member_id=c.member_id, invoice_nr=f"G-{c.id}-{n}", date=datum, due_date=datum,
                 items=[{"description": f"Gutschrift {ct.name if ct else 'Abo'} (Rückerstattung)", "quantity": 1,
                         "unit_price": -betrag, "vat_rate": satz, "price_incl_vat": True}],
                 subtotal=-netto, vat_amount=-rappen(dez(betrag) - dez(netto)), total=-betrag,
                 paid_amount=-betrag, status="paid", notes=f"Vertrag #{c.id} - Gutschrift")
    db.add(gs)
    db.flush()
    db.add(Payment(invoice_id=gs.id, amount=-betrag, date=datum, payment_method=zahlungsart,
                   notes=f"Rückerstattung Abo (erfasst von {benutzer})"[:200]))
    if beenden:
        c.end_date = datum
        c.is_active = False
    db.commit()
    return {"gutschrift": gs.invoice_nr, "netto": netto, "mwst": rappen(dez(betrag) - dez(netto))}

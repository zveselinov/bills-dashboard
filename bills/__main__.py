"""Команди за скриптове и cron:

  python -m bills scan                        прочита новото в папката с фактурите; апът го прави и сам
  python -m bills status                      последен месец, липсващи и очаквани фактури, плащания, договори
  python -m bills import ФАЙЛ_ИЛИ_ПАПКА...    внася PDF/ZIP от друго място (оригиналите остават там)
  python -m bills export smetki.xlsx          всички данни в Excel
  python -m bills rescan                      чете наново всички PDF-и
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from . import contracts, export, gaps, ingest, insights, ledger, legacy_excel, library
from . import months as mm
from .config import COMMON, INVOICES_DIR, SEED_FILE, SERVICES
from .store import Store


def _book(store: Store) -> tuple[ledger.Ledger, list[dict]]:
    docs = store.documents()
    excel = legacy_excel.load()[0] if store.get_meta("use_excel", "1") == "1" else None
    return ledger.build(docs, store.recurring(), store.overrides(), store.taxes(), store.expenses(), excel=excel,
                        agreements=store.contracts()), docs


WORD = {ingest.NEW: "НОВА", ingest.KNOWN: "OK", ingest.DUPLICATE: "ИМА", ingest.ERROR: "ГРЕШКА"}


def _report(results: list[ingest.Result]) -> int:
    for r in results:
        about = r.message
        if r.status == ingest.NEW:
            about = f"{r.bill.provider} {r.bill.number}, {r.bill.total:.2f} {r.bill.currency}"
        print(f"{WORD[r.status]:<6} {r.filename}" + (f": {about}" if about else ""))
    return int(any(r.status == ingest.ERROR for r in results))


def _scan(store: Store) -> list[ingest.Result]:
    moved = ingest.relocate(store) if ingest.leftovers() else 0
    if moved:
        print(f"{moved} PDF-а са преместени в {INVOICES_DIR}")
    if old := ingest.outdated(store):
        ingest.read_again(store, docs=old)
    return ingest.scan(store)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m bills", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("scan")
    commands.add_parser("status")
    commands.add_parser("import").add_argument("paths", nargs="+", type=Path)
    commands.add_parser("export").add_argument("target", type=Path)
    commands.add_parser("rescan")
    args = parser.parse_args()

    store = Store()
    store.load_seed(SEED_FILE)

    if args.command in ("scan", "import", "rescan") and (reason := library.problem()):
        print(f"В {INVOICES_DIR} не може да се пише: {reason}", file=sys.stderr)
        return 1
    if args.command == "scan":
        results = _scan(store)
        code = _report([r for r in results if r.status != ingest.KNOWN])
        print(f"{INVOICES_DIR}: {len(library.pdfs())} PDF-а, {len(store.documents())} фактури в базата")
        return code
    if args.command == "import":
        files = [f for p in args.paths for f in (sorted(p.rglob("*")) if p.is_dir() else [p])]
        files = [f for f in files if f.suffix.lower() in (".pdf", ".zip")]
        return _report(ingest.ingest_many(store, [(f.name, f.read_bytes()) for f in files]))
    if args.command == "rescan":
        return _report([*ingest.read_again(store), *_scan(store)])

    book, docs = _book(store)
    names = store.properties()
    if args.command == "export":
        args.target.write_bytes(export.to_excel(book, docs, names, store))
        print(f"{args.target}: {len(export.ledger_frame(book, names))} реда, {len(docs)} фактури")
        return 0

    month = book.last_complete()
    if month:
        print(f"{mm.label(month, full=True)}: {book.total(month):.2f} €")
        for prop, name in names.items():
            if amount := book.total(month, prop):
                print(f"  {name}: {amount:.2f} €")
    for account in store.accounts():
        if account["property"] is None:
            print(f"НЕИЗБРАН АПАРТАМЕНТ: {account['provider']} {account['account']}, {account['address']}")
    today = date.today()
    absent = [g for found in gaps.find(book, docs, today).values() for g in found.values() if not g.awaited]
    for run in gaps.grouped(absent):
        known = None not in [g.amount for g in run]
        print(f"ЛИПСВА: {SERVICES[run[0].service]} {names[run[0].property]}, {mm.ranges([g.month for g in run])}"
              + (f", около {sum(g.amount for g in run):.2f} €" if known else ""))
    for e in gaps.expected(book, docs, today):
        print(f"{'ЗАКЪСНЯВА' if e.late else 'ОЧАКВА СЕ'}: {SERVICES[e.service]} {names[e.property]}, "
              f"{'след' if e.later else 'около'} {e.about:%d.%m.%Y}")
    for d in insights.upcoming(docs, today):
        print(f"{'ПРОСРОЧЕНА ОТ' if d['due_date'] < today else 'ДО'} {d['due_date']:%d.%m.%Y}: {SERVICES[d['service']]} "
              f"{names[d['property']]}, {d['to_pay_eur']:.2f} €")
    for c in contracts.ending(store.contracts(), today):
        where = "" if c["property"] == COMMON else f" {names[c['property']]}"
        print(f"ДОГОВОР: {SERVICES[c['service']]}{where}, {c['operator']}, до {c['expires']:%d.%m.%Y} "
              f"({contracts.left(c['expires'], today)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())

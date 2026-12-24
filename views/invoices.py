"""Фактури: качване, кои месеци са покрити, списък и детайли."""
import io
import threading
from datetime import date
from html import escape

import pandas as pd
import streamlit as st

from bills import export, gaps, ingest, library, panels, theme, ui, water
from bills import months as mm
from bills.config import COMMON, DOC_TYPES, INVOICES_DIR, METERED, PROVIDERS, SERVICES, TRASH
from bills.pdf import ANNUAL
from bills.ui import day, eur, num

t = theme.tokens()
store = ui.store()

# ---------- качване ----------

round_ = st.session_state.setdefault("upload_round", 0)  # нов ключ = празно поле след всяко качване
uploads = st.file_uploader(
    "Пусни тук PDF фактури или ZIP с тях. Доставчикът, апартаментът и месецът се разпознават сами.",
    type=["pdf", "zip"], accept_multiple_files=True, key=f"upload_{round_}")
if uploads:
    st.session_state["last_import"] = ui.import_with_progress(
        lambda p: ingest.ingest_many(store, [(u.name, u.getvalue()) for u in uploads], p, ui.upload_folder()), len(uploads))
    st.session_state["upload_round"] += 1
    st.rerun()
st.caption(f"Или ги копирай на сървъра в `{INVOICES_DIR}`. При отваряне апът ги прочита и ги подрежда по услуга и година.")

book, docs = ui.get_ledger(), ui.documents()
names = store.properties()
by_number = {(d["provider"], d["number"]): d for d in docs}


def months_of(d: dict) -> list[str]:
    if d["doc_type"] == ANNUAL:
        return mm.span(mm.of(d["period_start"]), mm.of(d["period_end"]))
    return list(mm.spread(d["period_start"], d["period_end"]))


def month_text(d: dict) -> str:
    ms = months_of(d)
    return mm.label(ms[0]) if len(ms) == 1 else f"{mm.label(ms[0])} – {mm.label(ms[-1])}"


if results := st.session_state.get("last_import"):
    new = [r for r in results if r.status == ingest.NEW]
    same = [r for r in results if r.status == ingest.DUPLICATE]
    bad = [r for r in results if r.status == ingest.ERROR]
    parts = [ui.count(len(new), "нова", "нови")]
    parts += [ui.count(len(same), "вече я имаше", "вече ги имаше")] if same else []
    parts += [ui.count(len(bad), "не се прочете", "не се прочетоха")] if bad else []
    with st.container(border=True):
        head = st.container(horizontal=True, vertical_alignment="center")
        head.markdown(f"**Прочетени файлове: {', '.join(parts)}**")
        if head.button("Скрий", type="tertiary"):
            del st.session_state["last_import"]
            st.rerun()
        lines = []
        for r in new:
            d = by_number.get((r.bill.provider, r.bill.number))
            if d:
                lines.append([escape(r.filename), PROVIDERS[d["provider"]][1], names.get(d["property"], "неизбран"),
                              month_text(d), eur(d["total_eur"])])
        if lines:
            shown = lines[:12]
            ui.html(ui.table(["Файл", "Доставчик", "Апартамент", "Месец", "Сума"], shown, text=True))
            if len(lines) > len(shown):
                st.caption(f"и още {len(lines) - len(shown)} в списъка по-долу")
        for r in bad[:3]:
            st.error(f"{r.filename}: {r.message}. Ако е за телефон, сумата се въвежда в „Телефон“; друга сметка се "
                     "въвежда в „Постоянни разходи“, раздел „Еднократни разходи“.", icon=":material/error:")
        if len(bad) > 3:
            st.caption(f"и още {len(bad) - 3} файла, които не са познати фактури; всички са в „Изтегляне и поддръжка“")
        if same:
            with st.expander(f"Повторени файлове: {len(same)}"):
                for r in same:
                    st.caption(f"{r.filename}: {r.message}")

# ---------- непознати адреси ----------

for account in [a for a in store.accounts() if a["property"] is None]:
    with st.container(border=True):
        st.markdown(f"**За кой апартамент е този адрес?** {PROVIDERS[account['provider']][1]}, "
                    f"партида {account['account']}: {account['address']}")
        row = st.container(horizontal=True, vertical_alignment="bottom")
        choice = row.selectbox("Апартамент", [n for k, n in names.items() if k != COMMON], index=None,
                               placeholder="Избери или напиши ново име", accept_new_options=True,
                               key=f"assign_{account['provider']}_{account['account']}", label_visibility="collapsed")
        if row.button("Запази", key=f"save_{account['provider']}_{account['account']}", type="primary", disabled=not choice):
            store.assign_account(account["provider"], account["account"], store.add_property(choice))
            st.toast(f"Запазено: фактурите от тази партида отиват в {choice}")
            st.rerun()

if not docs:
    st.info("Още няма фактури.")
    st.stop()

# ---------- покритие ----------

today = date.today()
coming = gaps.expected(book, docs, today)
awaited = {(e.property, e.service, e.month): e for e in coming}
with st.card("Кои месеци имат фактура", caption="Плътно: има фактура. Бледо: сумата е от Excel или вписана на ръка. "
             "Червена рамка: липсва. Пунктир: още се чака."):
    first = min(min(c) for c in book.covered.values() if c)
    months = mm.span(first, max([book.months[-1], *(e.month for e in coming)]))
    by_hand = {(r.property, r.service, r.month)
               for r in book.rows[book.rows["source"].isin(["excel", "manual"])].itertuples()}
    cells = "<span></span>" + "".join(
        f"<em>{m[:4] if m.endswith('-01') or i == 0 else ''}</em>" for i, m in enumerate(months))
    for prop in names:
        for service in METERED:
            covered = book.covered.get((prop, service))
            if not covered:
                continue
            cells += f"<span>{SERVICES[service]}, {names[prop]}</span>"
            for m in months:
                what = f"{SERVICES[service]}, {names[prop]}: {mm.label(m, full=True)}"
                waiting = awaited.get((prop, service, m))
                if (prop, service) in book.missing.get(m, []) or (waiting and waiting.late):
                    cells += f'<i class="gap" title="{what}, липсва"></i>'
                elif waiting:
                    cells += f'<i class="wait" title="{what}, очаква се {panels.when(waiting)}"></i>'
                elif m in covered:
                    faded = ";opacity:.4" if (prop, service, m) in by_hand else ""
                    cells += f'<i title="{what}" style="background:{theme.service_color(t, service)}{faded}"></i>'
                else:
                    cells += '<i class="no"></i>'
    ui.html(f'<div class="b-scroll b-latest"><div class="b-cover" style="grid-template-columns:max-content '
            f'repeat({len(months)},minmax(13px,1fr))">{cells}</div></div>')
    left, right = st.columns([1.25, 1], gap="medium")
    with left:
        if missing := ui.missing_invoices(book, months):
            st.markdown(f"**{ui.count(len(missing), 'фактура липсва', 'фактури липсват')}**")
            panels.missing_rows(missing, "invoices", limit=20)
        else:
            st.write("Няма липсващи фактури.")
    with right:
        panels.expected_table(coming, today)

# ---------- списък ----------

prop, months, _ = ui.filters(book)
listed = [d for d in docs if prop in (None, d["property"]) and set(months_of(d)) & set(months)]
st.caption(f"{ui.count(len(listed), 'документ', 'документа')}. Избери ред за детайли и оригиналния PDF.")
table = pd.DataFrame([{
    "Месец": month_text(d), "Услуга": SERVICES[PROVIDERS[d["provider"]][0]],
    "Апартамент": names.get(d["property"], "неизбран"),
    "Вид": DOC_TYPES[d["doc_type"]], "Номер": d["number"], "Издадена": d["issue_date"], "Срок": d["due_date"],
    "Количество": f"{num(d['consumption'], 3 if d['unit'] == 'MWh' else 2 if d['unit'] == 'm³' else 0)} {d['unit']}",
    "Сума, €": round(d["total_eur"], 2), "По фактура": "" if d["currency"] == "EUR" else f"{num(d['total'])} лв.",
    "Платена": "да" if d["paid"] else "",
} for d in listed])
picked = st.dataframe(
    table, hide_index=True, on_select="rerun", selection_mode="single-row", key="invoice_table", placeholder="",
    height=min(420, 38 + 35 * max(len(table), 1)),
    column_config={"Услуга": st.column_config.TextColumn(width=110),
                   "Издадена": st.column_config.DateColumn(format="DD.MM.YYYY"),
                   "Срок": st.column_config.DateColumn(format="DD.MM.YYYY"),
                   "Сума, €": st.column_config.NumberColumn(format="%.2f")}) if listed else None


@st.cache_resource
def pdfium_lock() -> threading.Lock:
    return threading.Lock()  # pdfium не понася едновременни извиквания


@st.cache_data(show_spinner=False, max_entries=20)
def first_page(path: str, stamp: int) -> bytes | None:
    import pypdfium2
    try:
        with pdfium_lock():
            image = pypdfium2.PdfDocument(path)[0].render(scale=1.7).to_pil()
    except Exception:  # прегледът е удобство; PDF-ът пак може да се изтегли
        return None
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, "JPEG", quality=85)
    return buffer.getvalue()


def details(d: dict) -> None:
    provider = PROVIDERS[d["provider"]][1]
    path = library.locate(d)
    left, right = st.columns([1, 1.15], gap="large")
    with left:
        st.subheader(f"{DOC_TYPES[d['doc_type']]} № {d['number']}", anchor=False)
        currency = "€" if d["currency"] == "EUR" else "лв."
        rows = [
            ["Доставчик", provider], ["Апартамент", names.get(d["property"], "неизбран")],
            ["Адрес на обекта", f'<span style="white-space:normal">{escape(d["address"])}</span>'],
            ["Партида", d["account"]], ["Отчетен период", f"{day(d['period_start'])} – {day(d['period_end'])}"],
            ["Влиза в", month_text(d)],
            ["Издадена", day(d["issue_date"])], ["Срок за плащане", day(d["due_date"]) if d["due_date"] else "няма"],
            ["Без ДДС", f"{num(d['net'])} {currency}"], ["ДДС", f"{num(d['vat'])} {currency}"],
            ["Общо", f"<b>{num(d['total'])} {currency}</b>" + (f" ({eur(d['total_eur'])})" if currency != "€" else "")],
            ["Файл", f'<span style="white-space:normal">{escape(d["stored_path"])}</span>' if path
             else "PDF-ът го няма в папката"],
        ]
        ui.html(ui.table(["", ""], rows))
        for text in d["warnings"]:
            st.warning(text, icon=":material/warning:")
        annual = next((a for a in docs if a["doc_type"] == ANNUAL
                       and any(c["number"] == d["number"] for c in a["details"]["credited"])), None)
        if annual:
            st.info(f"Прогнозна фактура, сторнирана от изравнителна № {annual['number']}. В сметката влиза реалната "
                    "сума от изравнителната плюс таксата за дялово разпределение.", icon=":material/sync_alt:")
        same = [x for x in docs if (x["provider"], x["property"]) == (d["provider"], d["property"])]
        if d["provider"] == "sofiyska_voda" and (fair := water.settled(same).get(d["id"])):
            what = ("Реален отчет, който изравнява прогнозните фактури преди него." if fair.closing["id"] == d["id"]
                    else f"Прогнозна фактура, изравнена по реалния отчет в № {fair.closing['number']}.")
            st.info(f"{what} В сметката за {month_text(d)} влизат {eur(fair.amount)} за {num(fair.m3, 1)} m³.",
                    icon=":material/sync_alt:")
        actions = st.container(horizontal=True)
        if path:
            actions.download_button("Изтегли PDF", path.read_bytes(), file_name=f"{provider} {d['number']}.pdf",
                                    mime="application/pdf", icon=":material/download:", on_click="ignore")
        if actions.button("Не е платена" if d["paid"] else "Отбележи като платена", icon=":material/check:"):
            store.set_paid(d["id"], not d["paid"])
            st.rerun()
        with actions.popover("Изтрий", icon=":material/delete:"):
            st.write(f"Фактурата излиза от сметката. PDF-ът отива в `{INVOICES_DIR / TRASH}`.")
            if st.button("Изтрий фактурата", type="primary"):
                try:
                    ingest.remove(store, d)
                except OSError as exc:
                    st.error(f"Не е изтрита. Папката с фактурите: {exc.strerror or exc}")
                else:
                    st.toast(f"Изтрита: № {d['number']}")
                    st.rerun()
    with right:
        if path and (image := first_page(str(path), path.stat().st_mtime_ns)):
            st.image(image, caption="Първа страница")


if picked and picked.selection.rows:
    with st.container(border=True):
        details(listed[picked.selection.rows[0]])

# ---------- поддръжка ----------

with st.expander("Изтегляне и поддръжка", icon=":material/build:"):
    row = st.container(horizontal=True)
    row.download_button("Всички данни (Excel)", lambda: export.to_excel(book, docs, names, store), file_name="smetki.xlsx",
                        icon=":material/table_view:", on_click="ignore")
    row.download_button("Всички PDF-и (ZIP)", lambda: export.archive_zip(docs), file_name="fakturi.zip",
                        icon=":material/folder_zip:", on_click="ignore")
    if row.button("Прочети наново всички PDF-и", icon=":material/refresh:",
                  help="След нова версия на апа, ако разчитането е подобрено"):
        results = ui.import_with_progress(lambda p: ingest.read_again(store, p), len(docs), "Прочитам наново")
        failed = [r for r in results if r.status == ingest.ERROR]
        st.toast(f"Прочетени {len(results) - len(failed)} фактури" + (f", {len(failed)} с грешка" if failed else ""))
    if lost := st.session_state.get("lost_pdfs"):
        st.warning(f"{ui.count(len(lost), 'фактура е', 'фактури са')} без PDF: № {', '.join(lost[:10])}"
                   + (f" и още {len(lost) - 10}" if len(lost) > 10 else "")
                   + ". Сумите са в сметката. Качи ли се файлът пак, мястото му се попълва.", icon=":material/draft:")
    others = [(rel, row["message"]) for rel, row in store.files().items() if row["status"] != ingest.KNOWN]
    if others:
        what = ui.count(len(others), "файл, който не влиза", "файла, които не влизат")
        st.markdown(f"**В папката има и {what} в сметката**")
        ui.html(ui.table(["Файл", "Защо"], [[escape(rel), escape(why)] for rel, why in others], text=True))

    old, problems = ui.excel()
    if len(old) or problems:
        on = st.toggle("Ползвай старите Excel файлове за месеците без фактура", value=ui.excel_enabled())
        if on != ui.excel_enabled():
            store.set_meta("use_excel", "1" if on else "0")
            st.rerun()
        used = int((book.rows["source"] == "excel").sum())
        st.caption(f"{old['file'].nunique()} файла, {len(old)} реда; в сметката влизат {used}, за останалите има фактура "
                   "или въведена сума.")
        for problem in problems:
            st.warning(problem)

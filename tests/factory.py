"""Измислени фактури във формата, в който pdfplumber вади текста от истинските.

Repo-то е публично: тук няма реални имена, адреси, партиди и суми.
"""
from datetime import date

LYULIN = "СОФИЯ, ж.к. ЛЮЛИН 1, бл. 1, вх. А, ап. 1"
NAMELESS = "СОФИЯ, ул. ПРИМЕРНА ГОРСКА 1, ет. 0, ап. 5"  # на тока не пише кварталът
OVCHA = "1000,ОВЧА КУПЕЛ,СОФИЯ,кв. Овча купел Ул.Примерна Горска 1 Ет:1 Ап:5"


def bg(value: float, digits: int = 2) -> str:
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def dots(d: date) -> str:
    return f"{d:%d.%m.%Y}"


def grouped(value: int) -> str:
    """12345 -> '12 345', както са показанията на електромера"""
    return f"{value:,}".replace(",", " ")


def slashes(d: date) -> str:
    return f"{d:%d/%m/%Y}"


def electrohold(number: str, start: date, end: date, *, issued: date, due: date, client="300000000001", address=LYULIN,
                day=((100, 0.1),), night=((50, 0.05),), currency="евро", meter=(1000, 500)) -> str:
    kwh = sum(k for k, _ in (*day, *night))
    by_day, by_night = sum(k for k, _ in day), sum(k for k, _ in night)
    energy = [("Дневна", k, r, round(k * r, 2)) for k, r in day] + [("Нощна", k, r, round(k * r, 2)) for k, r in night]
    supply, network = round(sum(e[3] for e in energy), 2), round(kwh * 0.03, 2)
    net = round(supply + network, 2)
    vat = round(net * 0.2, 2)
    lines = "\n".join(f"Активна енергия {n} {k} {bg(r, 5)} {bg(a)}" for n, k, r, a in energy)
    return f"""ФАКТУРА
№ {number} / {dots(issued)}
ОРИГИНАЛ
Доставчик Електрохолд Продажби ЕАД Име ИВАН ИВАНОВ
Адрес бул. Цариградско шосе 28 Адрес ж.к. ЛЮЛИН 1, бл. 1, ап. 1
КЛИЕНТСКИ НОМЕР {client}
Получател ИВАН ИВАНОВ
Адрес ж.к. ЛЮЛИН 1, бл. 1, ап. 1, 1000 СОФИЯ
За обект {address}
Консумирана електрическа енергия от {dots(start)} до {dots(end)} г.
Дневна {grouped(meter[0])} {grouped(meter[0] + by_day)} {by_day} 0 {by_day}
Нощна {grouped(meter[1])} {grouped(meter[1] + by_night)} {by_night} 0 {by_night}
Общо {kwh}
Снабдяване/Разпределение с електрическа енергия от {dots(start)} до {dots(end)} г.
Колич. Ед. цена
Наименование Сума ({currency})
{lines}
Акциз (0,00 {currency}/МВтч) за акцизен период {end:%m.%Y} {kwh} 0,00000 0,00
Обща стойност за снабдяване {bg(supply)}
Пренос през разпределителната мрежа НН {kwh} 0,03000 {bg(network)}
Обща стойност за разпределение {bg(network)}
Данъчна основа {bg(net)}
ДДС 20% {bg(vat)}
Обща стойност на сделката {bg(net + vat)}
Възстановена сума от предходен период (-) 0,00
СУМА ЗА ПЛАЩАНЕ: словом {bg(net + vat)} {'€' if currency == 'евро' else 'лв.'}
Точка на измерване 32Z000000000000X Срок за плащане на фактурата от {dots(issued)} до {dots(due)}
"""


def voda(number: str, start: date, end: date, m3: float, *, issued: date, due: date, account="2000000001",
         address="1000,ЛЮЛИН,СОФИЯ,ж.к. Люлин 1 Бл:1 Ет:1 Ап:1", kind="ФАКТУРА", currency="евро", old_balance=0.0,
         meters=()) -> str:
    prices = (("Доставяне на питейна вода", 1.0), ("Отвеждане на отпадъчни води", 0.4),
              ("Пречистване на отпадъчни води", 0.35))
    amounts = [(n, p, round(p * m3, 2)) for n, p in prices]
    net = round(sum(a for *_, a in amounts), 2)
    vat = round(net * 0.2, 2)
    total = round(net + vat, 2)
    lines = "\n".join(f"{n} {p:.3f} {m3:.2f} {a:.2f} {currency}" for n, p, a in amounts)
    readings = "\n".join(
        f"{no} {v1:.2f} {slashes(d1)} {k1} отчет {v2:.2f} {slashes(d2)} {k2} отчет {v2 - v1:.2f} m3"
        for no, d1, v1, k1, d2, v2, k2 in meters)
    return f"""1/2
ИВАН ИВАНОВ
ж.к. Люлин 1
КЛИЕНТСКИ НОМЕР:1000000001
1000 , ЛЮЛИН, гр.СОФИЯ
{kind} ОРИГИНАЛ № {number}
Дата на издаване {slashes(issued)}
Краен срок за плащане {slashes(due)}
Дата данъчно събитие {slashes(issued)}
Период на фактуриране от {slashes(start)} до {slashes(end)}
Услуга Цена Количество (m3) Сума нето
{lines}
Данъчна основа: {net:.2f} {currency}
ДДС 20% от {net:.2f} {currency}: {vat:.2f} {currency}
Сума по фактура: {total:.2f} {currency}
Старо салдо {old_balance:.2f} {currency}
Лихва за периода 0.00 {currency}
ОБЩА ДЪЛЖИМА СУМА {total + old_balance:.2f} {currency}
“Софийска вода“ АД
АДРЕС НА КОНСУМАЦИЯ: {address}
договорна сметка: {account}
{readings}
ОБЩО ЗА АДРЕС НА КОНСУМАЦИЯ {m3:.2f} m3
"""


TOPLO_HEAD = """ПОЛУЧАТЕЛ:
ИВАН ИВАНОВ
ГР. София 1000
ЛЮЛИН
ДОСТАВЧИК: БЛ 1 ВХ. 1 Апартамент 1
„ТОПЛОФИКАЦИЯ СОФИЯ" ЕАД БИЗНЕС ПАРТНЬОР № 1000000000
ГР. СОФИЯ ДОГОВОРНА СМЕТКА № 002000000009
"""


def toplo(number: str, start: date, end: date, *, hot=0.1, heating=0.0, building=None, price=100.0, fee=3.0, due: date,
          real=True, temp=5.0, degree_days=300.0, currency="Евро") -> str:
    parts = [("Топлинна енергия за подгряване на вода", hot)]
    if building is not None:
        parts.append(("Топлинна енергия за отопление от сградна инсталация", building))
    parts.append(("Топлинна енергия за отопление на имот", heating))
    lines = "\n".join(f"{n} МВтч {bg(q, 6)} {bg(price)} {bg(q * price)}" for n, q in parts)
    net = round(sum(round(q * price, 2) for _, q in parts) + fee, 2)
    vat = round(net * 0.2, 2)
    unit = "Евро/МВтч Евро" if currency == "Евро" else "лв./МВтч"
    return f"""{TOPLO_HEAD}ФАКТУРА № {number} - ОРИГИНАЛ
Дата на издаване/Дата на данъчно събитие - {dots(end)} г.
Отчетен период: {dots(start)} – {dots(end)} г.
{'Реален' if real else 'Прогнозен'} отчет
Наименование на стока/услуга Мярка Количество Ед.цена, Сума,
{unit}
{lines}
Дялово разпределение на топлинна енергия {'(дистанционен' if real else '(1/12 част)'} бр 1 {bg(fee)} {bg(fee)}
Авансово платени суми {currency} 0,00
Дан. основа ДДС Сума ДДС
{bg(net)} 20% {bg(vat)}
Словом: словом ВСИЧКО по фактура: {bg(net + vat)}
* При липса на задължения за предходни периоди за всички Ваши имоти към {dots(end)} г. получавате 3% отстъпка от месечната Ви
сметка за топлинна енергия, в случай, че заплатите до 30 дни от датата на издаване на фактурата.
Срок за плащане на фактура № {number} - {dots(due)} г.
7. денградуси, за дните с температура по-ниска или равна на 12°С * {bg(degree_days)}
8. средна външна температура за дните с по-ниска или равна на 12°С (Т ср.) - по данни от НИМХ {bg(temp)} °С
"""


def toplo_note(number: str, ref: str, ref_date: date, period: str, *, hot=0.0, heating=0.0, price=100.0, issued: date,
               kind="ДЕБИТНО", currency="Евро") -> str:
    net = round(round(hot * price, 2) + round(heating * price, 2), 2)
    vat = round(net * 0.2, 2)
    wrapped = period.replace(" - ", " -\nАпартамент 1, 4000000000 ")  # в истинските известия редът се чупи тук
    return f"""{TOPLO_HEAD}{kind} ИЗВЕСТИЕ
№ {number} - ОРИГИНАЛ
от дата – {dots(issued)} г.
към фактура № {ref}/{dots(ref_date)} г.
Дата на издаване {dots(issued)} г./Дата на данъчно събитие {dots(issued)} г.
КОД Име, Адрес, Наименование на стоката Мярка Количество Ед.цена {currency} Сума {currency}
1 ИВАН ИВАНОВ, ГР. Корекция – топлинна енергия за МВтч {bg(heating, 6)} {bg(price)} {bg(heating * price)}
София 1000 ЛЮЛИН БЛ. 1 ВХ. 1 отопление за период {period}
2 ИВАН ИВАНОВ, ГР. Корекция – топлинна енергия за МВтч {bg(hot, 6)} {bg(price)} {bg(hot * price)}
София 1000 ЛЮЛИН БЛ. 1 ВХ. 1 подгряване на вода за период {wrapped}
Дан. основа ДДС Сума ДДС
{bg(net)} 20% {bg(vat)}
ДЪЛЖИМА СУМА : {bg(net + vat)}
СРОК ЗА ПЛАЩАНЕ – {dots(issued)} г.
"""


def toplo_annual(number: str, start: date, end: date, lines, credited, *, issued: date) -> str:
    """lines: (от, до, отопление MWh, топла вода MWh, цена, ставка ДДС); credited: (ММ.ГГГГ, номер, сума)"""
    nets = [round((h + w) * p, 2) for _, _, h, w, p, _ in lines]
    vats = [round(n * line[5] / 100, 2) for n, line in zip(nets, lines)]
    rows = "\n".join(
        f"Топлинна енергия за период: {dots(a)}г. - {dots(b)}г. MВтч {bg(h + w, 6)} {bg(p)} {bg((h + w) * p)}\n"
        f"- за отопление MВтч {bg(h, 6)} {bg(p)} {bg(h * p)}\n"
        f"- за подгряване на вода MВтч {bg(w, 6)} {bg(p)} {bg(w * p)}" for a, b, h, w, p, _ in lines)
    if len({line[5] for line in lines}) > 1:
        def columns(xs):
            return " ".join(bg(x) for x in (*xs, sum(xs)))

        sums = (f"9% 20% Общо\nДанъчна основа {columns(nets)}\nСтойност ДДС {columns(vats)}\n"
                f"СЛОВОМ: словом Обща стойност {columns([n + v for n, v in zip(nets, vats)])}")
        title = "ОБЩО ПОТРЕБЛЕНИЕ (ФАКТУРА)"
    else:
        sums = (f"Данъчна основа: {bg(sum(nets))}\nДДС ({lines[0][5]}%): {bg(sum(vats))}\n"
                f"Всичко по фактура: {bg(sum(nets) + sum(vats))}")
        title = "ОБЩА ФАКТУРА"
    table = "\n".join(f"{m} {no} {bg(a)} 1{no[1:]} -{bg(a)}" for m, no, a in credited)
    total = bg(sum(a for *_, a in credited))
    return f"""ПОЛУЧАТЕЛ:
ИВАН ИВАНОВ
гр. София, кв. ЛЮЛИН, бл. 1, вх. 1
ДОСТАВЧИК:
„ТОПЛОФИКАЦИЯ СОФИЯ" ЕАД ДОГОВОРНА СМЕТКА: 2000000009
{title} № {number} – Оригинал
Дата на издаване/Дата на данъчно събитие - {dots(issued)}г.
Отчетен период: {dots(start)}г. - {dots(end)}г.
Наименование на стока/услуга Мярка Количество Ед.цена Сума,
лв./МВтч лв.
{rows}
{sums}
Период Фактура № Стойност, лв. Кр.известие № Стойност, лв.
{table}
Обща сума {total} -{total}
"""

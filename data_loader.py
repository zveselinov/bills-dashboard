import os
import re
import numpy as np
import pandas as pd
from openpyxl import load_workbook

DATA_DIR = "data"
BGN_TO_EUR = 1.95583
VALID_YEARS = {2023, 2024, 2025, 2026}
BG_MONTHS = ["Яну", "Фев", "Мар", "Апр", "Май", "Юни", "Юли", "Авг", "Сеп", "Окт", "Ноем", "Дек"]


def get_excel_files():
    if not os.path.exists(DATA_DIR):
        return []
    return sorted(
        f for f in os.listdir(DATA_DIR)
        if f.lower().endswith((".xlsx", ".xlsm")) and not f.startswith("~$")
    )


def get_sheet_names(filepath):
    wb = load_workbook(filepath, read_only=True, data_only=True)
    names = wb.sheetnames
    wb.close()
    return names


def extract_year(text):
    m = re.search(r"(20\d{2})", str(text))
    return int(m.group(1)) if m else None


def read_sheet_raw(filepath, sheet_name):
    wb = load_workbook(filepath, data_only=True)
    ws = wb[sheet_name]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return pd.DataFrame()

    s_low = sheet_name.lower()
    no_header = any(k in s_low for k in ["данъци", "входна", "total"])

    if no_header:
        max_len = max(len(r) for r in rows)
        cols = [f"col_{i}" for i in range(max_len)]
        df = pd.DataFrame(rows, columns=cols)
    else:
        header = [str(h).strip() if h is not None else f"col_{i}" for i, h in enumerate(rows[0])]
        df = pd.DataFrame(rows[1:], columns=header)

    df = df.dropna(how="all").dropna(axis=1, how="all")
    return df


def safe_eval(expr, row=None):
    e = str(expr).lstrip("=").strip().replace(",", ".")
    if not e:
        return None
    if row is not None and re.search(r"[A-Za-z]\d+", e):
        def repl(m):
            col_letter = m.group(0)[0].upper()
            col_idx = ord(col_letter) - ord("A")
            vals = list(row.values)
            if col_idx < len(vals) and vals[col_idx] is not None:
                try:
                    return str(float(str(vals[col_idx]).replace(",", ".")))
                except Exception:
                    return "0"
            return "0"
        e = re.sub(r"[A-Za-z]\d+", repl, e)
    if re.fullmatch(r"[0-9+\-*/().\s]+", e):
        try:
            return float(eval(e, {"__builtins__": None}, {}))
        except Exception:
            return None
    return None


def parse_float(val, row=None):
    if val is None or pd.isna(val):
        return None
    if isinstance(val, (int, float, np.number)):
        f = float(val)
        return None if np.isnan(f) else f
    s = str(val).replace(",", ".").strip()
    if s.lower() in ("", "none", "nan", "евро", "лева", "€", "лв"):
        return None
    if s.startswith("="):
        res = safe_eval(s, row=row)
        if res is not None:
            return res
    nums = re.findall(r"-?\d+(?:\.\d+)?", s)
    return float(nums[0]) if nums else None


def parse_date_smart(val, file_year=None):
    if val is None or pd.isna(val):
        return pd.NaT
    if isinstance(val, pd.Timestamp):
        return val
    if hasattr(val, "year") and hasattr(val, "month") and hasattr(val, "day"):
        try:
            ts = pd.Timestamp(val)
            return ts if ts.year in VALID_YEARS else pd.NaT
        except Exception:
            pass

    s = str(val).strip()
    if not s or s.lower() == "none":
        return pd.NaT

    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y in VALID_YEARS:
            return pd.to_datetime(f"{y}-{mo:02d}-{d:02d}", errors="coerce")

    m = re.search(r"(\d{1,2})[./-](\d{1,2})[./-](\d{2,4}|\d{1})\b", s)
    if m:
        d_s, mo_s, y_s = m.groups()
        d, mo = int(d_s), int(mo_s)
        if len(y_s) == 2:
            y = 2000 + int(y_s)
        elif len(y_s) in (1, 3):
            y = file_year if file_year in VALID_YEARS else 2023
        else:
            y = int(y_s)
            if y not in VALID_YEARS:
                y = file_year if file_year in VALID_YEARS else 2023
        if y in VALID_YEARS:
            try:
                return pd.Timestamp(year=y, month=mo, day=d)
            except Exception:
                return pd.NaT
    return pd.NaT


def parse_period_start(val, file_year=None):
    if val is None or pd.isna(val):
        return pd.NaT
    if hasattr(val, "year") and hasattr(val, "month"):
        try:
            ts = pd.Timestamp(val)
            return ts if ts.year in VALID_YEARS else pd.NaT
        except Exception:
            pass
    s = str(val).strip()
    m = re.search(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y in VALID_YEARS:
            try:
                return pd.Timestamp(year=y, month=mo, day=d)
            except Exception:
                return pd.NaT
    return parse_date_smart(s, file_year)


def is_summary_row(row):
    text = " ".join(str(v).lower() for v in row.values if v is not None)
    bad = ["тотал", "total", "месечна база", "разделен", "1/2", "общо за", "злати тотал", "средна цена", "едномесечно"]
    return any(k in text for k in bad)


def find_col(df, keywords, exclude=None):
    cols = list(df.columns)
    for kw in keywords:
        kw_low = kw.lower()
        for col in cols:
            c_low = str(col).lower()
            if exclude and any(ex.lower() in c_low for ex in exclude):
                continue
            if kw_low in c_low:
                return col
    return None


def classify_sheet(sheet_name, file_year):
    s = sheet_name.lower()
    if "total" in s:
        return None, None, None, None

    if "електро" in s or "electro" in s:
        if "овча купел" in s:
            return "Електричество", "Електрохолд (Овча Купел)", "Овча Купел", "Електрохолд"
        # Всички стари Електрохолд листове (2023–2025) + 2026-Люлин са към Люлин
        return "Електричество", "Електрохолд (Люлин)", "Люлин", "Електрохолд"
    if "вода" in s:
        return "Вода", "Софийска вода (Люлин)", "Люлин", "Вода"
    if "топло" in s:
        return "Топлофикация", "Топлофикация (Люлин)", "Люлин", "Топлофикация"
    if "vivacom" in s:
        return "Телеком", "Vivacom", "Люлин", "Vivacom"
    if "bulsatcom" in s or "bulstatcom" in s:
        return "Телеком", "Bulsatcom", "Люлин", "Bulsatcom"
    if ("a1" in s or "а1" in s) and "данъц" not in s:
        return "Телеком", "A1", "Люлин", "A1"
    if "yettel" in s:
        return "Телеком", "Yettel", "Люлин", "Yettel"
    if "входна" in s:
        return "Данъци и такси", "Входна такса", "Общи", "Входна такса"
    if "данъц" in s:
        return "Данъци и такси", "Данъци и такси", "Общи", "Данъци"
    return "Други", sheet_name, "Общи", "Други"


def currency_for_sheet(sheet_name, file_year):
    if file_year and file_year <= 2025:
        return "BGN"
    if "yettel" in sheet_name.lower():
        return "BGN"
    return "EUR"


def make_monthly_spread(year, category, service, location, service_type, total_amount, currency, invoice_label):
    recs = []
    if not year or not total_amount:
        return recs
    monthly = total_amount / 12.0
    for m in range(1, 13):
        dt = pd.Timestamp(year=year, month=m, day=1)
        recs.append({
            "date": dt,
            "period_key": f"{year}-{m:02d}",
            "year": year,
            "month": m,
            "category": category,
            "service": service,
            "service_type": service_type,
            "location": location,
            "invoice": f"{invoice_label} (1/12)",
            "consumption": None,
            "amount_orig": float(monthly),
            "currency": currency,
            "unit": None,
        })
    return recs


def extract_sheet_records(sheet_name, df, file_year):
    if df is None or df.empty:
        return []

    category, service, location, svc_type = classify_sheet(sheet_name, file_year)
    if not category:
        return []

    curr = currency_for_sheet(sheet_name, file_year)
    s_low = sheet_name.lower()

    if "входна" in s_low:
        monthly = None
        for _, row in df.iterrows():
            for v in row.values:
                fv = parse_float(v, row=row)
                if fv is not None and 0.5 < fv < 100:
                    monthly = fv
                    break
            if monthly:
                break
        if not monthly:
            return []
        return make_monthly_spread(file_year, category, service, location, svc_type, monthly * 12.0, curr, "Входна такса")

    if "данъц" in s_low:
        total_tax = 0.0
        skip_tax = ["тотал", "total", "месечна база", "приходи", "ваучери", "злати", "разделен"]
        for _, row in df.iterrows():
            if is_summary_row(row):
                continue
            vals = list(row.values)
            desc = str(vals[0]).lower() if len(vals) > 0 and vals[0] is not None else ""
            if any(w in desc for w in skip_tax):
                continue
            amt = parse_float(vals[1], row=row) if len(vals) > 1 else None
            if amt is not None and amt > 0:
                total_tax += amt
        if total_tax <= 0:
            return []
        return make_monthly_spread(file_year, category, service, location, svc_type, total_tax, curr, "Данъци (1/12 год.)")

    if svc_type in ("Vivacom", "Bulsatcom"):
        total = 0.0
        amt_col = find_col(df, ["сума фактура", "сума"])
        for _, row in df.iterrows():
            if is_summary_row(row):
                continue
            amt = parse_float(row.get(amt_col), row=row) if amt_col else None
            if amt is not None and amt > 0:
                total += amt
        if total <= 0:
            return []
        return make_monthly_spread(file_year, category, service, location, svc_type, total, curr, f"{svc_type} (год.)")

    date_col = find_col(df, ["отчетен период", "номер/дата", "дата фактура", "дата", "период"])
    amount_col = find_col(
        df,
        ["сума фактура", "сума fibank", "сума", "стойност"],
        exclude=["средна", "цена", "консумация", "квтч", "kwh", "м3", "м³", "дата", "номер"],
    )
    alt_amount_col = find_col(df, ["сума toplo"], exclude=["fibank"])
    cons_col = find_col(df, ["консумация", "квтч", "kwh", "м3", "м³"])
    heat_water_col = find_col(df, ["подгряване на вода"])
    heat_room_col = find_col(df, ["отопление на имот"])
    invoice_col = find_col(df, ["фактура", "номер"])

    records = []
    for idx, row in df.iterrows():
        if is_summary_row(row):
            continue

        amount = parse_float(row.get(amount_col), row=row) if amount_col else None
        if (amount is None or amount <= 0) and alt_amount_col and svc_type == "Топлофикация":
            alt_val = parse_float(row.get(alt_amount_col), row=row)
            if alt_val is not None and 0 < alt_val < 500:
                amount = alt_val
        if amount is None or amount <= 0:
            continue

        raw_date = row.get(date_col) if date_col else None
        if date_col and "период" in str(date_col).lower():
            dt = parse_period_start(raw_date, file_year)
        elif raw_date is not None:
            dt = parse_date_smart(raw_date, file_year)
        else:
            dt = pd.NaT

        raw_txt = str(raw_date) if raw_date is not None else ""
        if "а1" in raw_txt.lower() and "последна" in raw_txt.lower():
            dt = pd.Timestamp(year=2025, month=2, day=1)
        elif "7377974756" in raw_txt:
            amount = 0

        if amount <= 0:
            continue

        if svc_type == "Вода" and file_year and not pd.isna(dt):
            if dt.year != file_year and abs(dt.year - file_year) == 1 and dt.month == 1:
                dt = pd.Timestamp(year=file_year, month=1, day=dt.day)

        if svc_type == "Vivacom" and file_year == 2025 and not pd.isna(dt) and dt.year == 2024:
            dt = pd.Timestamp(year=2025, month=dt.month, day=dt.day)

        if pd.isna(dt) or dt.year not in VALID_YEARS:
            year_val = file_year if file_year in VALID_YEARS else 2023
            month_val = 0
            period_key = f"{year_val}-00"
        else:
            year_val = dt.year
            month_val = dt.month
            period_key = f"{year_val}-{month_val:02d}"

        cons = None
        unit = None
        if svc_type == "Топлофикация":
            w_val = parse_float(row.get(heat_water_col), row=row) if heat_water_col else None
            r_val = parse_float(row.get(heat_room_col), row=row) if heat_room_col else None
            if w_val is not None or r_val is not None:
                cons = (w_val or 0.0) + (r_val or 0.0)
                unit = "МВтч"
        else:
            cons = parse_float(row.get(cons_col), row=row) if cons_col else None
            unit = "кВтч" if svc_type == "Електрохолд" else ("м³" if svc_type == "Вода" else None)

        if cons is not None and cons <= 0:
            cons = None

        inv_val = f"Ред {idx + 2}"
        if invoice_col and row.get(invoice_col) is not None:
            inv_val = str(row.get(invoice_col)).strip()
        elif raw_date is not None:
            inv_val = str(raw_date).strip()

        records.append({
            "date": dt,
            "period_key": period_key,
            "year": year_val,
            "month": month_val,
            "category": category,
            "service": service,
            "service_type": svc_type,
            "location": location,
            "invoice": inv_val,
            "consumption": cons,
            "amount_orig": float(amount),
            "currency": curr,
            "unit": unit,
        })

    if svc_type == "Топлофикация" and records:
        dated = [r for r in records if r["month"] > 0]
        undated = [r for r in records if r["month"] == 0]
        if undated:
            used = {r["month"] for r in dated if r["year"] == file_year}
            if not dated:
                for i, r in enumerate(undated, start=1):
                    if i <= 12:
                        r["year"] = file_year
                        r["month"] = i
                        r["period_key"] = f"{file_year}-{i:02d}"
                        r["date"] = pd.Timestamp(year=file_year, month=i, day=1)
            else:
                for r in undated:
                    free = [m for m in range(1, 13) if m not in used]
                    if free:
                        m = free[0]
                        for cand in [8, 9, 6, 7, 10, 5, 4, 3, 2, 1, 11, 12]:
                            if cand not in used:
                                m = cand
                                break
                        used.add(m)
                        r["year"] = file_year
                        r["month"] = m
                        r["period_key"] = f"{file_year}-{m:02d}"
                        r["date"] = pd.Timestamp(year=file_year, month=m, day=1)

    return records


def load_all_files():
    files = get_excel_files()
    all_recs = []
    for fname in files:
        fpath = os.path.join(DATA_DIR, fname)
        file_year = extract_year(fname)
        for sheet in get_sheet_names(fpath):
            df = read_sheet_raw(fpath, sheet)
            recs = extract_sheet_records(sheet, df, file_year)
            for r in recs:
                r["file"] = fname
                r["sheet"] = sheet
                r["file_year"] = file_year
                all_recs.append(r)

    if not all_recs:
        return pd.DataFrame()

    out = pd.DataFrame(all_recs)

    out["dedup_key"] = (
        out["service_type"].astype(str) + "|" +
        out["location"].astype(str) + "|" +
        out["period_key"].astype(str) + "|" +
        out["amount_orig"].round(2).astype(str) + "|" +
        out["invoice"].astype(str).str[:18]
    )
    out = out.drop_duplicates(subset=["dedup_key"]).drop(columns=["dedup_key"])
    out = out[out["year"].isin(VALID_YEARS)].copy()

    out["amount_eur"] = np.where(
        out["currency"] == "BGN",
        out["amount_orig"] / BGN_TO_EUR,
        out["amount_orig"],
    )
    out = out.sort_values(["year", "month", "category", "service"]).reset_index(drop=True)
    return out

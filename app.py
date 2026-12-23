import pandas as pd
import numpy as np
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from data_loader import get_excel_files, load_all_files, BG_MONTHS

st.set_page_config(page_title="Домашни сметки", layout="wide", initial_sidebar_state="expanded")

st.markdown("""
<style>
    html, body, [class*="css"] { font-family: 'Inter', sans-serif; }
    .stApp { background: linear-gradient(160deg, #0b0f14 0%, #111827 100%); }
    section[data-testid="stSidebar"] { background-color: #0d121a; border-right: 1px solid #1f2937; }
    .kpi-card {
        background: #111827; border: 1px solid #1f2937; border-radius: 14px;
        padding: 16px 20px; box-shadow: 0 4px 18px rgba(0,0,0,0.25);
    }
    .kpi-label { color: #9ca3af; font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.05em; }
    .kpi-value { color: #f9fafb; font-size: 25px; font-weight: 700; margin-top: 4px; }
    .kpi-sub { color: #34d399; font-size: 12px; margin-top: 2px; }
    .section-title { font-size: 16px; font-weight: 600; color: #e5e7eb; margin: 18px 0 6px 0; }
</style>
""", unsafe_allow_html=True)

files = get_excel_files()
if not files:
    st.error("Няма .xlsx файлове в `/app/data`.")
    st.stop()

all_df = load_all_files()
if all_df.empty:
    st.warning("Няма разпознати фактури.")
    st.stop()

CAT_COLORS = {
    "Електричество": "#38bdf8",
    "Вода": "#34d399",
    "Топлофикация": "#fb923c",
    "Телеком": "#a78bfa",
    "Данъци и такси": "#facc15",
    "Други": "#94a3b8",
}

with st.sidebar:
    st.markdown("### ⚙️ Настройки")
    normalize_eur = st.checkbox("Преизчисли всичко в € (BGN ÷ 1.95583)", value=True)

    st.markdown("---")
    st.markdown("**Локация**")
    loc_choice = st.radio(
        "Локация",
        ["Всички", "Люлин", "Овча Купел", "Общи"],
        index=0,
        label_visibility="collapsed",
        key="loc_radio",
    )

    st.markdown("---")
    st.markdown("**Категории**")
    cats = ["Електричество", "Вода", "Топлофикация", "Телеком", "Данъци и такси"]
    defaults = {"Електричество": True, "Вода": True, "Топлофикация": True, "Телеком": True, "Данъци и такси": True}
    selected_cats = [c for c in cats if st.checkbox(c, value=defaults[c], key=f"c_{c}")]

    st.markdown("---")
    years_avail = sorted(all_df["year"].dropna().astype(int).unique().tolist())
    selected_years = st.multiselect("Години", years_avail, default=years_avail)
    st.caption(f"Файлове: {len(files)} | {min(years_avail)}–{max(years_avail)}")

if not selected_cats:
    st.warning("Избери поне една категория.")
    st.stop()

df = all_df[all_df["category"].isin(selected_cats) & all_df["year"].isin(selected_years)].copy()
if loc_choice != "Всички":
    df = df[df["location"] == loc_choice].copy()

if df.empty:
    st.info("Няма данни за избраните филтри.")
    st.stop()

df["amount"] = df["amount_eur"] if normalize_eur else df["amount_orig"]
cur_sym = "€" if normalize_eur else "ориг."

st.markdown("## 🏠 Домашни сметки — Табло за разходи")
total_sum = df["amount"].sum()
active_months = df[df["month"] > 0]["period_key"].nunique()
avg_month = total_sum / max(active_months, 1)
top_cat = df.groupby("category")["amount"].sum().sort_values(ascending=False)
top_name = top_cat.index[0] if not top_cat.empty else "-"
top_val = top_cat.iloc[0] if not top_cat.empty else 0

k1, k2, k3, k4 = st.columns(4)
k1.markdown(f'<div class="kpi-card"><div class="kpi-label">Общо разходи</div><div class="kpi-value">{total_sum:,.2f} {cur_sym}</div><div class="kpi-sub">{loc_choice}</div></div>', unsafe_allow_html=True)
k2.markdown(f'<div class="kpi-card"><div class="kpi-label">Средно на месец</div><div class="kpi-value">{avg_month:,.2f} {cur_sym}</div><div class="kpi-sub">{active_months} месеца</div></div>', unsafe_allow_html=True)
k3.markdown(f'<div class="kpi-card"><div class="kpi-label">1/2 на месец</div><div class="kpi-value">{avg_month/2:,.2f} {cur_sym}</div><div class="kpi-sub">на човек</div></div>', unsafe_allow_html=True)
k4.markdown(f'<div class="kpi-card"><div class="kpi-label">Топ категория</div><div class="kpi-value" style="color:{CAT_COLORS.get(top_name,"#fff")}">{top_name}</div><div class="kpi-sub">{top_val:,.2f} {cur_sym} ({top_val/total_sum*100:.1f}%)</div></div>', unsafe_allow_html=True)

st.write("")

tab1, tab2, tab3 = st.tabs(["📊 По години", "📅 Месечен анализ", "🔍 Детайли и фактури"])
PLOT_CFG = {"displayModeBar": False}

with tab1:
    grp = df.groupby(["year", "category"], as_index=False)["amount"].sum()
    grp["year_str"] = grp["year"].astype(str)
    yrs = [str(y) for y in sorted(grp["year"].unique())]
    totals_yr = grp.groupby("year_str", as_index=False)["amount"].sum().set_index("year_str").reindex(yrs).reset_index()

    fig = go.Figure()
    for cat in selected_cats:
        sub = grp[grp["category"] == cat]
        if sub.empty:
            continue
        fig.add_trace(go.Bar(
            name=cat, x=sub["year_str"], y=sub["amount"],
            marker_color=CAT_COLORS.get(cat, "#888"),
            hovertemplate=f"{cat}: %{{y:.2f}}<extra></extra>",
        ))
    fig.add_trace(go.Scatter(
        name="Общо", x=totals_yr["year_str"], y=totals_yr["amount"],
        mode="lines+markers+text",
        text=[f"{v:,.0f} {cur_sym}" for v in totals_yr["amount"]],
        textposition="top center",
        line=dict(color="#f43f5e", width=3), marker=dict(size=8),
    ))
    fig.update_layout(
        template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        barmode="stack", height=400, margin=dict(t=40, b=40, l=30, r=20),
        xaxis=dict(type="category", title="Година", gridcolor="#1f2937"),
        yaxis=dict(title=f"Сума ({cur_sym})", gridcolor="#1f2937"),
        legend=dict(orientation="h", y=1.08, x=0),
    )
    st.plotly_chart(fig, use_container_width=True, config=PLOT_CFG)

    # ─── Цена на единица енергия: Люлин vs Овча Купел + Вода ───
    st.markdown('<div class="section-title">⚡ Цена на единица енергия — Люлин и Овча Купел</div>', unsafe_allow_html=True)

    up_df = all_df[
        (all_df["consumption"].fillna(0) > 0)
        & (all_df["month"] > 0)
        & (all_df["category"].isin(["Електричество", "Вода"]))
        & (all_df["year"].isin(selected_years))
    ].copy()
    if up_df.empty:
        st.info("Няма данни за консумация (кВтч/м³).")
    else:
        up_grp = up_df.groupby(["year", "service_type", "location"], as_index=False).agg(
            amount_eur=("amount_eur", "sum"),
            consumption=("consumption", "sum"),
        )
        up_grp["price"] = up_grp["amount_eur"] / up_grp["consumption"]

        def get_series(stype, loc):
            sub = up_grp[(up_grp["service_type"] == stype) & (up_grp["location"] == loc)].sort_values("year")
            return sub

        uc1, uc2, uc3 = st.columns(3)

        def render_unit_card(col, stype, loc, title, unit_sym, color):
            sub = get_series(stype, loc)
            if sub.empty:
                col.markdown(f'<div class="kpi-card"><div class="kpi-label">{title}</div><div class="kpi-value">—</div><div class="kpi-sub">няма данни</div></div>', unsafe_allow_html=True)
                return
            latest = sub.iloc[-1]
            prev_txt = ""
            if len(sub) >= 2:
                prev = sub.iloc[-2]
                diff_pct = (latest["price"] - prev["price"]) / prev["price"] * 100
                arrow = "▲" if diff_pct >= 0 else "▼"
                prev_txt = f'{arrow} {diff_pct:+.1f}% спрямо {int(prev["year"])} ({prev["price"]:.4f})'
            col.markdown(
                f'<div class="kpi-card">'
                f'<div class="kpi-label">{title}</div>'
                f'<div class="kpi-value" style="color:{color}">{latest["price"]:.4f} €/{unit_sym}</div>'
                f'<div class="kpi-sub">{int(latest["year"])} {prev_txt}</div>'
                f'</div>',
                unsafe_allow_html=True
            )

        render_unit_card(uc1, "Електрохолд", "Люлин", "Ток — Люлин", "кВтч", "#0ea5e9")
        render_unit_card(uc2, "Електрохолд", "Овча Купел", "Ток — Овча Купел", "кВтч", "#7dd3fc")
        render_unit_card(uc3, "Вода", "Люлин", "Вода — Люлин", "м³", CAT_COLORS["Вода"])

        st.markdown("<br>", unsafe_allow_html=True)
        p1, p2 = st.columns(2)

        with p1:
            fig_e = go.Figure()
            for loc, colr in [("Люлин", "#0ea5e9"), ("Овча Купел", "#7dd3fc")]:
                sub = get_series("Електрохолд", loc)
                if sub.empty:
                    continue
                fig_e.add_trace(go.Bar(
                    name=f"Ток ({loc})",
                    x=sub["year"].astype(str),
                    y=sub["price"],
                    marker_color=colr,
                    text=[f"{v:.4f}" for v in sub["price"]],
                    textposition="outside",
                    cliponaxis=False,
                    hovertemplate=f"{loc}: %{{y:.4f}} €/кВтч<extra></extra>",
                ))
            fig_e.update_layout(
                template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                barmode="group", title="Електричество — Люлин vs Овча Купел (€/кВтч)",
                height=330, margin=dict(t=60, b=40, l=40, r=20),
                yaxis=dict(title="€/кВтч", gridcolor="#1f2937"),
                xaxis=dict(type="category", title="Година"),
                legend=dict(orientation="h", y=1.15, x=0),
            )
            st.plotly_chart(fig_e, use_container_width=True, config=PLOT_CFG)

        with p2:
            fig_w = go.Figure()
            sub_w = get_series("Вода", "Люлин")
            if not sub_w.empty:
                fig_w.add_trace(go.Bar(
                    name="Вода (Люлин)",
                    x=sub_w["year"].astype(str),
                    y=sub_w["price"],
                    marker_color="#34d399",
                    text=[f"{v:.3f}" for v in sub_w["price"]],
                    textposition="outside",
                    cliponaxis=False,
                    hovertemplate="Вода (Люлин): %{y:.4f} €/м³<extra></extra>",
                ))
            fig_w.update_layout(
                template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                title="Вода — Люлин (€/м³)",
                height=330, margin=dict(t=60, b=40, l=40, r=20),
                yaxis=dict(title="€/м³", gridcolor="#1f2937"),
                xaxis=dict(type="category", title="Година"),
                showlegend=False,
            )
            st.plotly_chart(fig_w, use_container_width=True, config=PLOT_CFG)

        rows = []
        for y in sorted(up_df["year"].unique()):
            row = {"Година": int(y)}
            for stype, loc, label in [
                ("Електрохолд", "Люлин", "Ток Люлин (€/кВтч)"),
                ("Електрохолд", "Овча Купел", "Ток Овча Купел (€/кВтч)"),
                ("Вода", "Люлин", "Вода Люлин (€/м³)"),
            ]:
                sub = up_grp[(up_grp["year"] == y) & (up_grp["service_type"] == stype) & (up_grp["location"] == loc)]
                if not sub.empty and sub["consumption"].sum() > 0:
                    row[label] = round(sub["amount_eur"].sum() / sub["consumption"].sum(), 4)
                else:
                    row[label] = None
            rows.append(row)
        tbl_df = pd.DataFrame(rows).set_index("Година")
        st.markdown("**Средна цена по години (Люлин и Овча Купел)**")
        st.dataframe(tbl_df, use_container_width=True)

    st.markdown('<div class="section-title">🥧 Разпределение и услуги</div>', unsafe_allow_html=True)
    c1, c2 = st.columns([1, 1.3])
    with c1:
        svc_sum = df.groupby("category", as_index=False)["amount"].sum()
        fig_d = px.pie(svc_sum, names="category", values="amount", hole=0.55,
                       color="category", color_discrete_map=CAT_COLORS)
        fig_d.update_traces(textinfo="percent", textfont=dict(color="#fff"))
        fig_d.add_annotation(text=f"<b>{total_sum:,.0f} {cur_sym}</b>", x=0.5, y=0.5, showarrow=False, font=dict(size=18, color="#fff"))
        fig_d.update_layout(template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", height=380, margin=dict(t=20, b=20, l=20, r=20))
        st.plotly_chart(fig_d, use_container_width=True, config=PLOT_CFG)
    with c2:
        by_svc = df.groupby("service", as_index=False)["amount"].sum().sort_values("amount", ascending=True)
        fig_s = px.bar(by_svc, x="amount", y="service", orientation="h", text="amount",
                       color_discrete_sequence=["#38bdf8"])
        fig_s.update_traces(texttemplate="%{text:.2f}", textposition="outside", cliponaxis=False)
        fig_s.update_layout(
            template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
            height=max(380, len(by_svc) * 32 + 90),
            margin=dict(t=10, b=40, l=170, r=80),
            xaxis_title=cur_sym, yaxis_title="",
        )
        st.plotly_chart(fig_s, use_container_width=True, config=PLOT_CFG)

with tab2:
    mode = st.radio("Избери изглед:", ["Една година (Яну–Дек)", "Сравнение по години (Яну–Дек)"], horizontal=True)

    if mode == "Една година (Яну–Дек)":
        yr_pick = st.selectbox("Година", sorted(df["year"].unique(), reverse=True))
        sdf = df[(df["year"] == yr_pick) & (df["month"] > 0)].copy()
        if sdf.empty:
            st.info("Няма месечни данни за тази година.")
        else:
            piv = sdf.pivot_table(index="month", columns="category", values="amount", aggfunc="sum", fill_value=0).reindex(range(1, 13)).fillna(0)
            fig_m = go.Figure()
            for cat in selected_cats:
                if cat in piv.columns and piv[cat].sum() > 0:
                    fig_m.add_trace(go.Bar(name=cat, x=BG_MONTHS, y=piv[cat].values, marker_color=CAT_COLORS.get(cat, "#888")))
            tot_m = piv.sum(axis=1)
            fig_m.add_trace(go.Scatter(name="Общо", x=BG_MONTHS, y=tot_m.values, mode="lines+markers+text",
                                       text=[f"{v:.0f}" if v > 0 else "" for v in tot_m.values], textposition="top center",
                                       line=dict(color="#f43f5e", width=3)))
            fig_m.update_layout(template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                                barmode="stack", height=400, margin=dict(t=30, b=30, l=30, r=20),
                                xaxis=dict(type="category"), yaxis_title=cur_sym,
                                legend=dict(orientation="h", y=1.08, x=0))
            st.plotly_chart(fig_m, use_container_width=True, config=PLOT_CFG)
    else:
        sdf = df[df["month"] > 0].copy()
        season = sdf.groupby(["year", "month"], as_index=False)["amount"].sum()
        fig_l = go.Figure()
        colors = px.colors.qualitative.Bold
        for i, y in enumerate(sorted(season["year"].unique())):
            sub = season[season["year"] == y].set_index("month")["amount"].reindex(range(1, 13))
            fig_l.add_trace(go.Scatter(name=str(y), x=BG_MONTHS, y=sub.values, mode="lines+markers",
                                       line=dict(width=3, color=colors[i % len(colors)]), connectgaps=False))
        fig_l.update_layout(template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                            height=400, margin=dict(t=30, b=30, l=30, r=20),
                            xaxis=dict(type="category"), yaxis_title=cur_sym,
                            legend=dict(orientation="h", y=1.08, x=0))
        st.plotly_chart(fig_l, use_container_width=True, config=PLOT_CFG)

    st.markdown('<div class="section-title">⚡ Месечна цена за единица (разделени локации)</div>', unsafe_allow_html=True)
    u1, u2 = st.columns(2)

    with u1:
        edf = all_df[
            (all_df["service_type"] == "Електрохолд")
            & (all_df["consumption"].fillna(0) > 0)
            & (all_df["month"] > 0)
            & (all_df["year"].isin(selected_years))
        ].copy()
        if not edf.empty:
            edf["price_eur"] = edf["amount_eur"] / edf["consumption"]
            edf["m_name"] = edf["month"].apply(lambda m: BG_MONTHS[int(m)-1])
            edf["series"] = edf["location"] + " (" + edf["year"].astype(str) + ")"
            fig_e = px.line(edf, x="m_name", y="price_eur", color="series", markers=True,
                            category_orders={"m_name": BG_MONTHS},
                            title="Електричество — Люлин vs Овча Купел (€/кВтч)",
                            labels={"price_eur": "€/кВтч", "series": "Локация/Година", "m_name": ""})
            fig_e.update_layout(template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", height=320, margin=dict(t=50, b=20, l=30, r=20))
            st.plotly_chart(fig_e, use_container_width=True, config=PLOT_CFG)
        else:
            st.info("Няма данни за кВтч.")

    with u2:
        wdf = all_df[
            (all_df["service_type"] == "Вода")
            & (all_df["consumption"].fillna(0) > 0)
            & (all_df["month"] > 0)
            & (all_df["year"].isin(selected_years))
        ].copy()
        if not wdf.empty:
            wdf["price_eur"] = wdf["amount_eur"] / wdf["consumption"]
            wdf["m_name"] = wdf["month"].apply(lambda m: BG_MONTHS[int(m)-1])
            fig_w = px.line(wdf, x="m_name", y="price_eur", color=wdf["year"].astype(str), markers=True,
                            category_orders={"m_name": BG_MONTHS},
                            title="Софийска вода — Люлин (€/м³)",
                            labels={"price_eur": "€/м³", "color": "Година", "m_name": ""})
            fig_w.update_layout(template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", height=320, margin=dict(t=50, b=20, l=30, r=20))
            st.plotly_chart(fig_w, use_container_width=True, config=PLOT_CFG)
        else:
            st.info("Няма данни за м³.")

with tab3:
    services = sorted(df["service"].dropna().unique().tolist())
    chosen = st.selectbox("Избери услуга / локация", services)
    sdf = df[df["service"] == chosen].copy().sort_values(["year", "month"])

    if not sdf.empty:
        m1, m2, m3 = st.columns(3)
        m1.metric("Общо", f"{sdf['amount'].sum():,.2f} {cur_sym}")
        m2.metric("Средно / месец", f"{sdf['amount'].sum() / max(sdf['month'].gt(0).sum(), 1):,.2f} {cur_sym}")
        tot_cons = sdf["consumption"].dropna().sum()
        if tot_cons > 0:
            u = sdf["unit"].dropna().iloc[0] if not sdf["unit"].dropna().empty else ""
            m3.metric(f"Консумация ({u})", f"{tot_cons:,.2f}")

        sd = sdf[sdf["month"] > 0].copy()
        if not sd.empty:
            sd["label"] = sd.apply(lambda r: f"{BG_MONTHS[int(r['month'])-1]} {int(r['year'])}", axis=1)
            fig_d = px.bar(sd, x="label", y="amount", text="amount",
                           color=sd["year"].astype(str),
                           title=f"{chosen} – по месеци", labels={"amount": cur_sym, "label": ""})
            fig_d.update_traces(texttemplate="%{text:.2f}", textposition="outside")
            fig_d.update_layout(template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                                xaxis=dict(type="category", tickangle=-45), height=340, margin=dict(t=50, b=50, l=30, r=20))
            st.plotly_chart(fig_d, use_container_width=True, config=PLOT_CFG)

        show = sdf[["year", "month", "location", "invoice", "consumption", "unit", "amount_orig", "currency", "amount"]].rename(columns={
            "year": "Година", "month": "Месец", "location": "Локация", "invoice": "Фактура",
            "consumption": "Консумация", "unit": "Мярка",
            "amount_orig": "Ориг. сума", "currency": "Валута", "amount": "Сума (избрана)"
        })
        st.dataframe(show, use_container_width=True, hide_index=True)

st.markdown("---")
st.download_button("⬇️ Изтегли всички фактури (CSV)",
                   df.to_csv(index=False).encode("utf-8-sig"),
                   file_name="domashni_smetki.csv", mime="text/csv")

"""Цветове и CSS. Цвят = нещо конкретно (услуга или апартамент) и не се сменя при филтриране.

Комбинациите са проверени за далтонизъм и контраст върху съответния фон (тъмен и светъл).
Интерфейсът е без цвят нарочно: цветни са само данните.
"""
from __future__ import annotations

from dataclasses import dataclass

import streamlit as st


@dataclass(frozen=True)
class Tokens:
    surface: str
    ink: str
    muted: str
    grid: str
    axis: str
    water: str
    electricity: str
    heating: str
    fixed: str
    electricity_night: str   # по-тъмна стъпка на същия цвят: част от тока
    hot_water: str           # топлата вода: и в кубиците, и в парното
    urgent: str              # червен текст: цветът на парното е за графиките и за букви не стига контрастът
    properties: tuple[str, ...]
    common: str


DARK = Tokens(
    surface="#1c2126", ink="#edf0f2", muted="#a3adb5", grid="#2c333a", axis="#4a555e",
    water="#338ced", electricity="#d28e05", heating="#d8453a", fixed="#76828c",
    electricity_night="#855c00", hot_water="#cc7db3", urgent="#f0695d",
    properties=("#9887ef", "#00a888", "#e76624", "#c444ac", "#5d6312"), common="#76828c",
)
LIGHT = Tokens(
    surface="#ffffff", ink="#1b2024", muted="#5c6870", grid="#e4e8eb", axis="#bcc5cb",
    water="#257de0", electricity="#e0a100", heating="#d8402f", fixed="#929ea7",
    electricity_night="#8a6300", hot_water="#a2468a", urgent="#c9301f",
    properties=("#6a4ce2", "#00b894", "#f47230", "#832a68", "#505500"), common="#929ea7",
)


def tokens() -> Tokens:
    return LIGHT if st.context.theme.type == "light" else DARK


def service_color(t: Tokens, service: str) -> str:
    return getattr(t, service) if service in ("water", "electricity", "heating") else t.fixed


def property_color(t: Tokens, key: str, order: list[str]) -> str:
    """По реда на добавяне. Шестият и следващите са в неутрален цвят: повече проверени цветове няма."""
    named = [k for k in order if k != "common"]
    i = named.index(key) if key in named else 99
    return t.properties[i] if i < len(t.properties) else t.common


def css(t: Tokens) -> str:
    return f"""
<style>
/* на голям монитор страницата е по-широка, а менюто започва там, където и тя, вместо в ъгъла на екрана */
:root {{ --page: clamp(1240px, 60vw, 1600px); }}
.block-container, [data-testid="stMainBlockContainer"] {{ max-width: var(--page); padding-top: 4.5rem; }}
@media (min-width: 1240px) {{
  [data-testid="stToolbar"] {{ padding-left: calc((100vw - var(--page)) / 2 + 5rem - 24px); }}
}}
.stCard {{ background: {t.surface}; }}
.b-muted {{ color: {t.muted}; }}
.b-num {{ font-variant-numeric: tabular-nums; }}

/* броячът: черни барабани за евро, червени за центове, като на водомер */
.b-meter {{ display: flex; flex-wrap: wrap; align-items: flex-end; gap: 3px; margin: .35rem 0 .9rem; }}
.b-meter i {{
  font-style: normal; font-weight: 700; font-size: 3.4rem; line-height: 1; color: #fff;
  min-width: 2.35rem; padding: .5rem .2rem .55rem; text-align: center; border-radius: 4px;
  background: linear-gradient(#050607 0, #23292e 26%, #23292e 74%, #050607 100%);
}}
.b-meter i.c {{ background: linear-gradient(#5c0f0a 0, #b52a1f 26%, #b52a1f 74%, #5c0f0a 100%); }}
.b-meter b {{ font-size: 3rem; line-height: 1; padding: 0 .1rem .25rem; }}
.b-meter span {{ font-size: 2rem; line-height: 1; padding: 0 0 .55rem .45rem; font-weight: 600; }}
.b-meter small {{ font-size: 1.1rem; line-height: 1; padding: 0 0 .7rem .3rem; }}

.b-lead {{ font-size: 1.1rem; line-height: 1.5; max-width: 34rem; margin: 0; }}
.b-big {{ font-size: 1.55rem; line-height: 1.25; font-weight: 700; margin: 0; }}

/* име, лента, сума */
.b-bars {{ display: grid; grid-template-columns: max-content 1fr max-content; gap: .5rem .9rem; align-items: center; }}
.b-bars u {{ display: block; height: 8px; border-radius: 0 4px 4px 0; text-decoration: none; min-width: 2px; }}
.b-bars span:nth-child(3n) {{ text-align: right; font-weight: 600; font-variant-numeric: tabular-nums; }}

.b-stats {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 1.2rem 1.5rem;
            border-top: 1px solid {t.grid}; border-bottom: 1px solid {t.grid}; padding: 1rem 0; margin: .4rem 0; }}
.b-stats.even {{ grid-template-columns: 1fr 1fr; }}
.b-stats div > b {{ display: block; font-size: 1.55rem; line-height: 1.25; font-weight: 700; }}
.b-stats small {{ color: {t.muted}; font-size: .9rem; }}

table.b-table {{ width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }}
table.b-table th {{ color: {t.muted}; font-weight: 500; text-align: right; padding: .35rem .5rem; font-size: .92rem; }}
table.b-table td {{ text-align: right; padding: .5rem .5rem; border-top: 1px solid {t.grid}; white-space: nowrap; }}
table.b-table th:first-child, table.b-table td:first-child {{ text-align: left; padding-left: 0; }}
table.b-table th:last-child, table.b-table td:last-child {{ padding-right: 0; }}
table.b-table.text th:not(:last-child), table.b-table.text td:not(:last-child) {{ text-align: left; }}
table.b-table tr.sum td {{ font-weight: 700; border-top: 1px solid {t.axis}; }}
.b-key {{ display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: .5rem; }}
.b-scroll {{ overflow-x: auto; }}
.b-scroll.b-latest {{ direction: rtl; }}  /* на тесен екран започва от последните месеци */
.b-scroll.b-latest > * {{ direction: ltr; }}

/* редове с бутон: име, сума, действие */
[class*="st-key-line_"] {{ border-top: 1px solid {t.grid}; padding: .4rem 0; min-height: 2.9rem; }}
[class*="st-key-line_"] [data-testid="stBaseButton-tertiary"] {{ min-height: 2rem; padding-top: 0; padding-bottom: 0; }}
[class*="st-key-line_"] small {{ font-size: .9rem; }}
.b-r {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
.b-strong {{ font-weight: 700; }}
.b-indent:not(.b-r) {{ padding-left: 1.1rem; }}
[class*="st-key-line_cost_head"], [class*="st-key-line_tax_head"] {{ border-top: 0; padding-top: 0; min-height: 0; }}
[class*="st-key-line_cost_sum_"], [class*="st-key-line_cost_total"], [class*="st-key-line_tax_total"] {{
  border-top-color: {t.axis};
}}
/* сумите в полетата са една под друга с общото; сивото е прието, а не въведено */
[class*="st-key-line_tax_"] input {{ text-align: right; font-variant-numeric: tabular-nums; }}
[class*="st-key-line_tax_"] input::placeholder {{ font-style: italic; }}
[class*="st-key-line_tax_fields_"] {{ border-top: 0; padding: 0 0 .7rem; justify-content: flex-end; }}

/* платено по месеци: едни и същи колони за имената на месеците и за всяка година */
[class*="st-key-payments_"] {{ overflow-x: auto; padding: 0 2px; }}
[class*="st-key-payrow_"] {{
  display: grid; grid-template-columns: 4rem repeat(12, minmax(0, 1fr)) 7.2rem; gap: .35rem; align-items: center;
  padding: .2rem 0; min-width: 930px;  /* в тесен прозорец се превърта настрани, а годината остава на място */
}}
[class*="st-key-payrow_"] > :first-child {{
  position: sticky; left: -2px; z-index: 1; align-self: stretch; display: flex; align-items: center; background: {t.surface};
}}
[class*="st-key-payrow_"] > *, [class*="st-key-paysmall_"] > * {{ width: 100% !important; min-width: 0; }}
[class*="st-key-payrow_"] > :last-child {{ grid-column: -2 / -1; }}
[class*="st-key-payrow_"] small {{ font-size: .85rem; line-height: 1.2; }}
[class*="st-key-paysmall_"] {{
  display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: .3rem .4rem; padding: .7rem 0;
  border-top: 1px solid {t.grid};
}}
[class*="st-key-paysmall_"] > :first-child {{ grid-area: 1 / 1 / 2 / 3; }}
[class*="st-key-paysmall_"] > :last-child {{ grid-area: 1 / 3 / 2 / 5; }}
[class*="st-key-pay_"] input {{ text-align: right; font-variant-numeric: tabular-nums; padding: 0 .5rem 0 .2rem; }}
[class*="st-key-pay_"] input::placeholder {{ font-style: italic; }}
[class*="st-key-pay_now_"] [data-testid="stTextInputRootElement"] {{ border-color: {t.muted}; }}
[class*="st-key-pay_soon_"] [data-testid="stTextInputRootElement"] {{ border-style: dashed; background: transparent; }}
.b-flat {{ font-weight: 700; padding: .8rem 0 .2rem; }}

/* колко от срока на договора е минал */
.b-term {{ margin: .2rem 0 .9rem; }}
.b-term > div {{ height: 8px; border-radius: 4px; background: {t.grid}; overflow: hidden; }}
.b-term u {{ display: block; height: 100%; background: {t.muted}; border-radius: 4px; }}
.b-term.soon u {{ background: {t.heating}; }}
.b-term p {{ display: flex; justify-content: space-between; margin: .3rem 0 0; color: {t.muted}; font-size: .9rem;
             font-variant-numeric: tabular-nums; }}

/* графика, в която колоните се кликат */
[class*="st-key-pick_"] .nsewdrag {{ cursor: pointer; }}

/* кой месец има фактура; червената рамка минава през целия месец до името на липсващата */
.b-cover {{ display: grid; gap: 4px 3px; align-items: center; font-size: .85rem; min-width: max-content; padding: 3px; }}
.b-cover i, .b-legend i {{ display: block; height: 16px; border-radius: 3px; }}
.b-cover > span {{ position: sticky; left: 0; background: {t.surface}; padding-right: .4rem; z-index: 1; }}
.b-cover i.no, .b-legend i.no {{ border: 1px solid {t.grid}; }}
.b-cover i.gap, .b-legend i.gap {{
  border: 1.5px solid {t.heating};
  background: repeating-linear-gradient(-45deg, {t.heating} 0 2px, transparent 2px 5px);
}}
.b-cover i.wait, .b-legend i.wait {{ border: 1.5px dashed {t.muted}; }}
.b-cover em {{ font-style: normal; color: {t.muted}; white-space: nowrap; width: 0; }}  /* годината не разпъва колоната */
.b-cover b {{ align-self: stretch; margin: -2px -3px -4px; border: 1.5px solid {t.heating}; border-radius: 5px;
              background: color-mix(in srgb, {t.heating} 16%, transparent); }}
.b-cover small {{
  justify-self: start; position: sticky; left: 3px; right: 3px;  /* вижда се и когато месецът ѝ е извън екрана */
  white-space: nowrap; font-size: .95rem; font-weight: 600; color: {t.ink};
  background: color-mix(in srgb, {t.heating} 16%, {t.surface});
  border: 1.5px solid {t.heating}; border-radius: 5px; padding: .1rem .5rem; margin: 0 -3px;
}}
.b-cover small.end {{ justify-self: end; }}
.b-legend {{ display: flex; flex-wrap: wrap; gap: .3rem 1.2rem; margin: .7rem 0 .4rem; color: {t.muted}; font-size: .9rem; }}
.b-legend span {{ display: inline-flex; align-items: center; gap: .45rem; }}
.b-legend i {{ width: 16px; }}

/* поясненията: Streamlit ги прави с прозрачност и в светлата тема са под 4,5:1, а на телефон ги реже на два реда */
[data-testid="stCaptionContainer"], [data-testid="stCardCaption"] {{ opacity: 1; }}
[data-testid="stCardCaption"], [data-testid="stCardCaption"] * {{ -webkit-line-clamp: unset; }}
[data-testid="stCaptionContainer"] *, [data-testid="stCardCaption"] * {{ color: {t.muted}; }}
[data-testid="stCaptionContainer"] code {{ color: {t.ink}; background: {t.grid}; }}

/* Streamlit пише с бяло върху основния бутон, а в тъмната тема той е светъл */
[data-testid="stBaseButton-primary"]:not(:disabled), [data-testid="stBaseButton-primary"]:not(:disabled) * {{
  color: {t.surface};
}}

/* „Запази“ изпъква чак когато има какво да се записва. Дотогава е тих, но работи: клик направо от полето не се губи */
[class*="st-key-save_bar_"]:not(:has([class*="_cancel"])) [data-testid="stBaseButton-primary"] {{
  background: transparent; border-color: {t.axis};
}}
[class*="st-key-save_bar_"]:not(:has([class*="_cancel"])) [data-testid="stBaseButton-primary"] * {{ color: {t.muted}; }}

/* избраните стойности във филтъра */
[data-testid="stMultiSelect"] [data-tag], [data-testid="stMultiSelect"] [data-tag] * {{
  background-color: {t.grid}; color: {t.ink};
}}

/* полето за качване няма превод в Streamlit */
[data-testid="stFileUploaderDropzone"] button {{ font-size: 0; }}
[data-testid="stFileUploaderDropzone"] button p,
[data-testid="stFileUploaderDropzoneInstructions"] * {{ font-size: 0 !important; }}
[data-testid="stFileUploaderDropzone"] button::after {{ content: "Избери файлове"; font-size: 1rem; }}
[data-testid="stFileUploaderDropzoneInstructions"]::after {{ content: "или ги провлачи тук"; color: {t.muted}; }}

@media (max-width: 640px) {{
  [class*="st-key-save_bar_"] .b-r {{ white-space: normal; text-align: left; }}
  .b-meter i {{ font-size: 2.5rem; min-width: 1.75rem; }}
  .b-meter b {{ font-size: 2.2rem; }}
  .b-indent:not(.b-r) {{ padding-left: .6rem; }}
  [class*="st-key-line_"] [data-testid="stBaseButton-tertiary"] {{ padding-left: 0; padding-right: 0; }}
  table.b-table {{ font-size: .92rem; }}
  table.b-table th, table.b-table td {{ padding-left: .2rem; padding-right: .2rem; }}
  table.b-table:not(.tight) td:first-child {{ white-space: normal; min-width: 7.5rem; }}
}}
</style>"""

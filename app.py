"""Сметки: табло за разходите на апартаментите."""
import streamlit as st

from bills import theme, ui

st.set_page_config(page_title="Сметки", page_icon="static/icon.png", layout="wide")

page = st.navigation(
    [
        st.Page("views/overview.py", title="Табло", icon=":material/bar_chart:", default=True),
        st.Page("views/apartments.py", title="Апартаменти", icon=":material/apartment:"),
        st.Page("views/usage.py", title="Потребление", icon=":material/electric_meter:"),
        st.Page("views/invoices.py", title="Фактури", icon=":material/receipt_long:"),
        st.Page("views/phone.py", title="Телефон", icon=":material/smartphone:"),
        st.Page("views/internet.py", title="Интернет", icon=":material/wifi:"),
        st.Page("views/taxes.py", title="Данъци", icon=":material/account_balance:"),
        st.Page("views/fixed.py", title="Постоянни разходи", icon=":material/edit_calendar:"),
    ],
    position="top",
)
st.html(theme.css(theme.tokens()))
ui.prepare()
if st.session_state.get("page") != page.url_path:  # идва от друга страница: филтрите пренасят избора, виж ui._carry()
    st.session_state.update(page=page.url_path, visit=st.session_state.get("visit", 0) + 1)
page.run()
ui.housekeeping()

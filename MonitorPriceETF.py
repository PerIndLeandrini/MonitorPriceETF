import io
import json
from datetime import datetime, timezone

import pandas as pd
import requests
import streamlit as st
import yfinance as yf

# =============================
# App Config
# =============================
st.set_page_config(
    page_title="ETF Last Price by ISIN",
    page_icon="📈",
    layout="wide",
)

st.title("📈 ETF Last Price by ISIN")
st.caption(
    "Inserisci gli ISIN degli ETF: l'app risolve il simbolo Yahoo Finance e mostra l'ultimo prezzo (regular market price)."
)

# Sidebar controls
st.sidebar.subheader("⚙️ Opzioni")
convert_to_eur = st.sidebar.checkbox("Mostra anche il prezzo in EUR", value=True, help="Converte il last price nella valuta EUR usando i cambi Yahoo.")
refresh_minutes = st.sidebar.number_input("Auto-refresh (minuti)", min_value=0.0, step=0.5, value=0.0, help="Imposta > 0 per aggiornare automaticamente la pagina.")

show_fx_details = st.sidebar.checkbox(
    "Mostra dettagli conversione (FX e numerico EUR)",
    value=False,
    help="Se attivo, mostra FX_to_EUR e LastPrice_EUR (numerico) nella tabella.",
)

# Autorefresh compatibile
st_autorefresh = None
try:
    from streamlit_autorefresh import st_autorefresh as _auto
    st_autorefresh = _auto
except Exception:
    try:
        from streamlit import st_autorefresh as _auto2  # disponibile su versioni recenti
        st_autorefresh = _auto2
    except Exception:
        st_autorefresh = None

if refresh_minutes and refresh_minutes > 0 and st_autorefresh:
    st_autorefresh(interval=int(refresh_minutes * 60 * 1000), key="autorefresh_timer")

# =============================
# Helpers
# =============================
DEFAULT_MAPPING = {
    # Simone's initial list (puoi modificarla dalla sidebar)
    "IE00B4L5Y983": "SWDA.L",     # iShares MSCI World (Acc) — LSE
    "LU0908500753": "MEUD.MI",     # Amundi STOXX Europe 600 (Acc) — Borsa Italiana
    "LU2194449075": "LOWD.F",      # BNP Paribas Low Carbon 300 World PAB — Frankfurt (alt: LU2194449075.SG)
    "IE00BKM4GZ66": "EIMI.L",      # iShares MSCI EM IMI (Acc) — LSE
    "NL0011683594": "TDIV.AS",     # VanEck Developed Markets Dividend Leaders — Euronext Amsterdam
    "IE00BL25JM42": "XDEV.DE",     # Xtrackers MSCI World Value — Xetra
}

MAPPING_FILE = "mapping_isin_symbol.csv"

@st.cache_data(show_spinner=False)
def load_mapping() -> pd.DataFrame:
    """Load local mapping CSV if present, else use defaults."""
    try:
        df = pd.read_csv(MAPPING_FILE, dtype=str).fillna("")
        # Ensure required columns
        if not set(["ISIN", "YahooSymbol"]).issubset(df.columns):
            raise ValueError("CSV deve contenere colonne ISIN, YahooSymbol")
        return df
    except Exception:
        df = pd.DataFrame(
            {"ISIN": list(DEFAULT_MAPPING.keys()), "YahooSymbol": list(DEFAULT_MAPPING.values())}
        )
        return df


def save_mapping(df: pd.DataFrame):
    cols = ["ISIN", "YahooSymbol"]
    df2 = df[cols].dropna(how="all").copy()
    df2.to_csv(MAPPING_FILE, index=False)


@st.cache_data(show_spinner=False)
def yahoo_symbol_search(query: str) -> list[dict]:
    """Use Yahoo Finance search endpoint to find best-matching symbols for an ISIN or name."""
    url = "https://query2.finance.yahoo.com/v1/finance/search"
    params = {"q": query, "quotesCount": 10, "newsCount": 0, "enableNavLinks": False}
    headers = {"User-Agent": "Mozilla/5.0"}
    try:
        r = requests.get(url, params=params, headers=headers, timeout=8)
        r.raise_for_status()
        data = r.json()
        return data.get("quotes", [])
    except Exception:
        return []


def resolve_symbol(isin: str, mapping_df: pd.DataFrame) -> tuple[str, str]:
    """Return (symbol, source). Source is 'mapping' or 'search' or '' if not found."""
    if not isin:
        return "", ""
    # 1) mapping first
    m = mapping_df.loc[mapping_df["ISIN"].str.upper() == isin.upper(), "YahooSymbol"]
    if not m.empty and str(m.iloc[0]).strip():
        return str(m.iloc[0]).strip(), "mapping"
    # 2) yahoo search
    quotes = yahoo_symbol_search(isin)
    # Prefer ETFs and funds
    def score(q: dict) -> int:
        s = 0
        if str(q.get("symbol", "")).upper().endswith(('.MI', '.DE', '.AS', '.PA', '.F', '.L', '.SW', '.SG', '.IR', '.VX', '.MC')):
            s += 1
        if (q.get("quoteType") or "").lower() in {"etf", "fund"}:
            s += 3
        if (q.get("isYahooFinance")):
            s += 1
        if isin.lower() in (q.get("isin", "") or "").lower():
            s += 5
        return s

    if quotes:
        best = sorted(quotes, key=score, reverse=True)[0]
        symbol = best.get("symbol", "")
        return symbol, "search" if symbol else ""
    return "", ""


@st.cache_data(show_spinner=False)
def fetch_last_price(symbol: str) -> dict:
    """Fetch last price and meta using yfinance. Returns dict with fields or empty on failure."""
    if not symbol:
        return {}
    try:
        t = yf.Ticker(symbol)
        out = {
            "Symbol": symbol,
            "LastPrice": None,
            "Currency": None,
            "Exchange": None,
            "AsOfUTC": None,
        }
        # fast_info is quickest
        try:
            fi = t.fast_info
            out["LastPrice"] = fi.get("last_price") or fi.get("last_price".upper())
            out["Currency"] = fi.get("currency")
            out["Exchange"] = fi.get("exchange") or fi.get("market")
        except Exception:
            pass

        # Fallback to info
        if out["LastPrice"] is None or out["Currency"] is None:
            try:
                info = t.info or {}
                out["LastPrice"] = out["LastPrice"] if out["LastPrice"] is not None else info.get("regularMarketPrice")
                out["Currency"] = out["Currency"] or info.get("currency")
                out["Exchange"] = out["Exchange"] or info.get("exchange") or info.get("fullExchangeName")
            except Exception:
                pass

        # Fallback to recent close
        if out["LastPrice"] is None:
            try:
                hist = t.history(period="1d")
                if not hist.empty:
                    out["LastPrice"] = float(hist["Close"].iloc[-1])
            except Exception:
                pass

        out["AsOfUTC"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        # Clean currency code sometimes None for some venues
        if out["Currency"] is None:
            try:
                out["Currency"] = t.get_info().get("currency")
            except Exception:
                pass

        # If still no price, return empty to signal failure
        if out["LastPrice"] is None:
            return {}
        return out
    except Exception:
        return {}


@st.cache_data(ttl=300, show_spinner=False)
def fx_to_eur_rate(currency: str) -> float | None:
    """Return conversion rate to EUR (1 unit of 'currency' in EUR). Uses Yahoo FX pairs."""
    if not currency:
        return None
    cur = currency.upper()
    if cur == "EUR":
        return 1.0
    # Try direct pair like USDEUR=X
    pair = f"{cur}EUR=X"
    try:
        t = yf.Ticker(pair)
        fi = getattr(t, "fast_info", {}) or {}
        rate = fi.get("last_price")
        if rate is None:
            info = t.info or {}
            rate = info.get("regularMarketPrice")
        if rate:
            return float(rate)
    except Exception:
        pass
    # Try inverse pair EUR{cur}=X and invert
    inv_pair = f"EUR{cur}=X"
    try:
        t2 = yf.Ticker(inv_pair)
        fi2 = getattr(t2, "fast_info", {}) or {}
        inv = fi2.get("last_price")
        if inv is None:
            info2 = t2.info or {}
            inv = info2.get("regularMarketPrice")
        if inv:
            return 1.0 / float(inv)
    except Exception:
        pass
    return None


# =============================
# Sidebar: Mapping editor & import/export
# =============================
st.sidebar.header("⚙️ Mapping ISIN ⇄ Yahoo Symbol")
mapping_df = load_mapping()

with st.sidebar.expander("Mostra/Modifica mapping", expanded=False):
    _edited = st.data_editor(
        mapping_df,
        num_rows="dynamic",
        use_container_width=True,
        key="mapping_editor",
        column_config={
            "ISIN": st.column_config.TextColumn(help="Codice ISIN"),
            "YahooSymbol": st.column_config.TextColumn(help="Simbolo Yahoo Finance, es. SWDA.L"),
        },
    )
    col_s1, col_s2 = st.columns(2)
    with col_s1:
        if st.button("💾 Salva mapping", use_container_width=True):
            save_mapping(_edited)
            st.toast("Mapping salvato su mapping_isin_symbol.csv", icon="✅")
            st.cache_data.clear()
    with col_s2:
        uploaded = st.file_uploader("Importa mapping CSV (ISIN,YahooSymbol)", type=["csv"], label_visibility="collapsed")
        if uploaded is not None:
            df_up = pd.read_csv(uploaded, dtype=str).fillna("")
            save_mapping(df_up)
            st.toast("Mapping importato e salvato.", icon="✅")
            st.cache_data.clear()

st.sidebar.markdown("---")
st.sidebar.download_button(
    label="⬇️ Esporta mapping CSV",
    data=mapping_df.to_csv(index=False).encode("utf-8"),
    file_name="mapping_isin_symbol.csv",
    mime="text/csv",
    use_container_width=True,
)

# =============================
# Main input
# =============================
st.subheader("1) Inserisci/controlla l'elenco ETF")
def_df = pd.DataFrame(
    [
        {"Name": "ISHARES MSCI WORLD (ACC)", "ISIN": "IE00B4L5Y983", "YahooSymbol": ""},
        {"Name": "AMUNDI STOXX EUROPE 600 (ACC)", "ISIN": "LU0908500753", "YahooSymbol": ""},
        {"Name": "BNPP LOW CARBON 300 WORLD PAB", "ISIN": "LU2194449075", "YahooSymbol": ""},
        {"Name": "ISHARES MSCI EM IMI (ACC)", "ISIN": "IE00BKM4GZ66", "YahooSymbol": ""},
        {"Name": "VANECK DM DIVIDEND LEADERS", "ISIN": "NL0011683594", "YahooSymbol": ""},
        {"Name": "XTRACKERS MSCI WORLD VALUE", "ISIN": "IE00BL25JM42", "YahooSymbol": ""},
    ]
)

items_df = st.data_editor(
    def_df,
    num_rows="dynamic",
    use_container_width=True,
    key="items_editor",
    column_config={
        "Name": st.column_config.TextColumn(help="Nome ETF (opzionale)"),
        "ISIN": st.column_config.TextColumn(help="Codice ISIN (obbligatorio)"),
        "YahooSymbol": st.column_config.TextColumn(help="Override simbolo Yahoo (facoltativo)"),
    },
)

st.subheader("2) Risoluzione simboli e prezzo")
col_b1, col_b2 = st.columns([1, 1])

with col_b1:
    auto_resolve = st.checkbox("Prova a risolvere automaticamente il simbolo da ISIN (Yahoo Search)", value=True)
with col_b2:
    run_btn = st.button("🔎 Recupera ultimo prezzo", type="primary", use_container_width=True)

results_df = pd.DataFrame()

if run_btn:
    rows = []
    mapping_df = load_mapping()  # ensure latest
    for _, row in items_df.iterrows():
        name = (row.get("Name") or "").strip()
        isin = (row.get("ISIN") or "").strip()
        override_symbol = (row.get("YahooSymbol") or "").strip()
        if not isin:
            continue

        symbol = ""
        source = ""
        # Priority: override > mapping > auto search (optional)
        if override_symbol:
            symbol = override_symbol
            source = "manual"
        else:
            symbol, source = resolve_symbol(isin, mapping_df)
            if not symbol and auto_resolve:
                symbol, source = resolve_symbol(isin, mapping_df)

        price_info = fetch_last_price(symbol) if symbol else {}

        rows.append(
            {
                "Name": name,
                "ISIN": isin,
                "YahooSymbol": symbol,
                "SymbolSource": source,
                "LastPrice": price_info.get("LastPrice"),
                "Currency": price_info.get("Currency"),
                "Exchange": price_info.get("Exchange"),
                "AsOfUTC": price_info.get("AsOfUTC"),
                "Status": "OK" if price_info else ("NO PRICE" if symbol else "NO SYMBOL"),
            }
        )

    results_df = pd.DataFrame(rows)

    # Add EUR conversion columns if requested
    if convert_to_eur and not results_df.empty:
        def _conv(row):
            try:
                price = float(row.get("LastPrice")) if row.get("LastPrice") is not None else None
                cur = row.get("Currency")
                if price is None or not cur:
                    return pd.Series({"FX_to_EUR": None, "LastPrice_EUR": None})
                rate = fx_to_eur_rate(str(cur))
                return pd.Series({"FX_to_EUR": rate, "LastPrice_EUR": (price * rate) if rate else None})
            except Exception:
                return pd.Series({"FX_to_EUR": None, "LastPrice_EUR": None})
        extra = results_df.apply(_conv, axis=1)
        results_df = pd.concat([results_df, extra], axis=1)

    st.success("Aggiornamento completato.")
    # Pretty display with optional EUR formatted column
    # --- DISPLAY TABELLA -------------------------------------------------
    display_df = results_df.copy()

    # Formatter € in stile italiano
    def _fmt_eur(x):
        try:
            v = float(x)
            s = f"{v:,.2f}"  # 1,234.56
            s = s.replace(",", "_").replace(".", ",").replace("_", ".")  # 1.234,56
            return f"€ {s}"
        except Exception:
            return None

    # Colonne in € (testuali) per lettura chiara
    if not display_df.empty:
        # Se il titolo quota già in EUR → mostra LastPrice_€
        if "Currency" in display_df.columns and "LastPrice" in display_df.columns:
            display_df["LastPrice_€"] = display_df.apply(
                lambda r: _fmt_eur(r["LastPrice"]) if str(r.get("Currency")).upper() == "EUR" and pd.notnull(r.get("LastPrice")) else None,
                axis=1,
            )
        # Se è attiva la conversione → mostra anche la versione formattata in EUR
        if convert_to_eur and "LastPrice_EUR" in display_df.columns:
            display_df["LastPrice_EUR_€"] = display_df["LastPrice_EUR"].apply(_fmt_eur)

    # Nascondi dettagli conversione se non richiesti
    if not show_fx_details:
        for c in ["FX_to_EUR", "LastPrice_EUR"]:
            if c in display_df.columns:
                del display_df[c]

    # Config colonne (un solo dizionario!)
    col_cfg = {}
    if "LastPrice" in display_df.columns:
        col_cfg["LastPrice"] = st.column_config.NumberColumn(
            format="%.4f", help="Ultimo prezzo nella valuta di quotazione"
        )
    if show_fx_details and "FX_to_EUR" in display_df.columns:
        col_cfg["FX_to_EUR"] = st.column_config.NumberColumn(
            format="%.6f", help="Fattore di conversione verso EUR"
        )
    if show_fx_details and "LastPrice_EUR" in display_df.columns:
        col_cfg["LastPrice_EUR"] = st.column_config.NumberColumn(
            format="%.4f", help="Prezzo convertito in EUR (valore numerico)"
        )
    if "LastPrice_€" in display_df.columns:
        col_cfg["LastPrice_€"] = st.column_config.TextColumn(
            help="Prezzo in EUR formattato (se la valuta di quotazione è EUR)"
        )
    if "LastPrice_EUR_€" in display_df.columns:
        col_cfg["LastPrice_EUR_€"] = st.column_config.TextColumn(
            help="Prezzo in EUR formattato (es. € 1.000,00)"
        )

    st.dataframe(
        display_df,
        use_container_width=True,
        column_config=col_cfg,
    )
    # Export buttons
    if not results_df.empty:
        st.markdown("### 3) Esporta")
        # CSV
        csv_bytes = results_df.to_csv(index=False).encode("utf-8")
        st.download_button(
            label="⬇️ Scarica CSV",
            data=csv_bytes,
            file_name=f"etf_last_price_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
            mime="text/csv",
            use_container_width=True,
        )
        # Excel
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
            results_df.to_excel(writer, sheet_name="Prices", index=False)
            wb = writer.book
            ws = writer.sheets["Prices"]
            # Larghezze colonne auto
            for i, col in enumerate(results_df.columns):
                width = min(40, max(10, results_df[col].astype(str).str.len().max() + 2))
                ws.set_column(i, i, width)
            # Applica formato valuta EUR alla colonna LastPrice_EUR se presente
            try:
                if "LastPrice_EUR" in results_df.columns:
                    eur_fmt = wb.add_format({"num_format": "€ #.##0,00"})
                    col_idx = results_df.columns.get_loc("LastPrice_EUR")
                    # Reimposta la colonna con formato numerico EUR (mantiene larghezza)
                    ws.set_column(col_idx, col_idx, ws.colinfo[col_idx][0][0] if hasattr(ws, 'colinfo') else 14, eur_fmt)
            except Exception:
                pass
        st.download_button(
            label="⬇️ Scarica Excel (.xlsx)",
            data=output.getvalue(),
            file_name=f"etf_last_price_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )

st.markdown("---")
st.caption(
    "Suggerimenti: se un ISIN non viene risolto, specifica manualmente il simbolo Yahoo nella colonna 'YahooSymbol' oppure aggiungilo al mapping nella sidebar."
)

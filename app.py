import os
import threading
import time
import datetime

import numpy as np
import streamlit as st
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from config import (
    CHAIN_DEFAULT, ADDRESS_DEFAULT, WINDOW_DEFAULT,
    PROVIDERS, PROV_ORDER, CHAINS,
)
from store import DataStore
from feeds import FeedSession, resolve_pools

st.set_page_config(
    page_title="DexPaprika Price Monitor",
    page_icon="📡",
    layout="wide",
    initial_sidebar_state="expanded",
)


def _default_active(chain):
    active = set()
    for src, cfg in PROVIDERS.items():
        if cfg["chains"] and chain.lower() not in cfg["chains"]:
            continue
        if cfg.get("requires_key") and not os.environ.get(cfg["requires_key"], ""):
            continue
        active.add(src)
    return active


def _start_feeds(chain, address, active):
    st.session_state.status = "starting"
    if st.session_state.session:
        st.session_state.session.terminate()

    ds_url, dp_url, base_sym, decimals = resolve_pools(chain, address)
    store   = DataStore(active)
    session = FeedSession(store, chain, address, active, ds_url, dp_url, base_sym, decimals)

    st.session_state.store    = store
    st.session_state.session  = session
    st.session_state.active   = active
    st.session_state.base_sym = base_sym
    st.session_state.ds_url   = ds_url
    st.session_state.dp_url   = dp_url
    st.session_state.feed_key = f"{chain}:{address}"
    st.session_state.status   = "running"


for key, default in [
    ("store",    None),
    ("session",  None),
    ("active",   _default_active(CHAIN_DEFAULT)),
    ("status",   "idle"),
    ("base_sym", "Token"),
    ("ds_url",   None),
    ("dp_url",   None),
    ("feed_key", ""),
]:
    if key not in st.session_state:
        st.session_state[key] = default


with st.sidebar:
    st.title("📡 Controls")
    st.divider()

    chain   = st.selectbox("Chain", CHAINS, index=CHAINS.index(CHAIN_DEFAULT))
    address = st.text_input("Token / Pool Address", value=ADDRESS_DEFAULT)

    st.divider()
    st.markdown("**Active providers**")
    provider_checks = {}
    for src, cfg in PROVIDERS.items():
        chain_ok = not cfg["chains"] or chain.lower() in cfg["chains"]
        key_ok   = not cfg.get("requires_key") or bool(os.environ.get(cfg["requires_key"], ""))
        disabled = not (chain_ok and key_ok)
        default  = src in st.session_state.active and not disabled
        label    = cfg["label"]
        if not chain_ok:
            label += " *(chain)*"
        elif not key_ok:
            label += " *(no key)*"
        provider_checks[src] = st.checkbox(label, value=default, disabled=disabled, key=f"cb_{src}")

    st.divider()
    window_sec    = st.slider("Time window (s)", min_value=30, max_value=600, step=30, value=WINDOW_DEFAULT)
    refresh_map   = {"1 s": 1, "2 s": 2, "5 s": 5, "10 s": 10, "⏸ Pause": 0}
    refresh_label = st.selectbox("Refresh rate", list(refresh_map.keys()), index=1)
    refresh_rate  = refresh_map[refresh_label]

    st.divider()
    start_btn = st.button("▶  Start / Restart feeds", type="primary", use_container_width=True)
    stop_btn  = st.button("⏹  Stop feeds", use_container_width=True)

    current_key = f"{chain}:{address}"
    if (st.session_state.status == "running"
            and st.session_state.feed_key
            and st.session_state.feed_key != current_key):
        st.warning("⚠ Chain/address changed — press **Start / Restart** to apply.", icon=None)

if start_btn:
    active = {src for src, checked in provider_checks.items() if checked}
    _start_feeds(chain, address, active)

if stop_btn and st.session_state.session:
    st.session_state.session.terminate()
    st.session_state.session  = None
    st.session_state.feed_key = ""
    st.session_state.status   = "idle"

if st.session_state.status == "idle" and st.session_state.session is None:
    active = {src for src, checked in provider_checks.items() if checked}
    threading.Thread(target=_start_feeds, args=(chain, address, active), daemon=True).start()

status = st.session_state.status
store  = st.session_state.store

header_col, status_col = st.columns([3, 1])
with header_col:
    st.markdown(f"## DexPaprika Price Monitor — `{st.session_state.base_sym}`")
with status_col:
    if status == "running":
        st.success("● Live", icon=None)
    elif status == "starting":
        st.warning("⟳ Starting…")
    else:
        st.info("○ Idle")

if store is None:
    st.info("Press **Start / Restart feeds** in the sidebar to begin, or wait for auto-start.")
    st.stop()

now, snap, errs = store.snapshot(window_sec)

fig = make_subplots(
    rows=2, cols=1, shared_xaxes=True,
    row_heights=[0.68, 0.32], vertical_spacing=0.08,
    subplot_titles=["Price (USD) — all providers", "VWAP beta − legacy spread (USD)"],
)

any_data = False
for src in PROV_ORDER:
    if src not in st.session_state.active:
        continue
    cfg = PROVIDERS[src]
    d   = snap.get(src, {})
    xs  = [datetime.datetime.utcfromtimestamp(t) for t in d.get("times", [])]
    ys  = d.get("prices", [])
    if not xs:
        continue
    any_data = True
    fig.add_trace(go.Scatter(
        x=xs, y=ys,
        name=cfg["label"],
        mode="lines",
        line=dict(color=cfg["color"], width=1.8),
        hovertemplate="<b>%{fullData.name}</b><br>%{x|%H:%M:%S}<br>$%{y:,.4f}<extra></extra>",
    ), row=1, col=1)

leg = snap.get("token_price", {})
bet = snap.get("token_price_beta", {})
if leg.get("times") and bet.get("times"):
    tg = np.linspace(now - window_sec, now, max(int(window_sec / 0.1), 2))
    def _interp(d):
        ts = np.array(d["times"])
        ps = np.array(d["prices"])
        _, ix = np.unique(ts, return_index=True)
        return np.interp(tg, ts[ix], ps[ix], left=ps[ix[0]], right=ps[ix[-1]])
    spread    = _interp(bet) - _interp(leg)
    xs_spread = [datetime.datetime.utcfromtimestamp(t) for t in tg]
    fig.add_trace(go.Scatter(
        x=xs_spread, y=list(spread),
        name="VWAP − legacy",
        mode="lines",
        line=dict(color="#9370db", width=1.5),
        fill="tozeroy", fillcolor="rgba(147,112,219,0.12)",
        hovertemplate="spread: $%{y:,.4f}<extra></extra>",
    ), row=2, col=1)
    fig.add_hline(y=0, line_dash="dash", line_color="#555", row=2, col=1)

fig.update_layout(
    uirevision=address,  # preserves zoom/pan across reruns for the same token
    template="plotly_dark",
    paper_bgcolor="#0e1117",
    plot_bgcolor="#0e1117",
    height=560,
    margin=dict(l=10, r=10, t=60, b=10),
    legend=dict(orientation="h", y=1.02, x=0, yanchor="bottom", font=dict(size=11)),
    hovermode="x unified",
)
fig.update_xaxes(gridcolor="#1e2533", showgrid=True)
fig.update_yaxes(gridcolor="#1e2533", showgrid=True, tickprefix="$", tickformat=",.4f",  row=1, col=1)
fig.update_yaxes(gridcolor="#1e2533", showgrid=True, tickprefix="$", tickformat="+,.4f", row=2, col=1)

if not any_data:
    fig.add_annotation(
        text="Waiting for first data points…",
        xref="paper", yref="paper", x=0.5, y=0.5,
        showarrow=False, font=dict(size=18, color="#9ca3af"),
    )

st.plotly_chart(fig, use_container_width=True, config={
    "scrollZoom": True,
    "displayModeBar": True,
    "modeBarButtonsToRemove": ["lasso2d", "select2d"],
})

st.markdown("### Provider status")

all_live_prices = [
    snap.get(s, {}).get("prices", [None])[-1]
    for s in PROV_ORDER if snap.get(s, {}).get("prices")
]
all_live_prices = [p for p in all_live_prices if p is not None]
median_price    = float(np.median(all_live_prices)) if all_live_prices else None

rows = []
for src in PROV_ORDER:
    if src not in st.session_state.active:
        continue
    cfg = PROVIDERS[src]
    d   = snap.get(src, {})
    ps  = d.get("prices", [])
    ts  = d.get("times",  [])
    err = errs.get(src)

    if ps:
        last_price = ps[-1]
        age        = now - ts[-1]
        price_str  = f"${last_price:,.2f}" if last_price >= 1 else f"${last_price:.6f}"
        age_str    = f"{age:.0f}s"
        stale      = age > 30
        pts        = len(ps)
        dev_str    = (f"{(last_price - median_price) / median_price * 100:+.4f}%"
                      if median_price else "—")
    else:
        price_str, age_str, stale, pts, dev_str = "—", "—", False, 0, "—"

    if err:
        in_backoff = err.backoff_until > now
        badge = {
            "429":   f"⏳ 429 — retry in {max(0, err.backoff_until - now):.0f}s",
            "stall": "⚠ stalled",
            "conn":  "✗ conn error",
            "err":   "✗ error",
            "http":  "✗ HTTP error",
        }.get(err.kind, f"✗ {err.kind}")
        status_str = f"{badge}: {err.msg[:40]}" if in_backoff or not ps else f"⚠ last err: {err.msg[:40]}"
    elif stale:
        status_str = "⚠ stale"
    elif ps:
        status_str = "✓ live"
    else:
        status_str = "⟳ waiting"

    dot_color = (
        "#4ade80" if (ps and not stale and not err) else
        "#fb923c" if (stale or (err and err.kind in ("stall", "conn", "err", "http"))) else
        "#facc15" if err else
        "#6b7280"
    )
    rows.append({
        "dot":    dot_color,
        "label":  cfg["label"],
        "color":  cfg["color"],
        "price":  price_str,
        "dev":    dev_str,
        "age":    age_str,
        "pts":    pts,
        "status": status_str,
    })

if rows:
    cells = ""
    for r in rows:
        dot    = f"<span style='display:inline-block;width:9px;height:9px;border-radius:50%;background:{r['dot']};margin-right:6px;flex-shrink:0'></span>"
        swatch = f"<span style='display:inline-block;width:12px;height:3px;background:{r['color']};border-radius:2px;margin-right:6px;flex-shrink:0'></span>"
        cells += (
            f"<tr style='border-bottom:1px solid #1f2937'>"
            f"<td style='padding:6px 10px;white-space:nowrap'>{dot}{swatch}{r['label']}</td>"
            f"<td style='padding:6px 10px;font-family:monospace;text-align:right;white-space:nowrap'>{r['price']}</td>"
            f"<td style='padding:6px 10px;font-family:monospace;text-align:right;white-space:nowrap;color:#9ca3af'>{r['dev']}</td>"
            f"<td style='padding:6px 10px;text-align:right;white-space:nowrap;color:#9ca3af'>{r['age']}</td>"
            f"<td style='padding:6px 10px;text-align:right;color:#9ca3af'>{r['pts']}</td>"
            f"<td style='padding:6px 10px;word-break:break-word;max-width:340px'>{r['status']}</td>"
            f"</tr>"
        )
    html = (
        "<div style='overflow-x:auto'>"
        "<table style='width:100%;border-collapse:collapse;font-size:13px;background:#111827;"
        "border:1px solid #374151;border-radius:6px;overflow:hidden'>"
        "<thead><tr style='background:#1f2937;color:#9ca3af;font-size:11px;text-transform:uppercase;letter-spacing:.05em'>"
        "<th style='padding:6px 10px;text-align:left'>Provider</th>"
        "<th style='padding:6px 10px;text-align:right'>Latest</th>"
        "<th style='padding:6px 10px;text-align:right'>vs median</th>"
        "<th style='padding:6px 10px;text-align:right'>Age</th>"
        "<th style='padding:6px 10px;text-align:right'>Pts</th>"
        "<th style='padding:6px 10px;text-align:left'>Status / last error</th>"
        "</tr></thead>"
        f"<tbody>{cells}</tbody>"
        "</table></div>"
    )
    st.markdown(html, unsafe_allow_html=True)

if refresh_rate > 0 and st.session_state.status == "running":
    time.sleep(refresh_rate)
    st.rerun()

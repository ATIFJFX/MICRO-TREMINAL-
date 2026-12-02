"""Pulls real data and writes data.json. Sources: CFTC (COT), FRED (rates, US macro), IMF / World Bank (inflation, growth, jobs), Yahoo Finance (prices)."""
import json, os, datetime as dt, urllib.request, urllib.parse
import yfinance as yf

CCY = ["USD", "EUR", "GBP", "JPY", "CHF", "AUD", "CAD", "NZD"]
FACTORS = ["Rates", "Inflation", "Growth", "Jobs", "COT", "Seasonal", "Technical"]
CFTC = {"USD": "098662", "EUR": "099741", "GBP": "096742", "JPY": "097741",
        "CHF": "092741", "AUD": "232741", "CAD": "090741", "NZD": "112741"}
CC2 = {"USD": "US", "EUR": "EZ", "GBP": "GB", "JPY": "JP", "CHF": "CH", "AUD": "AU", "CAD": "CA", "NZD": "NZ"}
RATE_IDS = {c: [f"IR3TIB01{x}M156N", f"IRSTCI01{x}M156N", f"IRSTCB01{x}M156N"] for c, x in CC2.items()}
RATE_IDS["USD"] = ["FEDFUNDS"] + RATE_IDS["USD"]
RATE_IDS["EUR"] = ["ECBDFR"] + RATE_IDS["EUR"]
RATE_IDS["GBP"] = ["IUDSOIA"] + RATE_IDS["GBP"]
IMF_CODE = {"USD": ["USA"], "EUR": ["EURO", "EA"], "GBP": ["GBR"], "JPY": ["JPN"],
            "CHF": ["CHE"], "AUD": ["AUS"], "CAD": ["CAN"], "NZD": ["NZL"]}
IMF_IND = {"Inflation": "PCPIPCH", "Growth": "NGDP_RPCH", "Jobs": "LUR"}
WB_CODE = {"USD": "USA", "EUR": "EMU", "GBP": "GBR", "JPY": "JPN", "CHF": "CHE", "AUD": "AUS", "CAD": "CAN", "NZD": "NZL"}
WB_IND = {"Inflation": "FP.CPI.TOTL.ZG", "Growth": "NY.GDP.MKTP.KD.ZG", "Jobs": "SL.UEM.TOTL.ZS"}
BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
           "Accept": "application/json,text/plain,*/*"}
PAIRS = {"EUR": ("EURUSD=X", 1), "GBP": ("GBPUSD=X", 1), "AUD": ("AUDUSD=X", 1), "NZD": ("NZDUSD=X", 1),
         "JPY": ("USDJPY=X", -1), "CHF": ("USDCHF=X", -1), "CAD": ("USDCAD=X", -1)}
# name: (Yahoo ticker, type, CFTC contract code)
ASSETS = {"XAUUSD (Gold)": ("GC=F", "metal", "088691"), "XAGUSD (Silver)": ("SI=F", "metal", "084691"),
          "SPX500": ("^GSPC", "index", "13874A"), "NAS100": ("^NDX", "index", "209742"),
          "US30": ("^DJI", "index", "124603"), "BTCUSD": ("BTC-USD", "crypto", "133741")}

def get_json(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "confluence-desk/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)

def rank_scores(vals):
    items = sorted((v, k) for k, v in vals.items() if v is not None)
    n = len(items)
    if n < 3:
        return {}
    return {k: round(-2 + 4 * i / (n - 1)) for i, (v, k) in enumerate(items)}

def th(x, c1, c2):
    return 2 if x >= c2 else 1 if x >= c1 else -2 if x <= -c2 else -1 if x <= -c1 else 0

def cot_score(pct):
    return 2 if pct >= 80 else 1 if pct >= 60 else -2 if pct <= 20 else -1 if pct <= 40 else 0

def cot_one(code):
    try:
        q = urllib.parse.urlencode({"cftc_contract_market_code": code,
            "$order": "report_date_as_yyyy_mm_dd DESC", "$limit": "52"})
        rows = get_json("https://publicreporting.cftc.gov/resource/6dca-aqww.json?" + q)
        nets = [int(float(r["noncomm_positions_long_all"])) - int(float(r["noncomm_positions_short_all"])) for r in rows]
        pct = round(100 * sum(1 for x in nets if x <= nets[0]) / len(nets))
        return nets[0], pct, rows[0]["report_date_as_yyyy_mm_dd"][:10]
    except Exception as e:
        print("COT failed", code, e)
        return None

def cot():
    out, scores = {}, {}
    for c, code in CFTC.items():
        r = cot_one(code)
        if r:
            out[c] = {"net": r[0], "pct": r[1], "date": r[2]}
            scores[c] = cot_score(r[1])
    return out, scores

def fred_obs(sid, n):
    """Returns [(date, value), ...] newest first."""
    key = os.environ.get("FRED_API_KEY")
    if not key:
        return []
    try:
        q = urllib.parse.urlencode({"series_id": sid, "api_key": key, "file_type": "json",
                                    "sort_order": "desc", "limit": str(n)})
        obs = get_json("https://api.stlouisfed.org/fred/series/observations?" + q)["observations"]
        return [(o["date"], float(o["value"])) for o in obs if o["value"] != "."]
    except Exception as e:
        print("FRED failed", sid, e)
        return []

def rates():
    """Short-term interest rate per currency. Skips any series whose latest reading is older than 150 days."""
    if not os.environ.get("FRED_API_KEY"):
        print("No FRED_API_KEY: Rates factor skipped")
        return {}, {}, {}
    vals, used, today = {}, {}, dt.date.today()
    for c, ids in RATE_IDS.items():
        for sid in ids:
            o = fred_obs(sid, 6)
            if not o:
                continue
            d, v = o[0]
            if (today - dt.date.fromisoformat(d)).days <= 150:
                vals[c], used[c] = v, f"{sid} ({d})"
                break
            print("Stale series skipped:", sid, d)
    return vals, rank_scores(vals), used

def imf_factor(ind):
    year = str(dt.date.today().year)
    data = get_json(f"https://www.imf.org/external/datamapper/api/v1/{ind}", BROWSER)["values"][ind]
    out = {}
    for c, codes in IMF_CODE.items():
        for code in codes:
            v = data.get(code, {}).get(year)
            if v is not None:
                out[c] = float(v)
                break
    return out

def wb_factor(ind):
    url = f"https://api.worldbank.org/v2/country/{';'.join(WB_CODE.values())}/indicator/{ind}?format=json&mrnev=1&per_page=100"
    rows = get_json(url, BROWSER)[1] or []
    inv = {v: k for k, v in WB_CODE.items()}
    out, years = {}, {}
    for r in rows:
        c = inv.get(r.get("countryiso3code"))
        if c and r.get("value") is not None:
            out[c] = float(r["value"])
            years[c] = r.get("date")
    return out, years

def macro_countries():
    """Inflation, growth, unemployment per currency. IMF first, World Bank if IMF refuses."""
    raw, sfx, used = {}, {}, set()
    for factor in ("Inflation", "Growth", "Jobs"):
        vals = {}
        try:
            vals = imf_factor(IMF_IND[factor])
            if len(vals) >= 3:
                used.add("IMF")
        except Exception as e:
            print("IMF failed", factor, e)
        if len(vals) < 3:
            try:
                vals, years = wb_factor(WB_IND[factor])
                for c, y in years.items():
                    sfx[(factor, c)] = f" ({y})"
                used.add("World Bank")
            except Exception as e:
                print("World Bank failed", factor, e)
                vals = {}
        raw[factor] = vals
    scores = {"Inflation": rank_scores(raw["Inflation"]),
              "Growth": rank_scores(raw["Growth"]),
              "Jobs": rank_scores({c: -v for c, v in raw["Jobs"].items()})}  # lower unemployment = stronger
    if used == {"IMF"}:
        note = f"IMF estimates for {dt.date.today().year} (yearly, updated a few times a year)"
    elif used == {"World Bank"}:
        note = "World Bank yearly figures, newest year available per country (often 1-2 years old, year shown in brackets)"
    elif used:
        note = "IMF and World Bank yearly figures (World Bank values show their year in brackets and can be 1-2 years old)"
    else:
        note = "no data available"
    return raw, scores, note, sfx

def prices():
    tickers = [t for t, _ in PAIRS.values()]
    px = yf.download(tickers, period="11y", interval="1d", auto_adjust=True, progress=False)["Close"].dropna(how="all")
    tech, seas = {"USD": 0.0}, {"USD": 0.0}
    try:
        mon = px.resample("ME").last().pct_change()
    except ValueError:
        mon = px.resample("M").last().pct_change()
    now = px.index[-1]
    for c, (t, sign) in PAIRS.items():
        try:
            s = px[t].dropna()
            tech[c] = sign * ((s.iloc[-1] / s.iloc[-21] - 1) + (s.iloc[-1] / s.iloc[-50:].mean() - 1))
            m = mon[t].dropna()
            m = m[(m.index.month == now.month) & (m.index.year != now.year)]
            seas[c] = sign * float(m.mean())
        except Exception as e:
            print("Price failed", c, e)
            tech[c] = seas[c] = None
    return rank_scores(tech), rank_scores(seas)

def macro_data():
    def vals(sid, n):
        return [v for _, v in fred_obs(sid, n)]
    m = {}
    r = vals("DFII10", 70)
    if len(r) > 20:
        m["real10"] = r[0]; m["real10_chg"] = r[0] - r[min(60, len(r) - 1)]
    y = vals("DGS10", 70)
    if len(y) > 20:
        m["y10"] = y[0]; m["y10_chg"] = y[0] - y[min(60, len(y) - 1)]
    c = vals("CPIAUCSL", 14)
    if len(c) >= 13:
        m["us_cpi_yoy"] = (c[0] / c[12] - 1) * 100
    u = vals("UNRATE", 1)
    if u:
        m["us_unemployment"] = u[0]
    return m

def assets(m):
    tick = [v[0] for v in ASSETS.values()] + ["^VIX", "DX-Y.NYB"]
    px = yf.download(tick, period="11y", interval="1d", auto_adjust=True, progress=False)["Close"]
    try:
        mon = px.resample("ME").last().pct_change()
    except ValueError:
        mon = px.resample("M").last().pct_change()
    now = px.index[-1]
    def chg(t, d=21):
        s = px[t].dropna()
        return float((s.iloc[-1] / s.iloc[-d] - 1) * 100)
    vix, dxy = chg("^VIX"), chg("DX-Y.NYB")
    m["vix"] = float(px["^VIX"].dropna().iloc[-1]); m["dxy"] = float(px["DX-Y.NYB"].dropna().iloc[-1])
    ry, y10 = m.get("real10_chg"), m.get("y10_chg")
    out = {}
    for name, (t, kind, code) in ASSETS.items():
        try:
            s = px[t].dropna()
            c1, c2 = (5, 12) if kind == "crypto" else (1.5, 4)
            m20 = float((s.iloc[-1] / s.iloc[-21] - 1) * 100)
            vs50 = float((s.iloc[-1] / s.iloc[-50:].mean() - 1) * 100)
            F = {"Momentum": {"score": th(m20 + vs50, c1, c2),
                              "note": f"20-day move {m20:+.1f}%, price is {vs50:+.1f}% vs its 50-day average"}}
            mm = mon[t].dropna()
            mm = mm[(mm.index.month == now.month) & (mm.index.year != now.year)]
            sa = float(mm.mean()) * 100
            s1, s2 = (2, 6) if kind == "crypto" else (0.5, 1.5)
            F["Seasonal"] = {"score": th(sa, s1, s2), "note": f"Average {now:%B} return in past years: {sa:+.1f}%"}
            r = cot_one(code)
            if r:
                F["COT (big speculators)"] = {"score": cot_score(r[1]),
                    "note": f"Net position {r[0]:+,}, at the {r[1]}th percentile of the last 52 weeks"}
            if kind == "metal":
                F["Dollar"] = {"score": th(-dxy, 1, 2.5), "note": f"Dollar index 1-month move {dxy:+.1f}% (weaker dollar helps metals)"}
                if ry is not None:
                    F["Real yields"] = {"score": th(-ry, 0.1, 0.3), "note": f"US 10y real yield changed {ry:+.2f} pts in ~3 months (falling helps metals)"}
                F["Fear (VIX)"] = {"score": th(vix, 10, 25), "note": f"VIX 1-month change {vix:+.0f}% (rising fear helps safe havens)"}
            elif kind == "index":
                F["Volatility (VIX)"] = {"score": th(-vix, 10, 25), "note": f"VIX 1-month change {vix:+.0f}% (falling VIX helps stocks)"}
                if y10 is not None:
                    F["Bond yields"] = {"score": th(-y10, 0.15, 0.4), "note": f"US 10y yield changed {y10:+.2f} pts in ~3 months (falling helps stocks)"}
            else:
                F["Volatility (VIX)"] = {"score": th(-vix, 10, 25), "note": f"VIX 1-month change {vix:+.0f}% (risk appetite)"}
                F["Dollar"] = {"score": th(-dxy, 1, 2.5), "note": f"Dollar index 1-month move {dxy:+.1f}%"}
            out[name] = {"type": kind, "factors": F,
                         "total": sum(f["score"] for f in F.values()), "max": 2 * len(F)}
        except Exception as e:
            print("Asset failed", name, e)
    return out

def main():
    cot_data, cot_s = cot()
    rate_vals, rate_s, rate_used = rates()
    mac_raw, mac_s, mac_note, mac_sfx = macro_countries()
    tech_s, seas_s = prices()
    by_factor = {"Rates": rate_s, "Inflation": mac_s["Inflation"], "Growth": mac_s["Growth"],
                 "Jobs": mac_s["Jobs"], "COT": cot_s, "Seasonal": seas_s, "Technical": tech_s}
    live = [f for f in FACTORS if by_factor[f]]
    cur = {}
    for c in CCY:
        sc = {f: by_factor[f].get(c) for f in FACTORS}
        cur[c] = {"scores": sc, "total": sum(v for v in sc.values() if v is not None)}
    fv = {"Rates": {c: f"{v:.2f}%" for c, v in rate_vals.items()},
          "Inflation": {c: f"{v:.1f}%{mac_sfx.get(('Inflation', c), '')}" for c, v in mac_raw["Inflation"].items()},
          "Growth": {c: f"{v:.1f}%{mac_sfx.get(('Growth', c), '')}" for c, v in mac_raw["Growth"].items()},
          "Jobs": {c: f"{v:.1f}% jobless{mac_sfx.get(('Jobs', c), '')}" for c, v in mac_raw["Jobs"].items()}}
    macro, asset_data = macro_data(), {}
    try:
        asset_data = assets(macro)
    except Exception as e:
        print("Assets block failed", e)
    macro = {k: round(v, 2) for k, v in macro.items() if not k.endswith("_chg")}
    json.dump({"updated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
               "factors": FACTORS, "live_factors": live, "currencies": cur, "cot": cot_data,
               "factor_vals": fv, "imf_note": mac_note, "rate_series": rate_used,
               "assets": asset_data, "macro": macro},
              open("data.json", "w"), indent=1)
    print("Wrote data.json, live factors:", live, "assets:", list(asset_data), "| macro source:", mac_note)

if __name__ == "__main__":
    main()

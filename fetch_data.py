"""Pulls real data and writes data.json. Sources: CFTC (COT), FRED (rates, macro), Yahoo Finance (prices)."""
import json, os, datetime as dt, urllib.request, urllib.parse
import yfinance as yf

CCY = ["USD", "EUR", "GBP", "JPY", "CHF", "AUD", "CAD", "NZD"]
FACTORS = ["Rates", "COT", "Seasonal", "Technical"]
CFTC = {"USD": "098662", "EUR": "099741", "GBP": "096742", "JPY": "097741",
        "CHF": "092741", "AUD": "232741", "CAD": "090741", "NZD": "112741"}
FRED = {"USD": "US", "EUR": "EZ", "GBP": "GB", "JPY": "JP", "CHF": "CH", "AUD": "AU", "CAD": "CA", "NZD": "NZ"}
PAIRS = {"EUR": ("EURUSD=X", 1), "GBP": ("GBPUSD=X", 1), "AUD": ("AUDUSD=X", 1), "NZD": ("NZDUSD=X", 1),
         "JPY": ("USDJPY=X", -1), "CHF": ("USDCHF=X", -1), "CAD": ("USDCAD=X", -1)}
# name: (Yahoo ticker, type, CFTC contract code)
ASSETS = {"XAUUSD (Gold)": ("GC=F", "metal", "088691"), "XAGUSD (Silver)": ("SI=F", "metal", "084691"),
          "SPX500": ("^GSPC", "index", "13874A"), "NAS100": ("^NDX", "index", "209742"),
          "US30": ("^DJI", "index", "124603"), "BTCUSD": ("BTC-USD", "crypto", "133741")}

def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "confluence-desk/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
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
    key = os.environ.get("FRED_API_KEY")
    if not key:
        return []
    try:
        q = urllib.parse.urlencode({"series_id": sid, "api_key": key, "file_type": "json",
                                    "sort_order": "desc", "limit": str(n)})
        obs = get_json("https://api.stlouisfed.org/fred/series/observations?" + q)["observations"]
        return [float(o["value"]) for o in obs if o["value"] != "."]
    except Exception as e:
        print("FRED failed", sid, e)
        return []

def rates():
    if not os.environ.get("FRED_API_KEY"):
        print("No FRED_API_KEY: Rates factor skipped")
        return {}, {}
    vals = {}
    for c, cc in FRED.items():
        o = fred_obs(f"IR3TIB01{cc}M156N", 6)
        if o:
            vals[c] = o[0]
    return vals, rank_scores(vals)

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
    m = {}
    r = fred_obs("DFII10", 70)
    if len(r) > 20:
        m["real10"] = r[0]; m["real10_chg"] = r[0] - r[min(60, len(r) - 1)]
    y = fred_obs("DGS10", 70)
    if len(y) > 20:
        m["y10"] = y[0]; m["y10_chg"] = y[0] - y[min(60, len(y) - 1)]
    c = fred_obs("CPIAUCSL", 14)
    if len(c) >= 13:
        m["us_cpi_yoy"] = (c[0] / c[12] - 1) * 100
    u = fred_obs("UNRATE", 1)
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
    rate_vals, rate_s = rates()
    tech_s, seas_s = prices()
    by_factor = {"Rates": rate_s, "COT": cot_s, "Seasonal": seas_s, "Technical": tech_s}
    live = [f for f in FACTORS if by_factor[f]]
    cur = {}
    for c in CCY:
        sc = {f: by_factor[f].get(c) for f in FACTORS}
        cur[c] = {"scores": sc, "total": sum(v for v in sc.values() if v is not None)}
    macro, asset_data = macro_data(), {}
    try:
        asset_data = assets(macro)
    except Exception as e:
        print("Assets block failed", e)
    macro = {k: round(v, 2) for k, v in macro.items() if not k.endswith("_chg")}
    json.dump({"updated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
               "factors": FACTORS, "live_factors": live, "currencies": cur, "cot": cot_data,
               "rates": rate_vals, "assets": asset_data, "macro": macro},
              open("data.json", "w"), indent=1)
    print("Wrote data.json, live factors:", live, "assets:", list(asset_data))

if __name__ == "__main__":
    main()

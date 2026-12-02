"""Pulls real data and writes data.json. Sources: CFTC (COT), FRED (rates), Yahoo Finance (prices)."""
import json, os, datetime as dt, urllib.request, urllib.parse
import yfinance as yf

CCY = ["USD", "EUR", "GBP", "JPY", "CHF", "AUD", "CAD", "NZD"]
FACTORS = ["Rates", "COT", "Seasonal", "Technical"]
CFTC = {"USD": "098662", "EUR": "099741", "GBP": "096742", "JPY": "097741",
        "CHF": "092741", "AUD": "232741", "CAD": "090741", "NZD": "112741"}
FRED = {"USD": "US", "EUR": "EZ", "GBP": "GB", "JPY": "JP", "CHF": "CH", "AUD": "AU", "CAD": "CA", "NZD": "NZ"}
# currency -> (Yahoo ticker, +1 if ticker is CCYUSD, -1 if USDCCY)
PAIRS = {"EUR": ("EURUSD=X", 1), "GBP": ("GBPUSD=X", 1), "AUD": ("AUDUSD=X", 1), "NZD": ("NZDUSD=X", 1),
         "JPY": ("USDJPY=X", -1), "CHF": ("USDCHF=X", -1), "CAD": ("USDCAD=X", -1)}

def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "confluence-desk/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

def rank_scores(vals):
    """Rank currencies against each other and map to -2..+2."""
    items = sorted((v, k) for k, v in vals.items() if v is not None)
    n = len(items)
    if n < 3:
        return {}
    return {k: round(-2 + 4 * i / (n - 1)) for i, (v, k) in enumerate(items)}

def cot():
    out, scores = {}, {}
    for c, code in CFTC.items():
        try:
            q = urllib.parse.urlencode({"cftc_contract_market_code": code,
                "$order": "report_date_as_yyyy_mm_dd DESC", "$limit": "52"})
            rows = get_json("https://publicreporting.cftc.gov/resource/6dca-aqww.json?" + q)
            nets = [int(float(r["noncomm_positions_long_all"])) - int(float(r["noncomm_positions_short_all"])) for r in rows]
            pct = round(100 * sum(1 for x in nets if x <= nets[0]) / len(nets))
            out[c] = {"net": nets[0], "pct": pct, "date": rows[0]["report_date_as_yyyy_mm_dd"][:10]}
            scores[c] = 2 if pct >= 80 else 1 if pct >= 60 else -2 if pct <= 20 else -1 if pct <= 40 else 0
        except Exception as e:
            print("COT failed", c, e)
    return out, scores

def rates():
    key = os.environ.get("FRED_API_KEY")
    if not key:
        print("No FRED_API_KEY: Rates factor skipped")
        return {}, {}
    vals = {}
    for c, cc in FRED.items():
        try:
            q = urllib.parse.urlencode({"series_id": f"IR3TIB01{cc}M156N", "api_key": key,
                "file_type": "json", "sort_order": "desc", "limit": "6"})
            obs = get_json("https://api.stlouisfed.org/fred/series/observations?" + q)["observations"]
            vals[c] = next(float(o["value"]) for o in obs if o["value"] != ".")
        except Exception as e:
            print("FRED failed", c, e)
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
    json.dump({"updated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
               "factors": FACTORS, "live_factors": live, "currencies": cur,
               "cot": cot_data, "rates": rate_vals}, open("data.json", "w"), indent=1)
    print("Wrote data.json, live factors:", live)

if __name__ == "__main__":
    main()

from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path
import requests, pandas as pd, re, unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

BASE = Path(__file__).parent
app = FastAPI(title="IPO GMP Tracker")
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")

ZERODHA_URL = "https://zerodha.com/ipo/"
GMP_URL = "https://ipotick.in/gmp"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; IPO-GMP-Tracker/1.0)"}

def clean(s):
    s = unicodedata.normalize("NFKD", str(s)).lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())

def get_tables(url):
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    try:
        return pd.read_html(r.text)
    except ValueError as e:
        raise ValueError(
            f"No HTML tables found at {url}. "
            f"HTTP status: {r.status_code}. "
            f"Content type: {r.headers.get('Content-Type')}"
        ) from e

def parse_zerodha():
    tables = get_tables(ZERODHA_URL)
    found = []
    for df in tables:
        cols = [clean(c) for c in df.columns]
        if not any("ipo date" in c or "issue date" in c or "date" == c for c in cols):
            continue
        for _, row in df.iterrows():
            vals = {clean(k): str(v) for k, v in row.items()}
            joined = " ".join(vals.values())
            # Zerodha's Live IPO table has issue dates in a range, unlike upcoming/closed sections.
            if not re.search(r"\d{1,2}.*[-–].*\d{1,2}", joined):
                continue
            name = ""
            date_text = ""
            price_text = ""
            for k, v in vals.items():
                if "ipo date" in k or "issue date" in k:
                    date_text = v
                elif "price" in k:
                    price_text = v
                elif not name and ("stock" in k or "name" in k or "company" in k):
                    name = v
            if not name:
                # Fallback: use first non-date/non-price cell.
                for k, v in vals.items():
                    if "date" not in k and "price" not in k and v.lower() != "nan":
                        name = v
                        break
            if name and date_text:
                found.append({"name": name, "date_range": date_text, "price_band": price_text})
    # de-duplicate
    out, seen = [], set()
    for x in found:
        key = clean(x["name"])
        if key and key not in seen:
            seen.add(key); out.append(x)
    return out

def closing_date(date_range):
    # Handles formats such as "11th – 15th Dec 2026" and "15 Dec - 17 Dec".
    s = str(date_range).replace("–", "-").replace("—", "-")
    m = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s*-\s*(\d{1,2})(?:st|nd|rd|th)?\s*([A-Za-z]{3,9})\s*(\d{4})", s)
    if m:
        return datetime.strptime(f"{m.group(2)} {m.group(3)} {m.group(4)}", "%d %b %Y").date().isoformat()
    m = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\s*-\s*(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\s+(\d{4})", s)
    if m:
        return datetime.strptime(f"{m.group(3)} {m.group(4)} {m.group(5)}", "%d %b %Y").date().isoformat()
    m = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s*-\s*(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})", s)
    if m:
        year = datetime.now(ZoneInfo("Asia/Kolkata")).year
        return datetime.strptime(f"{m.group(2)} {m.group(3)} {year}", "%d %b %Y").date().isoformat()
    return None


def parse_gmp():
    r = requests.get(GMP_URL, headers=HEADERS, timeout=20)
    r.raise_for_status()

    soup = BeautifulSoup(r.text, "html.parser")
    rows = []

    for card in soup.select('a[href^="/ipo/"]'):
        # IPO name
        name_el = card.select_one(
            ".flex.min-w-0.flex-col > .truncate"
        )
        if not name_el:
            continue

        name = name_el.get_text(" ", strip=True)

        # Card numeric fields: issue price, GMP, GMP percentage
        nums = card.select("span.num")
        if len(nums) < 3:
            continue

        def number(value):
            match = re.search(r"-?\s*₹?\s*([\d,.]+)", value)
            return float(match.group(1).replace(",", "")) if match else None

        issue_price = number(nums[0].get_text(strip=True))
        gmp = number(nums[1].get_text(strip=True))

        pct_match = re.search(
            r"[+-]?\s*([\d.]+)\s*%",
            nums[2].get_text(strip=True)
        )
        gmp_pct = (
            float(pct_match.group(1))
            if pct_match else None
        )

        if issue_price is None or gmp is None:
            continue

        rows.append({
            "name": name,
            "gmp": gmp,
            "issue_price": issue_price,
            "gmp_pct": gmp_pct,
            "gmp_status": "",
            "gmp_updated": ""
        })

    if not rows:
        raise ValueError("IPOtick cards found, but no valid GMP data extracted")

    return rows

@app.get("/")
def home():
    return FileResponse(BASE / "static" / "index.html")

@app.get("/api/ipos")
def ipos():
    try:
        live = parse_zerodha()
        gmp_rows = parse_gmp()
        result = []
        for ipo in live:
            end = closing_date(ipo["date_range"])
            name_key = clean(ipo["name"])
            match = None
            # Name matching: exact normalized match first, then containment.
            for g in gmp_rows:
                gkey = clean(g["name"])
                if name_key == gkey or name_key in gkey or gkey in name_key:
                    match = g; break
            result.append({
                **ipo,
                "closing_date": end,
                "gmp": match["gmp"] if match else None,
                "issue_price": match["issue_price"] if match else None,
                "gmp_updated": match["gmp_updated"] if match else None,
                "gmp_source": GMP_URL if match else None,
                "zerodha_url": ZERODHA_URL
            })
        return {
            "updated_at": datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(),
            "source": ZERODHA_URL,
            "gmp_source": GMP_URL,
            "ipos": result
        }
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Could not refresh IPO sources: {e}")

@app.get("/api/health")
def health():
    return {"status": "ok"}

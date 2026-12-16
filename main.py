from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from urllib.parse import urljoin
import requests
import re
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

BASE = Path(__file__).parent
app = FastAPI(title="IPO GMP Tracker")
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")

ZERODHA_URL = "https://zerodha.com/ipo/"
GMP_URL = "https://ipotick.in/gmp"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
}


def clean(value):
    value = unicodedata.normalize("NFKD", str(value)).lower()
    value = re.sub(r"[^a-z0-9]+", " ", value)
    value = " ".join(value.split())

    # Longest suffixes first, so "private limited" is removed as one suffix.
    for suffix in (
        " private limited",
        " pvt limited",
        " pvt ltd",
        " limited",
        " ltd",
        " private",
        " pvt",
        " inc",
    ):
        if value.endswith(suffix):
            value = value[:-len(suffix)].strip()
            break

    return value


def normalize_source_text(value):
    """Normalize unusual spaces and dash characters from scraped HTML."""
    value = unicodedata.normalize("NFKC", str(value or ""))
    value = value.replace("\u00a0", " ").replace("\u2009", " ").replace("\u202f", " ")
    value = re.sub(r"[\u2010-\u2015\u2212]", "-", value)
    return re.sub(r"\s+", " ", value).strip()


def extract_ipo_date_range(text):
    """Extract IPO bidding dates, not the listing date elsewhere in the row."""
    text = normalize_source_text(text)
    patterns = [
        r"\b(\d{1,2})(?:st|nd|rd|th)?\s*-\s*(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\s+(\d{4})\b",
        r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\s*-\s*(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\s+(\d{4})\b",
        r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\s+(\d{4})\s*-\s*(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\s+(\d{4})\b",
    ]
    for i, pattern in enumerate(patterns):
        match = re.search(pattern, text, re.IGNORECASE)
        if not match:
            continue
        if i == 0:
            return f"{match.group(1)} - {match.group(2)} {match.group(3)} {match.group(4)}"
        if i == 1:
            return f"{match.group(1)} {match.group(2)} - {match.group(3)} {match.group(4)} {match.group(5)}"
        return match.group(0)
    return None


def extract_price_band(text):
    match = re.search(
        r"₹\s*([\d,]+(?:\.\d+)?)"
        r"(?:\s*[-–—]\s*₹?\s*([\d,]+(?:\.\d+)?))?",
        str(text)
    )
    if not match:
        return None, None

    first = float(match.group(1).replace(",", ""))
    upper = (
        float(match.group(2).replace(",", ""))
        if match.group(2)
        else first
    )
    return match.group(0).strip(), upper


def parse_zerodha():
    response = requests.get(ZERODHA_URL, headers=HEADERS, timeout=25)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    table_rows = soup.select("tr")
    if not table_rows:
        raise ValueError(
            "Zerodha returned no table rows. "
            f"HTTP {response.status_code}; content type: {response.headers.get('Content-Type')}"
        )

    found = []
    diagnostics = []
    for row in table_rows:
        row_text = normalize_source_text(row.get_text(" ", strip=True))
        if not row_text:
            continue

        # Zerodha row text is typically: TICKER CATEGORY COMPANY IPO-DATES LISTING-DATE PRICE.
        # Extract the company name from the category-to-ISO-date section rather than
        # relying on which cell/link happens to contain the company label.
        company_match = re.search(
            r"\b(?:Mainboard|SME|SSE)\b\s*(.*?)\s+\d{4}-\d{2}-\d{2}\b",
            row_text,
            re.IGNORECASE,
        )
        # Some SSE rows omit the ISO listing-date field, so anchor the name
        # to the first written IPO date instead.
        if not company_match:
            company_match = re.search(
                r"\b(?:Mainboard|SME|SSE)\b\s*(.*?)\s+"
                r"\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\s+\d{4}\b",
                row_text,
                re.IGNORECASE,
            )
        if not company_match:
            if len(diagnostics) < 8 and re.search(r"\b(?:Mainboard|SME|SSE)\b", row_text, re.I):
                diagnostics.append(row_text[:250])
            continue

        name = company_match.group(1).strip(" -|:")
        date_range = extract_ipo_date_range(row_text)
        price_band, upper_price = extract_price_band(row_text)
        if not name or not date_range or not price_band or upper_price is None:
            if len(diagnostics) < 8:
                diagnostics.append(row_text[:250])
            continue

        link = row.find("a", href=True)
        detail_url = urljoin(ZERODHA_URL, link["href"]) if link else ZERODHA_URL
        found.append({
            "name": name,
            "date_range": date_range,
            "price_band": price_band,
            "upper_price": upper_price,
            "zerodha_url": detail_url,
        })

    if not found:
        preview = " | ".join(diagnostics) if diagnostics else "No matching IPO rows found"
        raise ValueError(
            "Zerodha rows were found, but the company/date/price fields could not be parsed. "
            f"Row preview: {preview}"
        )

    unique = {}
    for item in found:
        unique[clean(item["name"])] = item
    return list(unique.values())


def closing_date(date_range):
    if not date_range:
        return None

    text = str(date_range).replace("–", "-").replace("—", "-")

    # Range with month repeated: 16 Dec 2026 - 12 Mar 2027
    match = re.search(
        r"(\d{1,2})(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\s+\d{4}\s*-\s*"
        r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\s+(\d{4})",
        text,
        re.IGNORECASE
    )
    if match:
        return datetime.strptime(
            f"{match.group(2)} {match.group(3)} {match.group(4)}",
            "%d %b %Y"
        ).date().isoformat()

    # Range with month/year at the end: 15th - 17th Dec 2026
    match = re.search(
        r"(\d{1,2})(?:st|nd|rd|th)?\s*-\s*"
        r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\s+(\d{4})",
        text,
        re.IGNORECASE
    )
    if match:
        return datetime.strptime(
            f"{match.group(2)} {match.group(3)} {match.group(4)}",
            "%d %b %Y"
        ).date().isoformat()

    # Range with both months: 15 Dec - 17 Dec 2026
    match = re.search(
        r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\s*-\s*"
        r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\s+(\d{4})",
        text,
        re.IGNORECASE
    )
    if match:
        return datetime.strptime(
            f"{match.group(3)} {match.group(4)} {match.group(5)}",
            "%d %b %Y"
        ).date().isoformat()

    return None


def parse_number(text):
    match = re.search(r"-?\s*₹?\s*([\d,]+(?:\.\d+)?)", str(text))
    return (
        float(match.group(1).replace(",", ""))
        if match else None
    )


def parse_gmp():
    response = requests.get(GMP_URL, headers=HEADERS, timeout=25)
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    rows = []
    seen = set()

    # IPOtick's compact IPO cards contain exactly three numeric spans:
    # upper price, GMP amount, and GMP percentage.
    for card in soup.select('a[href^="/ipo/"]'):
        name_el = card.select_one(
            ".flex.min-w-0.flex-col > .truncate"
        )
        if not name_el:
            continue

        name = name_el.get_text(" ", strip=True)
        href = card.get("href")
        nums = card.select("span.num")

        # Avoid accidentally reading a different desktop/table layout.
        if len(nums) != 3:
            continue

        values = [item.get_text(" ", strip=True) for item in nums]
        issue_price = parse_number(values[0])
        gmp = parse_number(values[1])
        pct_match = re.search(
            r"([+-]?\d+(?:\.\d+)?)\s*%", values[2]
        )

        if issue_price is None or gmp is None or not pct_match:
            continue

        gmp_pct = float(pct_match.group(1))
        key = clean(name)
        if not key or key in seen:
            continue
        seen.add(key)

        rows.append({
            "name": name,
            "issue_price": issue_price,
            "gmp": gmp,
            "gmp_pct": gmp_pct,
            "detail_url": urljoin(GMP_URL, href),
            "gmp_updated": None,
        })

    if not rows:
        raise ValueError(
            "IPOtick responded, but no valid three-value GMP cards were found"
        )

    return rows


def fetch_lot_size(detail_url):
    """Read the one-lot share quantity from the IPOtick detail page."""
    if not detail_url:
        return None

    try:
        response = requests.get(
            detail_url, headers=HEADERS, timeout=20
        )
        response.raise_for_status()
        page_text = BeautifulSoup(
            response.text, "html.parser"
        ).get_text(" ", strip=True)

        match = re.search(
            r"Lot\s+size\s*([\d,]+)\s*shares",
            page_text,
            re.IGNORECASE
        )
        if match:
            return int(match.group(1).replace(",", ""))

        return None
    except requests.RequestException:
        # A missing lot size must not prevent the other IPO data from loading.
        return None


@app.get("/")
def home():
    return FileResponse(BASE / "static" / "index.html")


@app.get("/api/ipos")
def ipos():
    try:
        live = parse_zerodha()
        gmp_rows = parse_gmp()

        gmp_lookup = {
            clean(item["name"]): item
            for item in gmp_rows
            if item.get("name")
        }

        result = []
        for ipo in live:
            name_key = clean(ipo["name"])
            match = gmp_lookup.get(name_key)

            lot_size = (
                fetch_lot_size(match.get("detail_url"))
                if match else None
            )
            upper_price = ipo.get("upper_price")
            amount_payable = (
                round(lot_size * upper_price, 2)
                if lot_size is not None and upper_price is not None
                else None
            )

            result.append({
                **ipo,
                "closing_date": closing_date(ipo.get("date_range")),
                "lot_size": lot_size,
                "amount_payable_1_lot": amount_payable,
                "gmp": match.get("gmp") if match else None,
                "gmp_pct": match.get("gmp_pct") if match else None,
                "issue_price": match.get("issue_price") if match else None,
                "gmp_updated": match.get("gmp_updated") if match else None,
                "gmp_source": GMP_URL if match else None,
            })

        # Highest GMP percentage first; IPOs without a GMP quote go last.
        result.sort(
            key=lambda item: (
                item["gmp_pct"] is not None,
                item["gmp_pct"] if item["gmp_pct"] is not None else -1
            ),
            reverse=True
        )

        return {
            "updated_at": datetime.now(
                ZoneInfo("Asia/Kolkata")
            ).isoformat(),
            "source": ZERODHA_URL,
            "gmp_source": GMP_URL,
            "ipos": result,
        }

    except Exception as error:
        raise HTTPException(
            status_code=502,
            detail=f"Could not refresh IPO sources: {error}"
        )


@app.get("/api/health")
def health():
    return {"status": "ok"}

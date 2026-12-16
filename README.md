# IPO GMP Tracker (iPhone-friendly web app)

## What it does
- Refresh button fetches Zerodha's public IPO page and keeps the Live IPO section.
- Reads the closing date from the IPO date range.
- Joins GMP data from IPOtick by IPO/company name.
- Shows GMP, indicative GMP percentage, closing date, days remaining and last available GMP update.
- No Zerodha login, password, API key or trading permission is used.
- Optional browser notifications when GMP changes by a user-selected threshold between manual refreshes.

## Important limitations
This is an MVP scraper, not an official Zerodha integration. Zerodha's public IPO page is not the same as the authenticated Kite mobile screen and does not expose a documented public API for the user's exact `Apply` button state. The app treats Zerodha's public **Live IPOs** section as the equivalent filter. Verify the `Apply` state inside Kite before placing an application.

The source websites can change their HTML, block automated requests, or change their terms. If that happens, the parsers in `main.py` may need updating. GMP is unofficial, unverified and not a reliable prediction of listing price. GMP values may be absent when a matching quote is unavailable.

## Run locally
Requires Python 3.10+.

```bash
python -m venv .venv
# macOS/Linux:
source .venv/bin/activate
# Windows:
.venv\Scripts\activate

pip install -r requirements.txt
uvicorn main:app --reload
```
Open http://127.0.0.1:8000

## Put it on your iPhone
1. Deploy this folder as a web service on Render using the included `render.yaml` (or another Python host).
2. Open the deployed HTTPS URL in Safari on iPhone.
3. Tap Share -> Add to Home Screen.
4. Launch it from the new home-screen icon and tap **Check latest IPOs**.

A hosted backend is required because iPhone Safari cannot reliably scrape third-party sites directly (CORS and anti-bot restrictions).

## GMP notifications
Enable notifications in the app and choose a ₹ threshold. The app compares each refresh with the previous refresh and alerts when the absolute change meets the threshold. This first version checks changes only while the app is open and being refreshed; it does not send background/push notifications when closed. iOS notification behavior depends on the installed Home Screen web app and iOS version.

## Sources
- Zerodha public IPO listing: https://zerodha.com/ipo/
- GMP source: https://ipotick.in/gmp

This project is informational only; it does not apply for IPOs or execute trades.

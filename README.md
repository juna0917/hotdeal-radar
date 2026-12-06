# Hotdeal Radar

An unattended pipeline that finds real price drops on everyday goods in Korean deal communities,
checks them, draws a card image, and publishes a post to Threads through the official API.
It runs every 20 minutes on a home Mac via `launchd`, with no human in the loop.

<img src="docs/sample-card.jpg" width="360" alt="Generated deal card">

## What it does

1. **Collect**: reads the public deal feed from Algumon (a Korean deal aggregator), Coupang deals only.
2. **Filter**: keeps groceries and household goods, drops weak deals (likes vs. discount score, minimum price, quiet hours).
3. **Understand the product**: parses quantity and volume out of messy titles (`1L, 12개입`, `500ml x 24`, `3kg 2개`)
   and computes the unit price, so a "deal" is compared per litre or per piece, not by sticker price.
4. **De-duplicate**: detects the same product posted again under a different title and only re-posts when the price actually dropped.
5. **Render**: draws a 1080×1350 card with Pillow (photo layout when a usable product photo is found, text layout otherwise).
6. **Publish**: posts to Threads (official Graph API, long-lived token kept in the macOS Keychain),
   with daily limits, minimum spacing, stale-draft rejection and retry on transient API errors.
7. **Affiliate link (optional)**: a local job queue (`127.0.0.1`, token-authenticated) hands the product URL
   to a small Chrome extension that creates the short link in the user's own logged-in session, and the link goes in the first reply
   with the required disclosure text.

```mermaid
flowchart LR
    A[Algumon deal feed] --> B[radar.py<br/>category + score filter]
    B --> C[units.py<br/>quantity / unit price]
    C --> D[dedupe + price-drop check<br/>SQLite]
    D --> E[product_image.py<br/>photo lookup]
    E --> F[card.py<br/>1080x1350 card]
    F --> G[threads.py<br/>Threads API post]
    G --> H[first reply<br/>link + disclosure]
    H -. short link job .-> I[coupang_link_bridge.py<br/>local queue]
    I <-. long poll .-> J[Chrome extension]
    F --> K[Discord preview<br/>optional]
```

## Files

| File | Role |
|---|---|
| `radar.py` | entry point: fetch, filter, score, build drafts, schedule loop |
| `units.py` | quantity / volume parser, unit price, same-item matching |
| `product_image.py` | picks a product photo that matches the title |
| `card.py` | card renderer |
| `threads.py` | Threads OAuth login, token refresh, posting, rate limits |
| `credential_store.py` | macOS Keychain storage through `Security.framework` (no secrets on disk) |
| `partners.py` | product URL resolution and first-reply text |
| `coupang_link_bridge.py` + `extension/` | local job queue and the Chrome extension that answers it |
| `selftest.py`, `selftest_threads.py` | offline self-checks, no network |

## Run

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env

# offline self-checks
.venv/bin/python selftest.py
.venv/bin/python selftest_threads.py

# one pass without posting anything (drafts go to output/_dryrun/)
.venv/bin/python radar.py --once --dry-run --limit 3
```

To publish for real, create a Meta app with the Threads API, put its `app_id` and `app_secret`
in `~/.config/hotdeal-radar/app.json`, run `radar.py --login-threads`, set `ENABLE_THREADS_POST=true`,
and load the `launchd/` template.

## Notes

- macOS only (Keychain, `launchd`, system Korean font). Code comments are in Korean.
- No secrets in the repository: tokens live in the Keychain, everything else in `.env`.
- Uses only public pages and the official Threads API. The affiliate link step runs in the user's own browser session.

# Smart Reselling Tracker

A phone-first web app for tracking second-hand stock from purchase to sale. I built it for my own reselling business, where stock moves through a lot of small steps: bought, waiting for the seller to post, in transit, waiting in a parcel locker, arrived, listed, sold and posted to the buyer. Before this, those steps lived in a spreadsheet and a pile of emails.

The app runs locally, stores everything in one JSON file, and needs no API keys or third-party services.

## What it does

- **Stock stages.** Every item gets a SKU (`RT-0001` upwards) and moves through a fixed set of stages: bought, awaiting dispatch, in transit, ready to collect, collected, to list, listed, sold, posted, completed, cancelled.
- **To-do lists.** A to-do view groups the work that needs doing: parcels ready to collect (grouped by locker, with the collection code shown large and tap-to-copy), sellers who haven't posted after 3 days, parcels arriving soon, items to list, sold items to post, and listings older than 14 days that may need a price drop.
- **Email events API.** `POST /api/tracker/event` accepts events such as `shipped`, `ready_to_collect`, `collected`, `listed`, `sold` and `posted`, and matches them to an item by SKU, listing ID or an exact title. An included helper (`email_check.py`) classifies Vinted, InPost and eBay shipping and listing emails and only matches when exactly one item fits, so it never guesses.
- **Notes parsing.** Free-text shipping notes such as "Shipped 02/12, est. delivery 04–06/12" are parsed into stages and dates.
- **PIN lock.** Optional PIN protection with salted PBKDF2 hashes, HMAC-signed session cookies and login throttling. Requests from outside the machine are never treated as local.
- **Shoe pricer.** A Pricer tab looks up eBay UK sold comparables for a model and size and gives list, target and minimum-accept prices, plus accept / counter / decline advice on buyer offers.
- **Installable PWA.** The front end is plain HTML, CSS and JavaScript and can be installed on a phone home screen.

## Architecture

```
Browser (PWA)  ──HTTP/JSON──▶  dashboard.py  (stdlib ThreadingHTTPServer)
                                  ├── tracker.py        stock store, stages, to-do lists, events
                                  ├── app_auth.py       PIN hashing and signed sessions
                                  ├── pricer/           sold comps, pricing and offer advice
                                  ├── changelog.py      update history for the Settings tab
                                  └── data/tracker.json single JSON store (created on first run)
email_check.py ── classifies emails ──▶ POST /api/tracker/event
```

**Tech stack:** Python 3 (standard library only: `http.server`, `json`, `hmac`, `hashlib`), vanilla JavaScript, HTML and CSS, JSON file storage.

## Project layout

| Path | Purpose |
| --- | --- |
| `dashboard.py` | Web server, API routes and static file serving |
| `tracker.py` | Inventory store, stage logic, to-do grouping and event handling |
| `app_auth.py` | PIN setup, verification and session cookies |
| `email_check.py` | Classifies shipping/listing emails and matches them to items |
| `find_cards.py` | Parses finder cards so bought items can be added with one tap |
| `pricer/` | Sold-comparable pricing and offer advice |
| `web/` | Front end (HTML, CSS, JavaScript, PWA manifest, service worker) |
| `sample-data/` | Made-up sample stock so you can try the app |
| `docs/` | API reference for the tracker, email check and pricer |
| `tests/` | Unit tests |

## Run it locally

Requires Python 3.9 or newer. There are no packages to install to run the app.

```bash
git clone https://github.com/Theskyguard4/smart-reselling-tracker.git
cd smart-reselling-tracker

# Optional: load the sample stock
mkdir -p data
cp sample-data/tracker.sample.json data/tracker.json

python3 dashboard.py
```

Then open <http://127.0.0.1:8765>. On first use you can set a PIN from the Settings tab, which is worth doing before making the app reachable from other devices.

To change the host or port, see `.env.example`.

### Tests

```bash
python3 -m pip install -r requirements.txt
python3 -m pytest -q tests
```

## About this repository

This is a cleaned portfolio copy of the tracker part of a larger personal reselling app. The stock-sourcing "finder", the Discord bot and the optional phone-link tunnel are not included here. Real stock data, credentials and personal details have been removed, and the sample data is fictional.

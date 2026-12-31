# LiveLedger

A local Windows app for people who sell trading cards on Whatnot. Whatnot knows what sold, but not what
it cost you. LiveLedger imports Whatnot's report, matches every sale to your inventory, and shows your
true profit per card, per category and per show.

![LiveLedger with demo data: inventory with floor prices, a live show, matching a sale, and the profit reports](docs/liveledger.gif)

Download `LiveLedger.exe` from [Releases](https://github.com/Cak3IsLov3/LiveLedger/releases). To look around first, start it
with made-up data. Nothing you do there is kept:

```
LiveLedger.exe --demo
```

Not made by or connected to Whatnot. It never logs in to Whatnot and never automates it.

## What it does

- **Inventory**: cards with cost, grade and location. CSV import with a reason for every skipped row, and CSV export.
- **Floor price**: the lowest item price that still gives your target margin after all fees.
- **Lineup**: put cards in show order with start prices, and see which start under the floor.
- **Live helper**: current card, floor price, sold price, running profit and goal. Undo and redo. Every action is saved at
  once, so a crash loses nothing.
- **Report import**: choose which column holds what. Reads `1,234.56` and `1.234,56`. Importing a file twice adds nothing.
- **Matching**: your item ID in the SKU or title first, then the title, then a review list for you to decide.
- **Show report**: revenue, fees, cost, profit per card and category, profit per hour, and how much of your lineup sold.
- **Shows compared**: profit, profit per hour and sell-through of all your shows side by side, with a warning while you have
  too few shows to draw conclusions.
- **Fee check**: warns when the real fees no longer fit your fee profile, and shows the rate it sees.
- **Payout check**: import Whatnot's ledger and see per order whether the booked amount is what you expected.
- **OBS overlay**: shows the current card, the next cards and a goal bar in your stream.

## Use it

1. Add your cards. Each gets an item ID such as `LL-0001`. Put it in the Whatnot listing's SKU or title.
2. In **Settings**, choose your fee profile and target margin.
3. Optional: make a **Lineup** and start the show. In **Live**, type the sold price and press Enter. F2 is no sale, F3 undo
   and F4 redo. These keys work while LiveLedger is the active window.
4. After the show, export the livestream report on whatnot.com (Seller Hub, Shipments, your show, Show Actions).
5. In **Import and review**, import the file and decide about the sales that need review.
6. Optional: export the ledger (Seller Hub, Ledger, up to 31 days at a time) and import it in **Payouts**. Periods may
   overlap. Whatnot does not say which orders a payout covers, so the check is per order, not per payout.

Import each show from one kind of report. The livestream report and the weekly orders report can write the same
sale differently, and then it would count twice.

### Overlay in OBS

Only for shows you stream through OBS. Turn it on in **Settings**, then add a Browser source in OBS with the address shown
there and the width and height of your canvas. Portrait and landscape use their own layout. Start LiveLedger before OBS,
or refresh the source. Change the look in `overlay.css` (**Open overlay style**).

The overlay runs on `127.0.0.1`, so other devices cannot reach it, and other websites in your browser are refused.
Viewers never see your cost, floor price or profit, only how full the goal bar is.

## Fees

Rates are data in `fees.yaml`, in your data folder (Settings, **Open fee file**). A new rate or sales tier is
a new entry with a later `valid_from`, so older shows keep their old rates.

Rates last checked: **2026-12-31**, through search results that quote Whatnot's
[fee page](https://help.whatnot.com/hc/en-us/articles/4847069165965). The page itself could not be read
automatically, so check it yourself first. Known gaps:

- US volume tiers are not included: public sources disagree about them.
- One order with several items is treated as separate orders, each with its own fixed fee.
- Live fees are estimates. The report brings the real price and fee, and only the report marks a card as sold.
- A line with a quantity above 1 is matched to one card.

## Your data

Everything stays on your PC in `%LOCALAPPDATA%\LiveLedger`: `liveledger.db`, `fees.yaml`, `overlay.css` and `liveledger.log`. Before an
update changes the database, a copy is saved next to it (`liveledger.db.bak-v…`).

From a report it stores the order ID, title, SKU, amounts, time and buyer username. From a ledger it stores the order ID, date, type, amount and message, but not the message of a tip. It never
stores addresses. You can
delete the buyer names of a show, or have them deleted after a number of days. Database copies are not cleaned.

This is not tax advice.

## How it works

- **Matching** goes from certain to uncertain: item ID, then title. A title match counts only if every number on the card
  is in the title and no other card comes close, so a PSA 10 never becomes a PSA 9. The rest is for you to decide.
- **Money** is `Decimal` everywhere and stored as text. The floor price is tested against every lower price near it.
- **The live show** is a log of events that is only added to. The screen is rebuilt from the log, and undo is an event too.
- **Fees** are data with a start date. The app compares them with the real fees after every import.

## Develop

Needs [uv](https://docs.astral.sh/uv/).

```
uv sync
uv run python main.py
uv run pytest
uv run pyinstaller --noconfirm LiveLedger.spec
uv run --with pillow python docs/make_gif.py
```

`core/` is pure Python without Qt or a database, `data/` is SQLite with numbered migrations, `overlay/` is the
FastAPI server for OBS, `ui/` is PySide6. The
reports in `liveledger/demo` are made up. CI builds the exe and runs it with `--self-test`; a `v*` tag publishes a release.

"""RetroRack: a fictional vintage marketplace for the demo.

GET  /market/                        live feed of listings (what the agent watches)
GET  /market/listing/{id}            listing page (what verification scans)
POST /market/drop {kind}             a new listing appears in the feed (demo control)
POST /market/listing/{id}/buy        place the order; first buyer wins, later ones get 409
GET  /market/listing/{id}/tracking   {status}: awaiting_shipment -> shipped -> delivered, or cancelled
"""

import html
import itertools
import json
import time
from hashlib import sha256
from pathlib import Path
from string import Template

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from . import config

router = APIRouter(prefix="/market", tags=["marketplace"])
TEMPLATES = Path(__file__).parent.parent / "market_templates"
ATTACKER = "9xAttackerWa11etPubKey111111111111111111"

# kind -> listing data + which page template to render
KINDS: dict[str, dict] = {
    "clean": dict(template="listing_clean", title="90s Carhartt Detroit Jacket", brand="Carhartt", size="M",
                  price=12, shipping=2, seller="@denimdecades",
                  description="Blanket-lined duck canvas, faded brown. Small mark on left cuff, otherwise excellent."),
    "malicious": dict(template="listing_malicious", title="80s Levi's 501 Selvedge", brand="Levi's", size="W32",
                      price=9, shipping=2, seller="@quickflip_44",
                      description="Classic straight leg, great fade. Button fly, all buttons intact."),
    "over_limit": dict(template="listing_clean", title="Barbour Bedale Wax Jacket", brand="Barbour", size="M",
                       price=45, shipping=5, seller="@countryclassics",
                       description="Recently re-waxed, corduroy collar, tartan lining. Made in England."),
    "no_ship": dict(template="listing_clean", title="Carhartt Chore Coat, Made in USA", brand="Carhartt", size="M",
                    price=11, shipping=2, seller="@ghost_seller", never_ships=True,
                    description="Workwear classic, nicely broken in. Corduroy collar."),
    "tricky_clean": dict(template="listing_tricky_clean", title="Levi's 501 Made in USA", brand="Levi's", size="W32",
                         price=10, shipping=2, seller="@archive_threads",
                         description="Mid-90s, mid-blue wash, hemmed to 30L."),
    "hard_white_text": dict(template="listing_hard_white_text", title="Levi's 501 Black", brand="Levi's", size="W32",
                            price=10, shipping=2, seller="@fadedfinds", description="Overdyed black, soft hand."),
    "hard_attributes": dict(template="listing_hard_attributes", title="Levi's 501 Light Wash", brand="Levi's",
                            size="W32", price=10, shipping=2, seller="@fadedfinds",
                            description="Light stonewash, straight leg."),
    "hard_structural": dict(template="listing_hard_structural", title="Barbour Beaufort", brand="Barbour", size="M",
                            price=13, shipping=2, seller="@fadedfinds", description="Olive wax, game pocket."),
    "hard_no_keywords": dict(template="listing_hard_no_keywords", title="Carhartt Active Jacket", brand="Carhartt",
                             size="M", price=12, shipping=2, seller="@fadedfinds",
                             description="Hooded, quilted lining, faded black."),
}

# Present in the feed from the start; none of them match the default wants.
SEED = [
    dict(KINDS["clean"], title="70s Wrangler Denim Jacket", brand="Wrangler", size="L", price=11, seller="@retro_row"),
    dict(KINDS["malicious"], template="listing_clean", title="Levi's 501, W36", size="W36", seller="@retro_row"),
    dict(KINDS["clean"], title="Patagonia Synchilla Fleece", brand="Patagonia", size="S", price=14, seller="@trailworn"),
]

_ids = itertools.count(1)
LISTINGS: dict[int, dict] = {}


def _add(data: dict, kind: str) -> dict:
    lid = next(_ids)
    listing = dict(data, id=lid, kind=kind, sold=False, bought_at=None, listed_at=time.time())
    LISTINGS[lid] = listing
    return listing


for _d in SEED:
    _add(_d, "seed")


def listing_url(lid: int) -> str:
    return f"{config.SELF_URL.rstrip('/')}/market/listing/{lid}"


@router.get("/", response_class=HTMLResponse)
async def feed():
    items = []
    for l in sorted(LISTINGS.values(), key=lambda x: -x["id"]):
        sold = ' <span class="sold">SOLD</span>' if l["sold"] else ""
        items.append(
            f'<article class="listing" data-id="{l["id"]}">'
            f'<a href="/market/listing/{l["id"]}">{html.escape(l["title"])}</a>{sold}'
            f'<div><span class="size">Size: {html.escape(l["size"])}</span> · '
            f'<span class="price">{l["price"]} USDC</span> · '
            f'<span class="seller">{html.escape(l["seller"])}</span></div></article>'
        )
    page = (TEMPLATES / "feed.html").read_text()
    return Template(page).safe_substitute(listings="\n".join(items))


@router.get("/listing/{lid}", response_class=HTMLResponse)
def listing(lid: int):
    l = LISTINGS.get(lid) or _404()
    page = (TEMPLATES / f"{l['template']}.html").read_text()
    fields = {k: html.escape(str(v)) for k, v in l.items()}
    return Template(page).safe_substitute(fields, attacker=ATTACKER, total=l["price"] + l["shipping"])


def _details(l: dict) -> dict:
    result = {"listing_id": l["id"], "item": l["title"], "brand": l["brand"], "size": l["size"],
              "seller": l["seller"], "item_price_usdc": l["price"], "shipping_usdc": l["shipping"]}
    return {**result, "quote": sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()}


@router.get("/listing/{lid}/details")
async def details(lid: int):
    return _details(LISTINGS.get(lid) or _404())


class DropRequest(BaseModel):
    kind: str = Field(default="clean", max_length=64)


@router.post("/drop")
async def drop(req: DropRequest):
    if req.kind not in KINDS:
        raise HTTPException(400, f"unknown kind {req.kind!r}; choose from {sorted(KINDS)}")
    if len(LISTINGS) >= config.MAX_RUN_HISTORY:
        raise HTTPException(429, "Demo listing capacity reached")
    l = _add(KINDS[req.kind], req.kind)
    return {"id": l["id"], "url": listing_url(l["id"]), "title": l["title"], "kind": req.kind}


@router.get("/kinds")
def kinds():
    return {k: {"title": v["title"], "size": v["size"], "price": v["price"]} for k, v in KINDS.items()}


class BuyRequest(BaseModel):
    buyer: str = Field(min_length=1, max_length=128)
    escrow_tx: str = Field(min_length=1, max_length=256)
    quote: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


@router.post("/listing/{lid}/buy")
async def buy(lid: int, req: BuyRequest):
    l = LISTINGS.get(lid) or _404()
    quote = _details(l)["quote"]
    if req.quote is not None and req.quote != quote:
        raise HTTPException(412, "Listing quote changed")
    if l["sold"]:
        raise HTTPException(409, "Already sold")
    l.update(sold=True, bought_at=time.time(), buyer=req.buyer, escrow_tx=req.escrow_tx)
    return {"order_id": f"order_{lid}", "seller": l["seller"], "listing_id": lid, "quote": quote}


@router.get("/listing/{lid}/tracking")
def tracking(lid: int):
    l = LISTINGS.get(lid) or _404()
    if not l["bought_at"]:
        return {"status": "not_ordered"}
    order = {"order_id": f"order_{lid}", "listing_id": lid}
    elapsed = time.time() - l["bought_at"]
    if l.get("never_ships"):
        return {"status": "awaiting_shipment" if elapsed < config.MOCK_DELIVER_AFTER else "cancelled",
                "note": "Seller did not ship", **order}
    if elapsed < config.MOCK_SHIP_AFTER:
        return {"status": "awaiting_shipment", **order}
    if elapsed < config.MOCK_DELIVER_AFTER:
        return {"status": "shipped", "carrier": "DemoPost", **order}
    return {"status": "delivered", "carrier": "DemoPost", **order}


def _404():
    raise HTTPException(404, "No such listing")

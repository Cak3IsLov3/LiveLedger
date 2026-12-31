"""Match report rows to inventory: exact ID, then fuzzy title, then a person decides."""

import re
from collections import Counter
from dataclasses import dataclass, field, replace

from rapidfuzz import fuzz, utils

AUTO_SCORE = 90
AUTO_GAP = 8  # the best card must beat the second one by this much
MIN_WORDS = 3  # "Charizard" alone fits every Charizard title
# A box is not a pack, and a lot is not one piece, however much the rest of the title looks alike.
SIZE_WORDS = {"booster", "box", "boxes", "pack", "packs", "case", "cases", "display", "bundle", "blister", "tin", "lot", "etb"}


@dataclass(frozen=True)
class CardRef:
    id: int
    item_id: str
    description: str  # name, set, number and grade
    left: int = 1  # pieces that can still be sold


@dataclass(frozen=True)
class SaleRef:
    title: str
    sku: str = ""
    quantity: int = 1


@dataclass(frozen=True)
class Match:
    card_id: int | None
    method: str  # exact, fuzzy or review
    score: int = 0
    candidates: list[tuple[int, int]] = field(default_factory=list)  # (card id, score), best first


def _has_id(item_id: str, text: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(item_id)}(?![\w-])", text, re.IGNORECASE) is not None


def _exact(sale: SaleRef, cards: list[CardRef]) -> list[CardRef]:
    by_sku = [c for c in cards if c.item_id and c.item_id.casefold() == sale.sku.strip().casefold()]
    if by_sku:
        return by_sku
    # An ID of only digits ("7") would also match a card number, so it counts in the SKU only.
    return [
        c for c in cards
        if re.search(r"[^\W\d_]", c.item_id) and re.search(r"\d", c.item_id)
        and (_has_id(c.item_id, sale.sku) or _has_id(c.item_id, sale.title))
    ]


def rank(title: str, cards: list[CardRef], limit: int = 5) -> list[tuple[int, int]]:
    scored = [
        (card.id, round(fuzz.token_set_ratio(title, card.description, processor=utils.default_process)))
        for card in cards if card.left > 0
    ]
    return sorted(scored, key=lambda pair: -pair[1])[:limit]


def _words(text: str) -> set[str]:
    return set(utils.default_process(text).split())


def _safe_guess(title: str, card: CardRef) -> bool:
    """Every number on the card must be in the title, so a PSA 10 never becomes a PSA 9. Size words must be the same."""
    numbers = set(re.findall(r"\d+", card.description))
    if SIZE_WORDS & _words(title) != SIZE_WORDS & _words(card.description):
        return False
    return len(card.description.split()) >= MIN_WORDS and numbers <= set(re.findall(r"\d+", title))


def match_sales(sales: list[SaleRef], cards: list[CardRef]) -> list[Match]:
    """One result per sale, in order. A card never gets more sales than there are pieces left."""
    exact = [_exact(sale, cards) for sale in sales]
    claims: Counter[int] = Counter()
    for sale, found in zip(sales, exact):
        if len(found) == 1:
            claims[found[0].id] += sale.quantity
    results: list[Match | None] = [None] * len(sales)
    for index, found in enumerate(exact):
        if not found:
            continue
        if len(found) == 1 and claims[found[0].id] <= found[0].left:
            results[index] = Match(found[0].id, "exact", 100)
        else:  # two IDs, or more sales with this ID than pieces left
            results[index] = Match(None, "review", 0, [(c.id, 100) for c in found if c.left > 0])

    taken: Counter[int] = Counter()
    for sale, match in zip(sales, results):
        if match and match.card_id is not None:
            taken[match.card_id] += sale.quantity
    free = [replace(card, left=card.left - taken[card.id]) for card in cards if card.left > taken[card.id]]
    by_id = {card.id: card for card in free}
    guesses: dict[int, tuple[int, int]] = {}
    for index, sale in enumerate(sales):
        if results[index]:
            continue
        ranked = rank(sale.title, free)
        results[index] = Match(None, "review", ranked[0][1] if ranked else 0, ranked)
        if ranked and ranked[0][1] >= AUTO_SCORE and _safe_guess(sale.title, by_id[ranked[0][0]]):
            if len(ranked) == 1 or ranked[0][1] - ranked[1][1] >= AUTO_GAP:
                guesses[index] = ranked[0]
    wanted: Counter[int] = Counter()
    for index, (card_id, _) in guesses.items():
        wanted[card_id] += sales[index].quantity
    for index, (card_id, score) in guesses.items():
        if wanted[card_id] <= by_id[card_id].left:
            results[index] = Match(card_id, "fuzzy", score, results[index].candidates)
    return results

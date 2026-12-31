from liveledger.core.matching import CardRef, SaleRef, match_sales

PSA9 = CardRef(1, "LL-0001", "Emberfox Skyforge Base 12/102 PSA 9")
PSA8 = CardRef(2, "LL-0002", "Emberfox Skyforge Base 12/102 PSA 8")
WHALE = CardRef(3, "LL-0003", "Tidewhale Holo Deep Current 44/150 NM")


def one(title, cards, sku=""):
    return match_sales([SaleRef(title, sku)], cards)[0]


def test_exact_id_in_sku_and_inside_a_longer_title():
    assert one("anything", [PSA9, PSA8], "ll-0002").card_id == 2
    match = one("🔥 Emberfox slab (LL-0002) no reserve", [PSA9, PSA8])
    assert (match.card_id, match.method) == (2, "exact")


def test_id_must_be_a_whole_word():
    short = CardRef(9, "LL-1", "Something else entirely")
    assert one("Lot LL-12", [short]).card_id is None


def test_digits_only_id_counts_in_the_sku_but_not_in_the_title():
    seven = CardRef(7, "7", "Mossgolem Skyforge Base 71/102 LP")
    assert one("Emberfox #7", [seven]).card_id is None
    assert one("Emberfox", [seven], "7").card_id == 7


def test_fuzzy_match():
    match = one("Tidewhale HOLO - Deep Current 44/150 (NM)", [PSA9, WHALE])
    assert (match.card_id, match.method) == (3, "fuzzy")


def test_near_duplicates_go_to_review():
    match = one("Emberfox Skyforge Base 12/102 PSA 9", [PSA9, PSA8])
    assert (match.card_id, match.method) == (None, "review")
    assert match.candidates[0][0] == 1


def test_other_grade_is_never_matched_automatically():
    assert one("Emberfox Skyforge Base 12/102 PSA 10", [PSA9]).card_id is None


def test_two_cards_with_the_same_name_stay_separate():
    twins = [CardRef(1, "A-1", "Tidewhale Holo Deep Current 44/150"), CardRef(2, "A-2", "Tidewhale Holo Deep Current 44/150")]
    assert one("Tidewhale Holo Deep Current 44/150", twins).method == "review"
    matches = match_sales([SaleRef("Tidewhale A-2"), SaleRef("Tidewhale A-1")], twins)
    assert [m.card_id for m in matches] == [2, 1]


def test_one_card_is_never_given_to_two_sales():
    title = "Tidewhale Holo Deep Current 44/150 NM"
    assert [m.card_id for m in match_sales([SaleRef(title)] * 2, [WHALE])] == [None, None]
    assert [m.card_id for m in match_sales([SaleRef("x LL-0003")] * 2, [WHALE])] == [None, None]


def test_id_of_a_sold_card_goes_to_review():
    sold = CardRef(1, "LL-0001", PSA9.description, sold=True)
    assert one("Emberfox LL-0001", [sold, WHALE]).method == "review"


def test_two_ids_in_one_title_go_to_review():
    assert one("Lot LL-0001 + LL-0002", [PSA9, PSA8]).method == "review"

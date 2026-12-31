from datetime import date
from decimal import Decimal as D

import pytest
from hypothesis import given
from hypothesis import strategies as st

from liveledger.core.fees import FeeCheck, FeeProfile, calculate_fees, check_drift, load_profiles, profile_on
from liveledger.core.floor import floor_price, profit_at
from liveledger.data.store import DEFAULT_FEES


def profile(**changes) -> FeeProfile:
    values = dict(
        name="Test", region="EU", category="Cards", tier="standard", currency="EUR", commission_pct=D(8),
        processing_pct=D("2.9"), fixed_fee=D("0.30"), vat_pct=D(0), valid_from=date(2026, 1, 1),
    )
    return FeeProfile(**(values | changes))


def test_commission_on_item_and_processing_on_the_whole_order():
    fees = calculate_fees(profile(), D(100), shipping=D(5), tax=D(10))
    assert fees.commission == D("8.00")  # not 9.20
    assert fees.processing == D("3.64")  # 115 * 2.9% + 0.30 = 3.635
    assert (fees.vat, fees.total) == (D(0), D("11.64"))


def test_vat_on_fees():
    fees = calculate_fees(profile(vat_pct=D(21)), D(100), shipping=D(5), tax=D(10))
    assert fees.vat == D("2.44")
    assert fees.total == D("14.08")


def test_no_commission_above_the_cap():
    assert calculate_fees(profile(commission_cap=D(1500)), D(2000)).commission == D(120)


def test_tier_change_in_the_middle_of_a_month():
    versions = [profile(), profile(tier="gold", commission_pct=D(6), valid_from=date(2026, 5, 16))]
    assert profile_on(versions, "Test", date(2026, 5, 15)).commission_pct == 8
    assert profile_on(versions, "Test", date(2026, 5, 16)).commission_pct == 6
    with pytest.raises(ValueError):
        profile_on(versions, "Test", date(2025, 12, 31))


def test_floor_gives_exactly_the_target_margin():
    exact = profile(commission_pct=D(10), processing_pct=D(0), fixed_fee=D(0))
    assert floor_price(exact, D(70), D(20)) == D(100)
    assert profit_at(exact, D(100), D(70)) == D(20)


money = st.decimals(D("0"), D("3000"), places=2)
pct = st.decimals(D("0"), D("12"), places=2)


@given(cost=money, shipping=st.decimals(D(0), D(20), places=2), margin=st.integers(0, 50), commission=pct,
       processing=pct, vat=st.sampled_from([D(0), D(21)]), tax=st.sampled_from([D(0), D("8.25")]),
       cap=st.sampled_from([None, D(100), D(1500)]))
def test_floor_is_the_lowest_price_that_works(cost, shipping, margin, commission, processing, vat, tax, cap):
    fees = profile(commission_pct=commission, processing_pct=processing, vat_pct=vat, commission_cap=cap)
    price = floor_price(fees, cost, D(margin), shipping, tax)

    def reaches(p):
        return profit_at(fees, p, cost, shipping, tax) >= p * margin / 100

    assert reaches(price)
    assert not any(reaches(price - D(n) / 100) for n in range(1, 50) if price - D(n) / 100 > 0)


def test_impossible_margin():
    with pytest.raises(ValueError):
        floor_price(profile(), D(10), D(95))


def test_drift_warns_and_shows_the_observed_rate():
    good = FeeCheck("ok", D(100), D(105), calculate_fees(profile(), D(100), D(5)).total)
    assert check_drift(profile(), [good], D("0.05")) is None

    tier = profile(commission_pct=D(6))
    changed = FeeCheck("new tier", D(100), D(105), calculate_fees(tier, D(100), D(5)).total)
    drift = check_drift(profile(), [good, changed], D("0.05"))
    assert [row.title for row, _ in drift.rows] == ["new tier"]
    assert drift.checked == 2
    assert abs(drift.observed_commission_pct - 6) <= D("0.01")


def test_giveaways_are_not_drift():
    assert check_drift(profile(), [FeeCheck("free", D(0), D(0), D(0))], D("0.05")) is None


def test_shipped_fee_file_is_valid():
    assert len(load_profiles(DEFAULT_FEES.read_text(encoding="utf-8"))) == 3


@pytest.mark.parametrize("text", ["", "a: 1", "- name: x", "[[[", "- 5",
                                  DEFAULT_FEES.read_text(encoding="utf-8").replace("6.67", "-1")])
def test_broken_fee_file_is_refused(text):
    with pytest.raises(ValueError):
        load_profiles(text)

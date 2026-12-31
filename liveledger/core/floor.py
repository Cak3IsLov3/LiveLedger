"""Lowest item price that still gives the target margin."""

from decimal import ROUND_FLOOR, Decimal

from .fees import CENT, ZERO, FeeProfile, calculate_fees, cents


def profit_at(profile: FeeProfile, price: Decimal, cost: Decimal, shipping: Decimal = ZERO, tax_pct: Decimal = ZERO) -> Decimal:
    tax = cents((price + shipping) * tax_pct / 100)
    return price - calculate_fees(profile, price, shipping, tax).total - cost


def floor_price(
    profile: FeeProfile, cost: Decimal, margin_pct: Decimal, shipping: Decimal = ZERO, tax_pct: Decimal = ZERO
) -> Decimal:
    """Margin is profit as a share of the item price. Raises ValueError if no price can reach it."""
    vat = 1 + profile.vat_pct / 100
    margin = margin_pct / 100
    commission = vat * profile.commission_pct / 100
    processing = vat * profile.processing_pct / 100 * (1 + tax_pct / 100)
    fixed = cost + vat * profile.fixed_fee + processing * shipping
    cap = profile.commission_cap

    keep = 1 - margin - processing - commission  # what is left of each extra unit of price
    estimate = fixed / keep if keep >= CENT else None
    if cap is not None and (estimate is None or estimate > cap):
        keep = 1 - margin - processing
        estimate = (fixed + commission * cap) / keep if keep >= CENT else None
    if estimate is None:
        raise ValueError("No price reaches this margin with these fees")

    # Fees are rounded to cents, so the exact answer sits a few cents around the estimate.
    price = max(CENT, (estimate - Decimal("0.03") / keep).quantize(CENT, ROUND_FLOOR))
    while profit_at(profile, price, cost, shipping, tax_pct) < margin * price:
        price += CENT
    return price

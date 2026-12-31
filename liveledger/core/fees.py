"""Whatnot fee model. Rates come from fee profiles (data), never from code."""

from dataclasses import asdict, dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from statistics import median

import yaml

CENT = Decimal("0.01")
ZERO = Decimal("0")


def cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, ROUND_HALF_UP)


@dataclass(frozen=True)
class FeeProfile:
    name: str
    region: str
    category: str
    tier: str
    currency: str
    commission_pct: Decimal
    processing_pct: Decimal
    fixed_fee: Decimal
    vat_pct: Decimal  # VAT on the fees themselves; 0 = no VAT
    valid_from: date
    commission_cap: Decimal | None = None  # no commission on the part of the price above this


@dataclass(frozen=True)
class Fees:
    commission: Decimal
    processing: Decimal
    vat: Decimal

    @property
    def total(self) -> Decimal:
        return self.commission + self.processing + self.vat


def load_profiles(text: str) -> list[FeeProfile]:
    """Parse the YAML fee file. Raises ValueError naming the entry that is wrong."""
    try:
        entries = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise ValueError(f"The fee file is not valid YAML: {error}") from error
    if not isinstance(entries, list) or not entries:
        raise ValueError("The fee file must be a list with at least one fee profile")
    profiles = []
    for number, entry in enumerate(entries, 1):
        try:
            amounts = {
                key: Decimal(str(entry[key]))
                for key in ("commission_pct", "processing_pct", "fixed_fee", "vat_pct")
            }
            cap = entry.get("commission_cap")
            valid_from = entry["valid_from"]
            profile = FeeProfile(
                **{key: str(entry[key]) for key in ("name", "region", "category", "tier", "currency")},
                **amounts,
                valid_from=valid_from if isinstance(valid_from, date) else date.fromisoformat(str(valid_from)),
                commission_cap=None if cap is None else Decimal(str(cap)),
            )
            if not all(value.is_finite() and value >= 0 for value in (*amounts.values(), profile.commission_cap or ZERO)):
                raise ValueError("rates cannot be negative")
        except (KeyError, TypeError, AttributeError, ArithmeticError, ValueError) as error:
            raise ValueError(f"Fee profile {number} is not valid: {error!r}") from error
        profiles.append(profile)
    return profiles


def profile_on(profiles: list[FeeProfile], name: str, day: date) -> FeeProfile:
    """The version of the named profile in force on this day (a tier change is a new valid_from)."""
    versions = [p for p in profiles if p.name == name and p.valid_from <= day]
    if not versions:
        raise ValueError(f"No fee profile '{name}' is valid on {day}")
    return max(reversed(versions), key=lambda p: p.valid_from)  # same day twice: the last one in the file corrects the first


def add_profile(text: str, profile: FeeProfile) -> str:
    """The fee file with one more entry at the end. What is already there, comments included, stays as it is."""
    entry = {key: float(value) if isinstance(value, Decimal) else value
             for key, value in asdict(profile).items() if value is not None}
    return f"{text.rstrip()}\n\n{yaml.safe_dump([entry], sort_keys=False, allow_unicode=True)}"


def fees_on_total(profile: FeeProfile, item: Decimal, order_total: Decimal) -> Fees:
    base = item if profile.commission_cap is None else min(item, profile.commission_cap)
    commission = cents(base * profile.commission_pct / 100)
    processing = cents(order_total * profile.processing_pct / 100 + profile.fixed_fee)
    return Fees(commission, processing, cents((commission + processing) * profile.vat_pct / 100))


def calculate_fees(profile: FeeProfile, item: Decimal, shipping: Decimal = ZERO, tax: Decimal = ZERO) -> Fees:
    """Commission on the item price, processing on the whole order (item + shipping + tax)."""
    return fees_on_total(profile, item, item + shipping + tax)


@dataclass(frozen=True)
class FeeCheck:
    """One imported sale, as the drift check needs it."""

    title: str
    price: Decimal
    order_total: Decimal
    real_fee: Decimal


@dataclass(frozen=True)
class Drift:
    rows: list[tuple[FeeCheck, Decimal]]  # the row and the fee that was expected
    checked: int
    observed_commission_pct: Decimal


def check_drift(profile: FeeProfile, sales: list[FeeCheck], tolerance: Decimal) -> Drift | None:
    """Compare real fees with the profile. None when every row is within the tolerance."""
    sales = [sale for sale in sales if sale.price > 0]  # giveaways carry no commission
    rows = []
    for sale in sales:
        expected = fees_on_total(profile, sale.price, sale.order_total).total
        if abs(sale.real_fee - expected) > tolerance:
            rows.append((sale, expected))
    if not rows:
        return None
    observed = []
    for sale, _ in rows:
        before_vat = sale.real_fee / (1 + profile.vat_pct / 100)
        commission = before_vat - profile.fixed_fee - sale.order_total * profile.processing_pct / 100
        base = sale.price if profile.commission_cap is None else min(sale.price, profile.commission_cap)
        observed.append(commission / base * 100 if base else ZERO)
    return Drift(rows, len(sales), cents(median(observed)))

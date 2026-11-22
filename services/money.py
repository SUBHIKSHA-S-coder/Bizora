"""Money arithmetic with Decimal (problem statement 7: no float drift for money).

All rupee calculations that create documents (invoice lines, GST, round-off, run costing, receipts) go through
these functions. Amounts are rounded half-up to paise exactly once, at the line level, the way a GST invoice is
written; totals are sums of the rounded lines. SQLite has no decimal type, so values are stored as 2-decimal REAL
numbers and always re-derived from the documents - a stored total is never edited by hand.
"""
from decimal import Decimal, ROUND_HALF_UP

PAISE = Decimal("0.01")


def D(x):
    """Decimal from int / float / str without binary-float noise (0.1 -> Decimal('0.1'))."""
    if isinstance(x, Decimal):
        return x
    return Decimal(str(x if x is not None else 0))


def rupees(x):
    return D(x).quantize(PAISE, rounding=ROUND_HALF_UP)


def line_taxable(qty, rate, discount_pct=0):
    return rupees(D(qty) * D(rate) * (Decimal(1) - D(discount_pct) / Decimal(100)))


def gst_split(taxable, gst_rate, inter_state):
    """-> (cgst, sgst, igst). Intra-state: half the rate each as CGST and SGST; inter-state: full rate as IGST."""
    taxable, rate = D(taxable), D(gst_rate)
    if inter_state:
        return Decimal("0.00"), Decimal("0.00"), rupees(taxable * rate / 100)
    half = rupees(taxable * rate / 200)
    return half, half, Decimal("0.00")


def round_off(gross):
    """Invoice total rounded to the nearest rupee (half-up) and the round-off amount."""
    total = D(gross).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return total, rupees(total - D(gross))


def f(x):
    """Decimal -> float for storage in SQLite (2 decimals, exact for paise)."""
    return float(rupees(x))

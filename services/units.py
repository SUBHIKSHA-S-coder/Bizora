"""Unit conversion (problem statement 4.3: kg, g, litres, pieces, packets and cartons of packets).

Every material has ONE stock unit (raw_materials.uom: kg, litre or pcs) and every ledger row is in that unit.
People may enter other units on the forms (500 g, 750 ml); they are converted here before anything is saved.
Finished goods are always counted in packets; cartons are a display / ordering unit that depends on the product
(packets_per_carton). Weight of a packet comes from products.net_weight_g.
"""
from decimal import Decimal, ROUND_HALF_UP

# factor to the base unit of each dimension
MASS = {"kg": Decimal("1"), "g": Decimal("0.001")}
VOLUME = {"litre": Decimal("1"), "l": Decimal("1"), "ml": Decimal("0.001")}
COUNT = {"pcs": Decimal("1"), "piece": Decimal("1"), "pieces": Decimal("1")}
DIMENSION = {**{u: ("mass", "kg") for u in MASS}, **{u: ("volume", "litre") for u in VOLUME}, **{u: ("count", "pcs") for u in COUNT}}
TABLE = {"mass": MASS, "volume": VOLUME, "count": COUNT}
ENTRY_UNITS = {"kg": ["kg", "g"], "litre": ["litre", "ml"], "pcs": ["pcs"]}


class UnitError(ValueError):
    pass


def convert(qty, from_unit, to_unit):
    """convert(500, 'g', 'kg') -> Decimal('0.5'). Refuses to mix dimensions (kg -> litre)."""
    f, t = (from_unit or "").strip().lower(), (to_unit or "").strip().lower()
    if f not in DIMENSION or t not in DIMENSION:
        raise UnitError(f"Unknown unit: {from_unit if f not in DIMENSION else to_unit}")
    if DIMENSION[f][0] != DIMENSION[t][0]:
        raise UnitError(f"Cannot convert {from_unit} to {to_unit}")
    table = TABLE[DIMENSION[f][0]]
    return (Decimal(str(qty)) * table[f] / table[t]).normalize()


def to_stock_unit(qty, entered_unit, stock_unit):
    """Quantity typed on a form -> float in the material's stock unit, rounded to 3 decimals (grams / millilitres)."""
    v = convert(qty, entered_unit or stock_unit, stock_unit)
    if DIMENSION[stock_unit.lower()][0] == "count" and v != v.to_integral_value():
        raise UnitError("Pieces must be whole numbers")
    return float(v.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))


def packets(qty, unit, packets_per_carton):
    """Order quantity in packets or cartons -> packets (integer)."""
    q = Decimal(str(qty))
    if q != q.to_integral_value() or q <= 0:
        raise UnitError("Quantity must be a whole number above zero")
    if unit == "cartons":
        return int(q) * int(packets_per_carton)
    if unit == "packets":
        return int(q)
    raise UnitError("Choose packets or cartons")


def cartons_and_loose(n_packets, packets_per_carton):
    """238 packets, 20 per carton -> (11, 18): 11 full cartons + 18 loose packets."""
    n, ppc = int(n_packets), int(packets_per_carton or 1)
    return n // ppc, n % ppc


def packets_text(n_packets, packets_per_carton):
    c, loose = cartons_and_loose(n_packets, packets_per_carton)
    return f"{int(n_packets):,} packets = {c} carton{'s' if c != 1 else ''}" + (f" + {loose} loose" if loose else "")


def packet_weight_kg(n_packets, net_weight_g):
    return convert(Decimal(int(n_packets)) * Decimal(int(net_weight_g)), "g", "kg")

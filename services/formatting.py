from datetime import datetime


def inr(x, dec=0):
    """Indian digit grouping: 12,34,567.89"""
    if x is None or x == "":
        return "-"
    neg = float(x) < 0
    s = f"{abs(float(x)):.{dec}f}"
    whole, _, frac = s.partition(".")
    if len(whole) > 3:
        head, tail, parts = whole[:-3], whole[-3:], []
        while len(head) > 2:
            parts.insert(0, head[-2:]); head = head[:-2]
        if head: parts.insert(0, head)
        whole = ",".join(parts + [tail])
    return ("-" if neg else "") + whole + ("." + frac if frac else "")


def nice_date(v):
    if not v:
        return "-"
    try:
        return datetime.strptime(str(v)[:10], "%Y-%m-%d").strftime("%d-%b-%Y")
    except ValueError:
        return str(v)

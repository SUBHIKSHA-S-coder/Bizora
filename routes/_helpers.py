from flask import flash, g
from services.transactions import BusinessError
from services import permissions as P


def act(fn, ok_msg=None):
    """Run a business transaction. Rule violations are shown to the user; nothing is saved."""
    try:
        result = fn()
    except BusinessError as e:
        flash(str(e), "danger")
        return None, False
    if ok_msg:
        flash(ok_msg.format(r=result, n=len(result) if isinstance(result, list) else 1), "success")
    return result, True


def can(perm):
    return P.has(g.user["role"], perm)


def salesman_scope():
    """Salesmen see only their own territory's customers and orders."""
    return g.user["salesman_id"] if g.user["role"] in P.SCOPED_ROLES else None

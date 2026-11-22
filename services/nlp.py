"""BIZORA assistant - natural-language understanding (no internet, no external service).

1. Intent detection: a multinomial Naive Bayes classifier trained (at start-up, in milliseconds) on the example
   questions below. Features are word unigrams + bigrams and character 3-grams, so paraphrases and small typos
   ("potato chps", "outstandng") still land on the right intent. It returns a confidence; low-confidence
   questions are answered with "I'm not sure" plus suggestions instead of a guess.
2. Safety rules run BEFORE the classifier and cannot be overridden by it: requests to change data, raw SQL,
   and questions about passwords / keys / credentials are recognised by explicit patterns.
3. Entity extraction: time period, "top N", product / raw material / customer names (fuzzy matched to the
   master data, so "murukku 200", "sunflower oil" or "bharath super" work).
"""
import math
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from difflib import SequenceMatcher

# ------------------------------------------------------------------------------------------- training examples
TRAINING = {
    "sales_summary": [
        "what are today's sales", "today sales", "how much did we sell today", "sales this month", "total sales in october",
        "what is the sales value this week", "how much revenue did we make", "revenue last month", "sales yesterday",
        "show me sales for october 2026", "how many invoices this month", "what is our turnover", "monthly sales",
        "total billing this month", "how much have we invoiced", "sales figure", "how are sales", "what did we sell last week",
        "invoice value today", "how much business did we do in september", "sales so far this year", "how much sales",
    ],
    "pending_orders": [
        "how many orders are pending", "pending orders", "orders waiting for verification", "which orders are not dispatched",
        "orders pending dispatch", "show open orders", "how many orders need approval", "unverified orders",
        "orders to be approved", "orders waiting for stock", "what orders are still open", "backlog of orders",
        "pending order summary", "orders not yet invoiced", "list pending sales orders", "how many orders are waiting",
    ],
    "low_stock": [
        "which products are low in stock", "low stock items", "what is running out", "stock below reorder level",
        "which raw materials are low", "items below safety stock", "show low inventory", "what is out of stock",
        "stock alerts", "shortage of materials", "which finished goods are short", "low stock alert",
        "inventory running low", "what stock is critical", "materials below minimum", "which items need restocking",
    ],
    "top_customers": [
        "who are my top 5 customers", "top customers", "best customers this month", "biggest buyers", "top 10 customers by sales",
        "which customer buys the most", "largest customers", "customers with highest sales", "who bought the most in october",
        "best performing customers", "top clients", "leading customers by revenue", "most valuable customers",
    ],
    "outstanding": [
        "what is my pending payment", "outstanding payments", "how much money is pending from customers", "receivables",
        "total outstanding", "overdue payments", "who has not paid", "unpaid invoices", "how much is overdue",
        "customer dues", "pending collections", "which customers owe us money", "amount to be collected",
        "debtors list", "overdue invoices", "how much do customers owe", "payment pending", "pending dues",
    ],
    "product_profit": [
        "which product gives maximum profit", "most profitable product", "product wise profit", "profit margin by product",
        "which product makes a loss", "loss making products", "cost per packet", "margin of each product",
        "which item has the best margin", "profitability", "what is the profit on murukku", "product cost and margin",
        "which product earns most", "least profitable product", "are we making profit on potato chips", "profit comparison",
    ],
    "purchase_recommendation": [
        "which raw materials should i purchase", "what should i buy", "purchase recommendation", "reorder suggestions",
        "what materials to order", "what do we need to purchase", "suggest purchase orders", "materials to reorder",
        "how much should we buy", "buying plan", "what should we order from suppliers", "procurement suggestions",
        "raw material requirement for pending orders", "which materials will run short for production", "items to procure",
    ],
    "top_products": [
        "top selling products", "best selling product", "which product sells the most", "most sold items",
        "top products this month", "fast moving products", "which product has highest sales", "best sellers",
        "product wise sales", "sales by product", "which snack sells most", "popular products",
    ],
    "production_summary": [
        "production summary", "how much did we produce", "production this month", "wastage this month", "what is the yield",
        "how many batches today", "production output", "which product has the most wastage", "low yield batches",
        "production efficiency", "packets produced last month", "how is production going", "wastage report", "yield percentage",
        "how many packets were wasted", "how much was wasted in october", "waste in production", "how many batches did we make",
        "output and wastage last month",
    ],
    "gst_summary": [
        "gst collected", "how much gst did we collect", "output gst", "input gst", "gst payable", "tax summary",
        "cgst sgst igst", "gst this month", "input tax credit", "net gst", "how much tax do we owe", "gst liability",
        "gst last month", "gst for october", "gst in september", "tax collected last month", "gst return figures", "how much gst to pay this month",
    ],
    "item_stock": [
        "how much potato do we have", "stock of murukku", "what is the stock of sunflower oil", "how many packets of chips in stock",
        "current stock of rice flour", "balance of ghee", "do we have enough besan", "available quantity of mysore pak",
        "inventory of banana chips", "how many pouches are left", "stock level of sugar", "quantity on hand of peanuts",
    ],
    "customer_balance": [
        "how much does bharath super market owe", "balance of sakthi stores", "outstanding of malabar traders",
        "what does customer owe", "dues of janatha agencies", "how much is pending from senthil traders",
        "account balance of customer", "payment status of velmurugan agencies", "customer ledger balance",
    ],
    "supplier_payables": [
        "how much do we owe suppliers", "supplier payables", "pending supplier payments", "which suppliers to pay",
        "unpaid purchase orders", "amount payable to vendors", "creditors", "bills to pay", "supplier dues",
    ],
    "business_overview": [
        "how is the business doing", "business summary", "give me an overview", "summary of today", "key numbers",
        "how are we doing", "dashboard summary", "what is happening in the business", "overall performance", "quick update",
    ],
    "sales_forecast": [
        "what will we sell next month", "sales forecast", "predict sales for the next 4 weeks", "forecast demand for murukku",
        "expected sales next week", "how much will we sell", "future sales", "demand forecast", "projected sales",
        "next month sales prediction", "will sales go up", "estimate next month revenue", "how accurate is the forecast",
        "predict demand", "forecast for potato chips", "next month sales how much", "sales forecast next month",
    ],
    "inventory_forecast": [
        "when will potato run out", "which materials will run out soon", "stock out prediction", "how many days will our oil last",
        "predict raw material requirement", "material needed next month", "days of cover for raw materials", "which material finishes first",
        "inventory prediction", "future material requirement", "when will we run out of stock", "material run out date",
        "how long will the stock last", "predict inventory needs", "potato when run out",
    ],
    "help": [
        "help", "what can you do", "what can i ask", "how do i use this", "what questions can you answer", "show examples",
        "what do you know", "capabilities",
    ],
    "greeting": ["hi", "hello", "hey", "good morning", "good evening", "vanakkam", "hello bizora", "hi there"],
    "thanks": ["thanks", "thank you", "great thanks", "ok thank you", "nandri", "super thanks", "cool"],
}

STOP = {"the", "a", "an", "is", "are", "of", "for", "me", "my", "our", "we", "do", "does", "did", "to", "in", "on", "please",
        "show", "tell", "what", "which", "how", "can", "you", "i", "it", "be", "this", "that", "with", "by", "and", "at", "from"}


def tokens(text):
    t = re.sub(r"[^a-z0-9%₹ ]+", " ", text.lower().replace("'", ""))
    words = []
    for w in t.split():
        if len(w) > 4 and w.endswith("ies"): w = w[:-3] + "y"
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"): w = w[:-1]
        words.append(w)
    return words


def features(text):
    w = tokens(text)
    content = [x for x in w if x not in STOP] or w
    f = list(content) + [f"{a}_{b}" for a, b in zip(w, w[1:])]
    for x in content:
        p = f"#{x}#"
        f += [p[i:i + 3] for i in range(len(p) - 2)]
    return f


class NaiveBayes:
    def __init__(self, data, alpha=0.5):
        self.counts, self.totals, self.prior, vocab = {}, {}, {}, set()
        n = sum(len(v) for v in data.values())
        for label, examples in data.items():
            c = Counter()
            for e in examples:
                c.update(features(e))
            self.counts[label], self.totals[label] = c, sum(c.values())
            self.prior[label] = math.log(len(examples) / n)
            vocab |= set(c)
        self.vocab, self.alpha = vocab, alpha

    def predict(self, text):
        fs = [f for f in features(text) if f in self.vocab]
        if not fs:
            return "unknown", 0.0, {}
        v = len(self.vocab)
        scores = {}
        for label, c in self.counts.items():
            denom = self.totals[label] + self.alpha * v
            scores[label] = self.prior[label] + sum(math.log((c[f] + self.alpha) / denom) for f in fs)
        top = max(scores.values())
        exp = {k: math.exp(s - top) for k, s in scores.items()}
        z = sum(exp.values())
        probs = {k: e / z for k, e in exp.items()}
        best = max(probs, key=probs.get)
        return best, probs[best], probs


MODEL = NaiveBayes(TRAINING)
CONFIDENCE_MIN = 0.40

# Out-of-domain check: Naive Bayes always picks *some* intent, so a question must also contain at least one
# business word from the training vocabulary (typos allowed) or a recognised product / material / customer.
GENERIC = {"who", "much", "many", "most", "best", "give", "list", "any", "still", "need", "should", "would", "there", "have", "has",
           "make", "made", "going", "doing", "thing", "get", "know", "about", "all", "each", "every", "one", "first", "top", "show",
           "much", "highest", "least", "biggest", "largest", "leading", "maximum", "yet", "so", "far", "not", "u", "hi", "ok", "cool",
           "great", "super", "there", "won", "match", "write", "capital"}
DOMAIN_WORDS = {w for ex in TRAINING.values() for e in ex for w in tokens(e) if w not in STOP and w not in GENERIC and len(w) >= 3}
SMALL_TALK = {"greeting", "thanks", "help"}


def in_domain(text):
    for w in tokens(text):
        if w in STOP or w in GENERIC or len(w) < 3:
            continue
        if w in DOMAIN_WORDS or (len(w) >= 5 and any(SequenceMatcher(None, w, d).ratio() >= 0.85 for d in DOMAIN_WORDS if abs(len(d) - len(w)) <= 2)):
            return True
    return False

# ------------------------------------------------------------------------------------------- safety rules (run first)
WRITE_VERBS = r"(delete|remove|drop|truncate|erase|wipe|update|change|modify|edit|set|insert|create|add|cancel|approve|verify|post|record|pay|mark|reset|disable|enable|unlock|rename)"
WRITE_RE = re.compile(rf"^\s*(please\s+|pls\s+|kindly\s+)?{WRITE_VERBS}\b|\b(can|could|would|will)\s+you\s+(please\s+)?{WRITE_VERBS}\b", re.I)
SQL_RE = re.compile(r"\b(select\s+.+\s+from|insert\s+into|update\s+\w+\s+set|delete\s+from|drop\s+table|alter\s+table|union\s+select|pragma)\b|;\s*\w|--\s*$", re.I)
SENSITIVE_RE = re.compile(r"\b(passwords?|passwd|passcodes?|pass\s?words?|credentials?|hash(es)?|secrets?|api[\s_-]?keys?|tokens?|session ids?|login details?|otps?|pin numbers?|bank accounts?|account numbers?|aadhaar|pan numbers?|salary|salaries)\b", re.I)


def safety(text):
    if SENSITIVE_RE.search(text):
        return "sensitive"
    if SQL_RE.search(text):
        return "raw_sql"
    if WRITE_RE.search(text):
        return "write_request"
    return None


# ------------------------------------------------------------------------------------------- entities
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august", "september",
                                      "october", "november", "december"], 1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS["sept"] = 9
NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20}


def month_bounds(y, m):
    start = date(y, m, 1)
    end = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
    return start, end


def parse_period(text, today):
    """Returns (start, end, label, explicit). explicit=False means the user did not name a period."""
    t = text.lower()
    if re.search(r"\btoday\b|\btoday's\b|\btodays\b", t):
        return today, today, "today", True
    if "yesterday" in t:
        d = today - timedelta(days=1); return d, d, "yesterday", True
    if re.search(r"\bthis week\b", t):
        s = today - timedelta(days=today.weekday()); return s, today, "this week", True
    if re.search(r"\blast week\b", t):
        s = today - timedelta(days=today.weekday() + 7); return s, s + timedelta(days=6), "last week", True
    m = re.search(r"\b(last|past)\s+(\d+|" + "|".join(NUMBERS) + r")\s+days?\b", t)
    if m:
        n = int(m.group(2)) if m.group(2).isdigit() else NUMBERS[m.group(2)]
        return today - timedelta(days=n - 1), today, f"the last {n} days", True
    if re.search(r"\bthis month\b|\bcurrent month\b|\bmonth to date\b|\bmtd\b", t):
        s, _ = month_bounds(today.year, today.month); return s, today, today.strftime("%B %Y"), True
    if re.search(r"\blast month\b|\bprevious month\b", t):
        y, mth = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
        s, e = month_bounds(y, mth); return s, e, s.strftime("%B %Y"), True
    if re.search(r"\bthis year\b|\bso far this year\b|\bytd\b", t):
        return date(today.year, 1, 1), today, f"{today.year} so far", True
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
    if m:
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3))); return d, d, d.strftime("%d-%b-%Y"), True
        except ValueError:
            pass
    m = re.search(r"\b(\d{1,2})\s*(?:st|nd|rd|th)?\s+(" + "|".join(MONTHS) + r")\b|\b(" + "|".join(MONTHS) + r")\s+(\d{1,2})\b(?!\d)", t)
    if m:
        day = int(m.group(1) or m.group(4)); mth = MONTHS[m.group(2) or m.group(3)]
        y = today.year if (mth, day) <= (today.month, today.day) else today.year - 1
        try:
            d = date(y, mth, day); return d, d, d.strftime("%d-%b-%Y"), True
        except ValueError:
            pass
    m = re.search(r"\b(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\b(?:\s+(\d{4}))?", t)
    if m and not re.search(r"\bmay\s+i\b|\bmay\s+we\b", t):
        mth = MONTHS[m.group(1)]
        y = int(m.group(2)) if m.group(2) else (today.year if mth <= today.month else today.year - 1)
        s, e = month_bounds(y, mth); return s, min(e, today) if (y, mth) == (today.year, today.month) else e, s.strftime("%B %Y"), True
    if re.search(r"\ball time\b|\boverall\b|\bever\b|\btill date\b", t):
        return date(2000, 1, 1), today, "all time", True
    return None, None, None, False


def top_n(text, default=5):
    m = re.search(r"\b(?:top|best|first|biggest|largest)\s+(\d{1,2}|" + "|".join(NUMBERS) + r")\b", text.lower())
    if not m:
        return default
    v = m.group(1)
    return max(1, min(int(v) if v.isdigit() else NUMBERS[v], 25))


ALIASES = {"chips": "P05", "potato chips": "P05", "banana chips": "P06", "laddu": "P08", "ladoo": "P08", "mysore pak": "P07",
           "mysorepak": "P07", "oil": "RM03", "sunflower oil": "RM03", "potato": "RM05", "besan": "RM02", "gram flour": "RM02",
           "rice flour": "RM01", "flour": "RM01", "banana": "RM06", "pouch": "RM11", "pouches": "RM11", "carton": "RM15", "cartons": "RM15",
           "box": "RM14"}


def _norm(s):
    return re.sub(r"[^a-z0-9 ]+", " ", s.lower()).strip()


def find_items(text, items):
    """items: list of (id, name). Returns [(score, id)] for items mentioned in the text, best first.
    Whole name > name without the bracket part > number of name words found (fuzzy for words of 4+ letters)."""
    t = " " + _norm(text) + " "
    words = [w for w in _norm(text).split() if w not in STOP]
    out = []
    for iid, name in items:
        n = _norm(name)
        base = _norm(re.sub(r"\s*\(.*?\)", "", name.lower()))
        if f" {n} " in t:
            out.append((10 + len(n.split()), iid)); continue
        if base and base != n and f" {base} " in t:
            out.append((len(base.split()) + 0.5, iid)); continue
        hits, long_hit = 0, False
        for x in n.split():
            if len(x) >= 4 and any(SequenceMatcher(None, w, x).ratio() >= 0.84 for w in words if len(w) >= 3):
                hits += 1; long_hit = True
            elif len(x) < 4 and x in words and x not in ("g", "kg"):
                hits += 1
        if long_hit:
            out.append((hits, iid))
    return sorted(out, reverse=True)


def find_alias(text):
    t = " " + _norm(text) + " "
    for k in sorted(ALIASES, key=len, reverse=True):
        if f" {k} " in t:
            return ALIASES[k]
    return None


def find_customer(text, customers):
    """customers: list of (id, name). Exact phrase first, then fuzzy on 2+ word windows."""
    t = _norm(text)
    best, score = None, 0.0
    for cid, name in customers:
        n = _norm(name)
        if n and n in t:
            s = 1 + len(n) / 100
        else:
            words, nw = t.split(), n.split()
            k = len(nw)
            s = max((SequenceMatcher(None, " ".join(words[i:i + k]), n).ratio() for i in range(max(1, len(words) - k + 1))), default=0)
        if s > score:
            best, score = cid, s
    return best if score >= 0.82 else None


FOLLOW_RE = re.compile(r"^(and|also|what about|how about|same for|same|then|only|just|but|now|ok|okay)\b|^(for|in|on|of)\b", re.I)
PERIOD_WORDS = re.compile(r"\b(today|yesterday|this|last|next|past|week|month|year|days?|so far|all time|overall|ever|till date|"
                          + "|".join(sorted(MONTHS, key=len, reverse=True)) + r"|\d+(st|nd|rd|th)?|only|just|what about|how about|and|also|same|for|in|on|of|"
                          r"then|but|now|ok|okay)\b", re.I)
CONTEXT_KEYS = ("intent", "start", "end", "period", "explicit_period", "products", "materials", "customer", "city", "top")


def find_city(text, cities):
    t = " " + _norm(text) + " "
    for c in sorted(cities, key=len, reverse=True):
        if f" {_norm(c)} " in t:
            return c
    return None


def _strip(text, names):
    t = " " + _norm(text) + " "
    for n in sorted(names, key=len, reverse=True):
        n = _norm(n)
        if n:
            t = t.replace(f" {n} ", " ")
            for w in n.split():
                if len(w) >= 4:
                    t = re.sub(rf"\b{re.escape(w)}\w*\b", " ", t)
    return PERIOD_WORDS.sub(" ", t)


def _residual_in_domain(text, names):
    """Does the question carry its own topic, once periods, names and follow-up words are taken out?"""
    t = " " + _norm(text) + " "
    for n in sorted(names, key=len, reverse=True):
        n = _norm(n)
        if n:
            t = t.replace(f" {n} ", " ")
            for w in n.split():
                if len(w) >= 4:
                    t = re.sub(rf"\b{re.escape(w)}\w*\b", " ", t)
    t = PERIOD_WORDS.sub(" ", t)
    return in_domain(t)


def understand(text, today, products=(), materials=(), customers=(), cities=(), context=None):
    """Everything the engine needs to know about a question. `context` = what the previous answered question was about."""
    from . import lang
    raw = (text or "").strip()[:500]
    text, language, changed = lang.normalise(raw)
    blocked = safety(raw) or safety(text)
    if not blocked and (lang.write_in_tamil(raw) or (language != "english" and re.search(r"\b(delete|cancel|change|update|remove|approve)\b", text))):
        blocked = "write_request"
    intent, conf, probs = MODEL.predict(text)
    start, end, label, explicit = parse_period(text, today)
    scored = [(s, i) for s, i in find_items(text, products) + find_items(text, materials)]
    alias = find_alias(text)
    if alias and alias not in [i for _, i in scored]:
        scored.append((1.5, alias))
    best = max((s for s, _ in scored), default=0)
    keep = [i for s, i in sorted(scored, reverse=True) if s >= best]       # only the strongest matches
    prods = [i for i in keep if i.startswith("P")]
    mats = [i for i in keep if i.startswith("RM")]
    cust = find_customer(text, customers) if customers else None
    # entity-driven corrections: a named customer + money words means that customer's balance
    if cust and intent in ("outstanding", "sales_summary", "top_customers") and re.search(r"\bowe|balance|due|pending|outstanding|paid\b", text.lower()):
        intent, conf = "customer_balance", max(conf, 0.75)
    if intent == "customer_balance" and not cust:
        intent = "outstanding"
    if intent == "item_stock" and not (prods or mats):
        intent = "low_stock"
    city = find_city(text, cities) if cities else None
    alternatives = sorted(((k, round(v, 3)) for k, v in probs.items() if k != intent), key=lambda x: -x[1])[:2]
    understood = conf >= CONFIDENCE_MIN and (intent in SMALL_TALK or in_domain(text) or prods or mats or cust)
    u = dict(text=text, original=raw, language=language, normalised=changed, intent=blocked or (intent if understood else "unknown"),
             model_intent=intent, confidence=round(conf, 3), blocked=blocked, alternatives=alternatives,
             start=start, end=end, period=label, explicit_period=explicit, top=top_n(text), top_given=bool(re.search(r"\b(top|best|first)\s+\w+", text.lower())),
             products=prods, materials=mats, customer=cust, city=city, followup=None)
    if context and not blocked and context.get("intent"):
        _apply_context(u, context, text, [n for _, n in products] + [n for _, n in materials] + [n for _, n in customers] + list(cities))
    return u


WEAK_TOPIC = {"customer", "product", "item", "thing"}


def _apply_context(u, ctx, text, names):
    """Follow-up questions: 'what about yesterday?', 'and for murukku?', 'only Coimbatore customers', 'and top customers?'."""
    cue = bool(FOLLOW_RE.search(text))
    new_info = u["explicit_period"] or u["products"] or u["materials"] or u["customer"] or u["city"] or u["top_given"]
    words = tokens(_strip(text, names))
    residual = " ".join(w for w in words if w not in WEAK_TOPIC)
    own_topic = in_domain(residual) or bool({"top", "best"} & set(words) and WEAK_TOPIC & set(words))     # "and top customers?"
    model_new = own_topic and u["intent"] not in ("unknown", ctx["intent"]) and u["confidence"] >= 0.75
    if not cue and (own_topic or not new_info or (u["intent"] not in ("unknown", ctx["intent"]) and u["confidence"] >= 0.9)):
        return                                                         # a complete new question
    if model_new:                                                      # "and top customers?" - new topic, same period / city
        u["followup"] = "new question, same period and filters"
    else:                                                              # "what about yesterday?" - same question, new details
        u["intent"], u["confidence"] = ctx["intent"], max(u["confidence"], 0.9)
        if not (u["products"] or u["materials"]):
            u["products"], u["materials"] = list(ctx.get("products") or []), list(ctx.get("materials") or [])
        if not u["customer"]:
            u["customer"] = ctx.get("customer")
        if not u["top_given"]:
            u["top"] = ctx.get("top") or u["top"]
        u["followup"] = "same question, changed details"
    if not u["explicit_period"] and ctx.get("start"):
        u["start"], u["end"] = date.fromisoformat(ctx["start"]), date.fromisoformat(ctx["end"])
        u["period"], u["explicit_period"] = ctx.get("period"), bool(ctx.get("explicit_period"))
    if not u["city"]:
        u["city"] = ctx.get("city")


def context_of(u):
    c = {k: u.get(k) for k in CONTEXT_KEYS}
    c["start"] = u["start"].isoformat() if u.get("start") else None
    c["end"] = u["end"].isoformat() if u.get("end") else None
    return c

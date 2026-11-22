"""Optional LLM summary for assistant answers - OFF by default.

When switched on, a large language model rewrites the verified answer as two or three plain sentences. It never
produces the figures: it only receives the answer BIZORA already built from the database, and its text is rejected
if it contains any number that is not in that answer. If anything fails (no key, no internet, timeout, a changed
number) the normal answer is shown on its own.

Switch on (Windows):   set BIZORA_LLM=anthropic
                       set ANTHROPIC_API_KEY=your-key
                       set BIZORA_LLM_MODEL=claude-haiku-5-5      (optional)
Privacy: when on, the answer text (business figures, customer names) is sent to the LLM provider.
"""
import json
import os
import re
import urllib.request

API_URL = "https://api.anthropic.com/v1/messages"
SYSTEM = ("You summarise answers for the owner of a small snack factory. Write 2-3 short, plain sentences in English. "
          "Use ONLY facts and numbers that appear in the ANSWER. Never add, estimate or recalculate a number. "
          "Keep verified facts, predictions and recommendations clearly apart: say 'forecast' for predictions and 'suggest' for recommendations. "
          "No headings, no lists, no markdown.")
NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def enabled():
    return os.environ.get("BIZORA_LLM", "off").strip().lower() == "anthropic" and bool(os.environ.get("ANTHROPIC_API_KEY"))


def model_name():
    return os.environ.get("BIZORA_LLM_MODEL", "claude-haiku-5-5")


def _numbers(text):
    out = set()
    for n in NUM.findall(text):
        v = n.replace(",", "").rstrip(".")
        try:
            f = float(v)
        except ValueError:
            continue
        out.add(f"{f:.2f}")
    return out


def source_text(question, resp):
    parts = [f"QUESTION: {question}", "VERIFIED FACTS:"] + resp.get("text", [])
    if resp.get("predictions"):
        parts += ["PREDICTIONS (tested forecasts, not facts):"] + resp["predictions"]
    if resp.get("recommendations"):
        parts += ["RECOMMENDATIONS:"] + resp["recommendations"]
    t = resp.get("table")
    if t:
        parts.append("TABLE: " + " | ".join(t["cols"]))
        parts += [" | ".join("" if c is None else str(c) for c in r) for r in t["rows"][:12]]
    return "\n".join(p.replace("**", "") for p in parts if p)


def check(summary, source):
    """Every number in the summary must appear in the source answer."""
    allowed = _numbers(source)
    bad = [n for n in NUM.findall(summary) if f"{float(n.replace(',', '').rstrip('.')):.2f}" not in allowed]
    return not bad, bad


def _post(body, timeout=12):
    req = urllib.request.Request(API_URL, data=json.dumps(body).encode(), method="POST",
                                 headers={"x-api-key": os.environ.get("ANTHROPIC_API_KEY", ""), "anthropic-version": "2023-06-01",
                                          "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def summarise(question, resp, transport=None):
    """Returns dict(text, model) or dict(rejected=reason) or None when switched off."""
    if transport is None and not enabled():
        return None
    src = source_text(question, resp)
    try:
        out = (transport or _post)(dict(model=model_name(), max_tokens=300, system=SYSTEM,
                                        messages=[dict(role="user", content="ANSWER:\n" + src)]))
        text = "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text").strip()
    except Exception as e:                                   # no internet, bad key, timeout ... the normal answer still stands
        return dict(rejected=f"LLM not reachable ({type(e).__name__})")
    if not text:
        return dict(rejected="empty reply")
    ok, bad = check(text, src)
    if not ok:
        return dict(rejected="the summary contained numbers that are not in the verified answer: " + ", ".join(bad[:5]))
    return dict(text=text, model=model_name())

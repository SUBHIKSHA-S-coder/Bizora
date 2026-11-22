"""BIZORA Phase 9 - Tamil and Tanglish questions.

Questions in Tamil script or Tanglish (Tamil written in English letters) are rewritten word-by-word into the English
words the assistant was trained on, e.g.
    "indha maasam sales evlo?"          -> "this month sales how much"
    "இன்றைய விற்பனை எவ்வளவு?"            -> "today sales how much"
    "potato eppo theerum"               -> "potato when run out"
Answers stay in English. The rewritten question is shown under "How I answered", so a wrong reading is visible.
Only words in these lists are understood - anything else in Tamil script is dropped, never guessed.
"""
import re

TAMIL_CHARS = re.compile(r"[஀-௿]")

# Tamil script: stems matched anywhere in a word (Tamil adds suffixes: விற்பனை, விற்பனையை, விற்பனையில் ...). Longest first.
TAMIL = {
    "இன்றைய": "today", "இன்று": "today", "இன்னைக்கு": "today", "நேற்று": "yesterday", "நேத்து": "yesterday",
    "இந்த மாதம்": "this month", "இந்த மாசம்": "this month", "கடந்த மாதம்": "last month", "போன மாதம்": "last month", "போன மாசம்": "last month",
    "அடுத்த மாதம்": "next month", "அடுத்த மாசம்": "next month", "இந்த வாரம்": "this week", "கடந்த வாரம்": "last week", "போன வாரம்": "last week",
    "அடுத்த வாரம்": "next week", "அக்டோபர்": "october", "செப்டம்பர்": "september", "ஆகஸ்ட்": "august", "நவம்பர்": "november",
    "விற்பனை": "sales", "விற்ற": "sold", "விற்கும்": "sells", "வருவாய்": "revenue",
    "யாருக்கு": "who", "யாரு": "who", "ஆர்டர": "order", "எவ்வளவு": "how much", "எத்தனை": "how many", "யார்": "who", "எந்த": "which", "எது": "which", "என்ன": "what", "எப்போது": "when",
    "லாபம்": "profit", "நஷ்டம்": "loss", "இலாபம்": "profit",
    "இருப்பு": "stock", "ஸ்டாக்": "stock", "சரக்கு": "stock", "குறைவான": "low", "குறைவாக": "low", "குறைவு": "low",
    "நிலுவையில்": "pending", "நிலுவை": "outstanding", "பாக்கி": "pending", "பணம்": "payment", "தொகை": "amount", "கொடுக்க வேண்டும்": "owe",
    "வாடிக்கையாளர்": "customer", "பொருள்": "product", "தயாரிப்பு": "product", "முதல்": "top", "டாப்": "top", "ஆர்டர்": "order",
    "வாங்க வேண்டிய": "should purchase", "வாங்க வேண்டும்": "should purchase", "கொள்முதல்": "purchase", "சப்ளையர்": "supplier",
    "உற்பத்தி": "production", "வீணான": "wastage", "வீண்": "wastage", "ஜிஎஸ்டி": "gst", "ஜி.எஸ்.டி": "gst", "வரி": "gst",
    "கணிப்பு": "forecast", "முன்னறிவிப்பு": "forecast", "தீர்ந்துவிடும்": "run out", "தீரும்": "run out", "அதிகம்": "most", "அதிக": "most",
    "முறுக்கு": "murukku", "மிக்சர்": "mixture", "மிக்ஸர்": "mixture", "சிப்ஸ்": "chips", "உருளைக்கிழங்கு": "potato", "வாழைக்காய்": "banana",
    "மைசூர் பாக்": "mysore pak", "லட்டு": "laddu", "எண்ணெய்": "oil", "கடலை மாவு": "besan", "அரிசி மாவு": "rice flour", "சர்க்கரை": "sugar",
    "நெய்": "ghee", "வணக்கம்": "hello", "நன்றி": "thanks", "உதவி": "help",
    "நீக்கு": "delete", "அழி": "delete", "மாற்று": "change", "ரத்து": "cancel", "கடவுச்சொல்": "password",
}

# Tanglish: whole words / phrases (word boundaries). Longest first.
TANGLISH = {
    "indha maasam": "this month", "intha maasam": "this month", "indha masam": "this month", "intha masam": "this month",
    "pona maasam": "last month", "pona masam": "last month", "kadandha maasam": "last month",
    "adutha maasam": "next month", "adutha masam": "next month", "aduththa maasam": "next month",
    "indha vaaram": "this week", "intha varam": "this week", "pona vaaram": "last week", "pona varam": "last week",
    "adutha vaaram": "next week", "adutha varam": "next week",
    "eppo theerum": "when will run out", "eppo mudiyum": "when will run out", "eppo theernthidum": "when will run out",
    "enna vaanganum": "what should i purchase", "enna vanganum": "what should i purchase", "ethu vaanganum": "what should i purchase",
    "kaasu varanum": "pending payment", "panam varanum": "pending payment", "evlo kudukkanum": "how much do we owe", "evlo tharanum": "how much owe",
    "stock kammiya": "low stock", "stock kammi": "low stock",
    "inniku": "today", "innaiku": "today", "innikku": "today", "innaikku": "today", "indru": "today",
    "nethu": "yesterday", "netru": "yesterday", "nethiku": "yesterday",
    "evlo": "how much", "evvalavu": "how much", "evalavu": "how much", "yevlo": "how much", "ethana": "how many", "ethanai": "how many",
    "yaarukku": "who", "yaaru": "who", "yaar": "who", "enna": "what", "endha": "which", "entha": "which", "ethu": "which", "eppo": "when",
    "virpanai": "sales", "vithathu": "sold", "vithom": "sold", "vikkudhu": "sells", "vikkuthu": "sells",
    "labam": "profit", "laabam": "profit", "laabham": "profit", "nashtam": "loss",
    "kammiya": "low", "kammi": "low", "kuraiva": "low", "korachal": "low", "sarakku": "stock",
    "baaki": "pending", "bakki": "pending", "nilluvai": "outstanding", "kaasu": "payment", "panam": "payment", "thogai": "amount", "kadan": "dues",
    "vaanganum": "purchase", "vanganum": "purchase", "vaangu": "purchase", "vaanga": "purchase",
    "utpathi": "production", "urpathi": "production", "senjom": "produced", "vari": "gst",
    "adhigam": "most", "adhiga": "most", "athigam": "most", "romba": "most", "kanippu": "forecast", "theerum": "run out",
    "urulaikizhangu": "potato", "urulai": "potato", "ennai": "oil", "ennei": "oil", "vazhakkai": "banana", "vazhaikkai": "banana",
    "kadalai maavu": "besan", "arisi maavu": "rice flour", "sakkarai": "sugar", "sarkkarai": "sugar", "nei": "ghee", "ney": "ghee",
    "nilakadalai": "peanuts", "verkadalai": "peanuts", "milagai podi": "chilli powder", "molaga podi": "chilli powder",
    "vanakkam": "hello", "nandri": "thanks",
    "irukku": "have", "irukka": "have", "iruku": "have", "appo": "what about", "apram": "what about", "adhe": "same", "athe": "same",
}
# Tanglish filler words that carry no meaning for the question
FILLER = {"aa", "ah", "la", "le", "ku", "kku", "da", "di", "pa", "ma", "nu", "ga", "illa", "dhaan",
          "pannunga", "pannu", "panna", "panni", "pannidu", "sollu", "sollunga", "kaattu", "kaatu", "varum", "varuma", "aagum", "aachu", "ennoda", "namma", "ellam", "konjam", "sollunga"}
WRITE_TANGLISH = re.compile(r"\b(delete|remove|cancel|change|update|approve|edit|modify)\s+(pannu|pannunga|pannidu|panni|panna|seiy|sei)\b", re.I)

_TAMIL_KEYS = sorted(TAMIL, key=len, reverse=True)
_TANGLISH_RE = re.compile(r"\b(" + "|".join(re.escape(k) for k in sorted(TANGLISH, key=len, reverse=True)) + r")\b", re.I)


def normalise(text):
    """Returns (english_text, language, changed). language is 'english', 'tanglish' or 'tamil'."""
    original = text or ""
    t = original.lower()
    language = "english"
    if TAMIL_CHARS.search(t):
        language = "tamil"
        for k in _TAMIL_KEYS:
            if k in t:
                t = t.replace(k, f" {TAMIL[k]} ")
        t = TAMIL_CHARS.sub(" ", t)                     # Tamil words we do not know are dropped, never guessed
    hits = _TANGLISH_RE.findall(t)
    if hits:
        language = "tamil" if language == "tamil" else "tanglish"
        t = _TANGLISH_RE.sub(lambda m: TANGLISH[m.group(1).lower()], t)
    if language != "english":                          # filler words are only dropped once the question is known to be Tamil/Tanglish
        t = " ".join(w for w in t.split() if w.strip("?.!,") not in FILLER)
    t = re.sub(r"\s+", " ", t).strip()
    return t, language, t != re.sub(r"\s+", " ", original.lower()).strip()


def write_in_tamil(text):
    return bool(WRITE_TANGLISH.search(text or ""))

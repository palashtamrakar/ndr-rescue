# Pulls pincode, landmark and first address line out of a reply. Runs locally, so addresses never reach an AI company.
import re
import unicodedata

PHONE = re.compile(r"(?<![\d/-])(?:\+?91[ -]?|0)?[6-9]\d{4}[ -]?\d{5}(?!\d)")  # never part of an address
NUM = re.compile(r"(?<!\d)\d(?:[ \-]?\d){3,}(?!\d)")
BEFORE = r"near(?: ?by\b| to\b)?|\bnr|opp(?:osite|\.)?|behind|beside|next to|landmark(?: is\b| hai\b)?[: ]*|in front of"  # cue, then the place
AFTER = r"ke (?:paas|pass|samne|saamne|peeche|bagal(?: me(?:in)?)?)|के (?:पास|सामने|पीछे|बगल में)|அருகில்|பக்கத்தில்|பக்கத்துல|எதிரில்|பின்னால்|(?:ku )?pakk?ath?(?:u)?la|arugil|kitta|(?:ku )?ethir(?:il|la)|ke near"  # place, then the cue
LEAD = re.compile(
    r"^(?:.*?\b(?:address|number|no)\b|\W*(?:मेरा |यह )?पता|\W*(?:என் )?முகவரி)[^.:।]*?(?:wrong|galat|गलत|தவறு|missing|incomplete|thappu|change|badal\w*|full address)[^.:।]*[.:।]\s*|^(?:it is|(?:please |pls )?(?:send|deliver|bring|ship)(?: (?:it|this|(?:the |my )?parcel))? (?:to|at)|(?:(?:my|the|new|full|naya|mera) )*address\b(?: is\b| hai\b)?:?|पूरा पता:?|முழு முகவரி:?)\s*",
    re.I,
)

_OURS = r"(?:(?:my|the|our|this|delivery|shipping|mera|meri|apna|en|enga) )*address"
ASK_CHANGE = re.compile(  # "please change my address to 14 Lake Road": the request is not part of the street
    rf"^\W*(?:(?:please|pls|kindly|i want to|can you|you can) )*(?:(?:change|update|correct|edit) {_OURS} (?:to|as|with)\b"
    rf"|{_OURS} (?:ko )?(?:change|update|correct|badal|maath?u\w*|matth?u\w*)(?: (?:kar(?:ke|na|do|o)?|do|dijiye|pann?\w*|to))*\b"
    r"|(?:मेरा |यह )?पता (?:बदल|अपडेट|चेंज)\S*(?: (?:कर|करके|दो|करो|दीजिए|लो))*"
    r"|(?:என் )?(?:முகவரியை|முகவரி|அட்ரஸ்|அட்ரஸை) (?:மாற்று\S*|மாத்து\S*|மாத்தி\S*))\s*[:,.-]*\s+(?=\S)",
    re.I,
)
_CALL = r"(?:call|phone|ring|कॉल|फोन|फ़ोन|கால்|போன்)"
WISH = re.compile(  # "... near SBI call before coming": a wish, not part of the landmark
    rf"[\s,.]+(?:(?:and|also|please|pls|just|kindly) )*(?:{_CALL}(?: (?:me|us|him|her|on|this|number|\d[\d -]{{8,13}}\d))*"
    r" (?:before|when|while|once|after)\b[^,;\n]*?"
    rf"|(?:aane|ane|nikalne|आने) (?:se|से) (?:pehle|pahle|पहले) {_CALL}[^,;\n]*?"
    rf"|(?:varum ?(?:bodhu|pothu|munnadi)|vara munnadi|வரும்போது|வரும்முன்|வர முன்னாடி) {_CALL}[^,;\n]*?)"
    r"(?=\s*(?:[,;\n]|\d{6}\b|$))",
    re.I,
)
END = re.compile(
    r"[\s,.!]+(?:thank ?(?:you|u)(?: (?:so|very) much)?|thanks|please|pls|dhanyavaa?d|shukriya|nand?ri|kar ?do|kar dijiye"
    r"|pann?unga|धन्यवाद|शुक्रिया|कर दो|कर दीजिए|நன்றி|பண்ணுங்க)[\s,.!]*$",
    re.I,
)


def without_wish(text: str) -> str:
    """The same text without what surrounds the address: "change my address to", "call before coming", "thanks"."""
    text = WISH.sub("", ASK_CHANGE.sub("", text, count=1))
    return END.sub("", text)


# The labels of our own question, copied back: "House number and street: 12 MG Road".
LABEL = re.compile(
    r"^(?:no|sorry|actually|nahi|नहीं|இல்லை)?\W*(?:my |the |new |correct )*"
    r"(?:(?:house|flat|door|plot)(?: ?(?:number|no))?(?: (?:and|aur) street)?|street|ghar ka number|makaan number"
    r"|मकान नंबर(?: और गली)?|வீட்டு எண்|veetu number)\s*(?::|=|\bis\b)\s*",
    re.I,
)
STREET = re.compile(  # words that make a line without a number part of the house line, and not a landmark
    r"\b(?:road|rd|street|str|lane|gali|galli|marg|cross|main|nagar|colony|layout|enclave|avenue|society|apartments?|apts?"
    r"|residency|residences?|heights|towers?|villas?|complex|chambers|sector|phase|salai|theru|veedhi|puram|mohalla|chawl)\b"
    r"|रोड|सड़क|गली|नगर|मार्ग|कॉलोनी|कालोनी|अपार्टमेंट|सोसा[इय]टी|मोहल्ला|சாலை|தெரு|ரோடு|நகர்|காலனி|அபார்ட்மெண்ட்|வீதி",
    re.I,
)
SHORT_FORMS = set(  # a full stop after these is not the end of a part: "12 Smt. Indira Marg"
    "dr st mt mr mrs ms smt shri sri shree sh prof col gen capt maj lt sgt pt ch no nos opp nr rd ave blvd apt apts bldg"
    " fl flr hno h.no sec ph ext extn jn jr sr govt pvt ltd co dist tal vill po ps dept univ hosp stn mkt ngr soc".split()
)
_STOPS = re.compile(r"(\S+?)\.\s")
OLD_PIN = re.compile(r"\b(?:not|old|purana|purani|wrong|galat|pehle|pazhaya)\b(?: \w+){0,2}\W*$|(?:नहीं|पुराना|பழைய)\W*$", re.I)
LEFT_OVER = re.compile(r"^(?:(?:or|not|but|old|new|and|ya|aur|purana|naya|ph|phone|mob|mobile|cell|call|contact|no|is|\+)\W*)+$", re.I)
TAIL = re.compile(r"\s+(?:(?:or|not|but|ph|phone|mob|mobile|cell|call|contact)\W*|\+)+$", re.I)
FILLER = re.compile(r"^(?:no|sorry|actually|yes|ok|not \d+\w*|nahi|haan|नहीं|हाँ|இல்லை|ஆம்)$", re.I)


POLITE = re.compile(  # "please 14 Lake Road": not the name of a house
    r"^\W*(?:(?:please|pls|plz|plis|kindly|dayavu senju|कृपया|कृपा करके|प्लीज़|प्लीज|தயவு ?செய்து|ப்ளீஸ்|பிளீஸ்)[\s,:.-]+)+", re.I
)


def digits(t):
    return "".join(
        str(unicodedata.digit(c)) if c.isdigit() and unicodedata.digit(c, None) is not None else c
        for c in unicodedata.normalize("NFKC", t)
    )


def _oh_for_zero(m: re.Match) -> str:
    return re.sub("[oO]", "0", m[0])


def _full_stops(t: str) -> str:
    """ "Lake Road. Near the park" is two parts, "12 Smt. Indira Marg" is one."""

    def one(m: re.Match) -> str:
        word = m[1].casefold()
        letters = re.sub(r"[^\w.]", "", word)
        initials = re.fullmatch(r"(?:[^\W\d_]\.)*[^\W\d_]", letters)  # "K.R. Road"
        return m[0] if letters in SHORT_FORMS or initials else f"{m[1]}, "

    return _STOPS.sub(one, t)


def extract(text):
    t = re.sub(r"\s*\n\s*", ", ", digits(text).strip())
    t = re.sub(r"\b(opp|nr)\.\s+", r"\1 ", re.sub(r"\s+", " ", t), flags=re.I).strip()
    t = re.sub(r"\b[1-9oO](?=[\doO]{5}\b)(?=[oO]*\d)[\doO]{5}\b", _oh_for_zero, t)  # "6OOO4O"
    t = POLITE.sub("", PHONE.sub(" , ", t).strip(" ,"))
    out = dict(line1=None, landmark=None, pincode=None, rejected=None, problem=None, street=None)
    c = []
    for m in NUM.finditer(t):
        start, d = m.start(), re.sub(r"\D", "", m[0])
        behind = re.search(r"[ ]([1-9]\d{2} ?\d{3})$", m[0])
        if 7 <= len(d) <= 9 and behind:  # "Lake Road 12 600040": a house number and a pincode
            start, d = start + behind.start(1), behind[1].replace(" ", "")
        cue = bool(
            re.search(r"pin ?(?:code)?\W*(?:is|hai|no)?\W*$|பின்கோடு\W*$|पिन ?कोड\W*$", t[:start], re.I)
        )
        c.append((cue, len(d) == 6 and d[0] != "0", d, (start, m.end())))
    p = [x for x in c if x[1]]
    # 5 or 7 digits, or 6 that start with 0, are a pincode with a mistake in it. Say so, and keep it out of the street
    short = [x for x in c if not x[1] and (x[0] or 5 <= len(x[2]) <= 7) and len(x[2]) <= 8]
    if len({x[2] for x in p}) > 1:  # "not 600040 but 600042"
        p = [x for x in p if not OLD_PIN.search(re.sub(r"\d", "", t[: x[3][0]]))] or p
    cued = p  # two different valid pincodes: never guess, ask
    if len({x[2] for x in cued}) == 1:
        out["pincode"] = cued[0][2]
    elif len({x[2] for x in cued}) > 1:
        out["problem"] = "two pincodes"
    if not out["pincode"] and short and not out["problem"]:
        out["rejected"] = short[0][2]
        out["problem"] = "bad pincode"
    s = t
    for x in sorted((x for x in c if x[1] or x in short or len(x[2]) >= 8), key=lambda x: -x[3][0]):
        s = s[: x[3][0]] + s[x[3][1] :]
    s = re.sub(r"(?:,?\s*)\b(?:pin ?code|pin)\b\W*(?:is|hai|no)?\W*|பின்கோடு|पिन ?कोड", " , ", s, flags=re.I)
    for _ in range(3):
        s = LEAD.sub("", s.strip())
    P = [q.strip(" .।-:") for q in re.split(r"[,;\n]", _full_stops(s + " "))]
    P = [TAIL.sub("", q).strip(" .।-:+") for q in P if q and not LEFT_OVER.match(q)]
    P = [LABEL.sub("", q) for q in P if q and not FILLER.match(q)]
    keep = []
    for q in P:
        a = re.search(rf"(?:^|\s)(?:{BEFORE})\s*(.+)$", q, re.I)
        b = re.search(rf"^(.+?)\s*(?:{AFTER})(?:\s|$)", q, re.I)
        if b and not out["landmark"]:
            out["landmark"] = b[1].strip()
        elif a and not out["landmark"]:
            out["landmark"] = a[1].strip(" :")
            h = q[: a.start()].strip()
            if h:
                keep.append(h)
        else:
            keep.append(q)
    line = ", ".join(keep).strip(" ,")
    out["line1"] = line if re.search(r"\d", line) else None
    if not out["line1"] and STREET.search(line):
        out["street"] = line  # "Rose Apartments, MG Road": belongs to a house number that came before or comes next
    out["missing"] = [k for k in ("line1", "landmark", "pincode") if not out[k]]
    return out

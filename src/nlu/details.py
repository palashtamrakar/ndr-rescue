# Pulls pincode, landmark and first address line out of a reply. Runs locally, so addresses never reach an AI company.
import re
import unicodedata

NUM = re.compile(r"(?<!\d)\d(?:[ \-]?\d){3,}(?!\d)")
BEFORE = r"near(?:by| to)?|\bnr|opp(?:osite|\.)?|behind|beside|next to|landmark(?: is| hai)?[: ]*|in front of"  # cue, then the place
AFTER = r"ke (?:paas|pass|samne|saamne|peeche|bagal(?: me(?:in)?)?)|के (?:पास|सामने|पीछे|बगल में)|அருகில்|பக்கத்தில்|பக்கத்துல|எதிரில்|பின்னால்|(?:ku )?pakk?ath?(?:u)?la|arugil|kitta|(?:ku )?ethir(?:il|la)|ke near"  # place, then the cue
LEAD = re.compile(
    r"^(?:.*?\b(?:address|number|no)\b|\W*(?:मेरा |यह )?पता|\W*(?:என் )?முகவரி)[^.:।]*?(?:wrong|galat|गलत|தவறு|missing|incomplete|thappu|change|badal\w*|full address)[^.:।]*[.:।]\s*|^(?:it is|(?:please |pls )?(?:send|deliver|bring|ship)(?: (?:it|this|(?:the |my )?parcel))? (?:to|at)|(?:(?:my|the|new|full|naya|mera) )*address\b(?: is\b| hai\b)?:?|पूरा पता:?|முழு முகவரி:?)\s*",
    re.I,
)


# The labels of our own question, copied back: "House number and street: 12 MG Road".
LABEL = re.compile(
    r"^(?:no|sorry|actually|nahi|नहीं|இல்லை)?\W*(?:my |the |new |correct )*"
    r"(?:(?:house|flat|door|plot)(?: ?(?:number|no))?(?: (?:and|aur) street)?|street|ghar ka number|makaan number"
    r"|मकान नंबर(?: और गली)?|வீட்டு எண்|veetu number)\s*(?::|=|\bis\b)\s*",
    re.I,
)
FILLER = re.compile(r"^(?:no|sorry|actually|yes|ok|not \d+\w*|nahi|haan|नहीं|हाँ|இல்லை|ஆம்)$", re.I)


def digits(t):
    return "".join(
        str(unicodedata.digit(c)) if c.isdigit() and unicodedata.digit(c, None) is not None else c
        for c in unicodedata.normalize("NFKC", t)
    )


def extract(text):
    t = re.sub(r"\s*\n\s*", ", ", digits(text).strip())
    t = re.sub(r"\b(opp|nr|no)\.\s+", r"\1 ", re.sub(r"\s+", " ", t), flags=re.I).strip()
    out = dict(line1=None, landmark=None, pincode=None, rejected=None, problem=None)
    c = []
    for m in NUM.finditer(t):
        d = re.sub(r"\D", "", m[0])
        cue = bool(
            re.search(r"pin ?(?:code)?\W*(?:is|hai|no)?\W*$|பின்கோடு\W*$|पिन ?कोड\W*$", t[: m.start()], re.I)
        )
        c.append((cue, len(d) == 6 and d[0] != "0", d, m))
    p = [x for x in c if x[1]]
    short = [x for x in c if not x[1] and (x[0] or len(x[2]) == 5) and len(x[2]) <= 7]
    cued = p  # two different valid pincodes: never guess, ask
    if len({x[2] for x in cued}) == 1:
        out["pincode"] = cued[0][2]
    elif len({x[2] for x in cued}) > 1:
        out["problem"] = "two pincodes"
    if not out["pincode"] and short and not out["problem"]:
        out["rejected"] = short[0][2]
        out["problem"] = "bad pincode"
    s = t
    for x in sorted((x for x in c if x[1] or x in short or len(x[2]) >= 10), key=lambda x: -x[3].start()):
        s = s[: x[3].start()] + s[x[3].end() :]
    s = re.sub(r"(?:,?\s*)\b(?:pin ?code|pin)\b\W*(?:is|hai|no)?\W*|பின்கோடு|पिन ?कोड", " , ", s, flags=re.I)
    for _ in range(3):
        s = LEAD.sub("", s.strip())
    P = [q.strip(" .।-:") for q in re.split(r"[,;\n]|\.\s", s)]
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
    out["missing"] = [k for k in ("line1", "landmark", "pincode") if not out[k]]
    return out

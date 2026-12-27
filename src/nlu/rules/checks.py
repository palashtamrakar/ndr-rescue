# The original rules plus narrow checks learned from the extra_data TRAINING rows.
# Each check only turns a booking-type reading into a safe one, or adds a missed "stop". No stop rule is loosened.
import re

from . import base as _b

_r = lambda p: re.compile(p, re.I)
STOP = _r(
    r"\bstop (calling|messaging|texting|spamming|sms)\b|\bstop\b.{0,20}\bspam|consistently getting spam"
)
CANCELLED = _r(
    r"cancel+ed (by|from|my|the|without)|(was|is|been|got|get|auto|abruptly|successful order|why .{0,20}) ?cancel+|cancell?ation (fee|charge|option|policy)|(not|dont|don.t) (auto )?cancel|cancel.{0,30}without (my|any)|why.{0,30}cancel|how did .{0,20}cancel"
)
MONEY = _r(r"refund|charge|fee\b|fees\b")
NOTADDR = _r(
    r"\baddress(ed|ing)\b|email|restaurant|\bwarranty\b|kilomet|based on your location|where is|tracking|#\w+ #\w+|(your|company|business|registered|restaurant'?s?) address|unserviceable"
)
PINQ = _r(
    r"(\b(do|can|will|are|is)\b.{0,25}\b(deliver|available|service|serviceable|possible)|serviceable|availab|check).{0,40}\b(pin ?code|pin|\d{6})\b|\b(pin ?code|\d{6})\b.{0,30}(serviceable|availab|deliver(y|able)? (hai|hoga|possible|available))"
)
PRAISE = _r(
    r"\b(good|nice|great|best|excellent|polite)\b.{0,25}\b(service|agent|person|parson|girl|talk|job|support|work|working)\b|resolved my|\b(agent|parson|person) (was|is) (so |very )?(good|polite|nice)|so+ nice"
)
GREETING = _r(
    r"^\W*(hello|hi|good (morning|evening|afternoon)|han good|namaskar)\b.{0,25}(bolie|kaun|evening|morning|sir|maam|service)\W*$"
)
PAIDQ = _r(r"payment (method|related|gateway|concern|details)|mode of payment|payment (kia|kar di)")
LATE = _r(
    r"not (yet )?delivered|(today|tomorrow).{0,40}(disappoint|worst|pathetic|lost|loyal)|(disappoint|worst|pathetic|lost).{0,40}(today|tomorrow)|you ordered|thanks for bringing|without failure"
)
NOWORRY = _r(
    r"^\W*(paravala\W+)?ka+valai?\W+(illai?|ila|ille)\W*$|^\W*கவலை\s*(இல்ல|இல்லை)\W*$"
)  # "I don't mind", not "no"
SEEYOU = _r(
    r"^\W*(ok(ay)?\W+|seri\W+|sari\W+)?(apram|aprom|apparam|aparam|appuram|apuram)\W+pa+k+ala+m\W*$"
)  # "see you later", not a new time
FORDAYS = _r(
    r"(\b\d+|\b(rendu|re[nd]+u|moonu|munu|naalu|nalu|anju|aaru|pathu|konja|konjam)\b|ரெண்டு|இரண்டு|மூணு|மூன்று|நாலு|நான்கு|அஞ்சு|ஐந்து|ஆறு|பத்து|கொஞ்ச)\s*(na+l+ai?k+u|na+l+i[kq]*u|நாளைக்கு)"
)  # "for three days", not "tomorrow"
_C = r"(?:cancel+|cancell?ation|return|refund|wapas|vapas|vaapas|reject|कैंसल|कैंसिल|कैन्सल|रद्द|वापस|रिटर्न|கேன்சல்|கேன்ஸல்|ரத்து|ரிட்டர்ன்|ரிட்டன்|திருப்பி)"
NOTCANCEL = _r(
    r"(?:\b(?:not|never|dont|didnt|no need to)|n['’]t)\s+(?:(?:please|want|wanna|going|gonna|to|do|said|asked|say|ask|have)\s+){0,3}(?:cancel|return|refus|reject|send (?:it |this |the \w+ |my \w+ )?back)|"
    + _C
    + r"\s*(?:(?:kar\w*|bhej\w*|le\w*|कर\w*|भेज\S*|ले\S*)\s+)?(?:mat|na kar\w*|मत|ना? कर\S*)(?:\s|$|[.,!])|(?:mat|मत)\s+"
    + _C
    + "|"
    + _C
    + r"\s*(?:panna|panni|pannida|seiya|anuppa|பண்ண|செய்ய|அனுப்ப)?\s*(?:vendam|venam|vena|venda|vendaam|koodadhu|koodathu|வேண்டாம்|வேணாம்|கூடாது)|"
    + _C
    + r"\s*(?:pan+a[dt]h\S*|panni[dt]a[dt]h\S*|anuppa[dt]h\S*|பண்ணாத\S*|பண்ணிடாத\S*|செய்யாத\S*|அனுப்பாத\S*)"
)  # "don't cancel" is the opposite of refusing
_SAID = r"(?:sa(?:y|id)|told|tell|asked|ask|mentioned)"
_VENDAM = r"(?:v[ae]nd?a+m|வேண்டாம்|வேணாம்)"
DENIED = _r(  # "I never said I don't want it", "maine mana nahi kiya": the refusal the courier reported is wrong
    r"\b(?:never|did ?n'?t|did not|have ?n'?t|have not|had ?n'?t|not|who)\s+(?:ever\s+)?" + _SAID + r"\b.{0,20}"
    r"\b(?:no\b|not\b|do ?n'?t|did ?n'?t|refus|cancel|reject|return)"
    r"|\b(?:never|did ?n'?t|did not|have ?n'?t|have not|who)\s+(?:ever\s+)?(?:refus|reject|cancel)"
    r"|\b(?:mana|refuse|reject|cancel|return|wapas) (?:karne ko |karne ke liye )?(?:nahi+|nhi|nahin) (?:ki?ya|kia|ki|kari|bola|boli|kaha|kahi)\b"
    r"|\b(?:nahi+|nhi|nahin|kab) (?:kaha|kahi|bola|boli)\b.{0,25}\b(?:nahi+|nhi|nahin|mat|cancel|return|wapas|mana)\b"
    r"|(?:मना|रिजेक्ट|कैंसल|कैंसिल|रिटर्न|वापस)(?: करने को)? (?:नहीं|नही) (?:किया|की|कहा|बोला|बोली)"
    r"|(?:नहीं|नही|कब) (?:कहा|कही|बोला|बोली).{0,25}(?:नहीं|नही|मत|कैंसल|कैंसिल|वापस|मना)"
    r"|" + _VENDAM + r"\s?(?:nu|னு|ன்னு|என்று)?\s(?:naa?n\s|நான்\s)?(?:soll?(?:ala|avillai|ave ?ill\w*)\b|சொல்ல(?:ல|வில்லை|வே இல்ல\S*)?(?=\W|$))"
    r"|\b(?:cancel|refuse|reject|return) (?:pannala|pannavillai|pannave ?ill\w*|seiyala)\b"
    r"|(?:கேன்சல்|ரத்து|ரிட்டர்ன்) (?:பண்ணல|பண்ணவில்லை|பண்ணவே இல்ல\S*|செய்யல|செய்யவில்லை)"
)
_TADAY = r"(?:inn?ai?kk?u|indru|naa?lai?kk?u|naalai|இன்னைக்கு|இன்னிக்கு|இன்று|நாளைக்கு|நாளை)"
NOTTHATDAY = _r(  # "no need to come today" is about the day, not about the parcel
    r"\b(?:no need|not necessary|need not|do ?n'?t need) (?:to |for )?(?:come|coming|deliver\w*|send\w*|bring\w*)\b"
    r"(?: (?:it|here|me|home|on))* (?:today|tomorrow|tonight|now|this week|\w+day)\b"
    r"|\b(?:aaj|kal|abhi) (?:\w+ )?(?:aane|bhejne|lane|laane|deliver\w* karne) ki (?:koi )?(?:z|j)a?ro*r+a*t (?:nahi+|nhi|nahin)\b"
    r"|(?:आज|कल|अभी) (?:\S+ )?(?:आने|भेजने|लाने|डिलीवर करने) की (?:कोई )?(?:ज़रूरत|जरूरत) (?:नहीं|नही)"
    r"|" + _TADAY + r" (?:vara|anuppa|kondu vara|வர|அனுப்ப|கொண்டு வர) (?:" + _VENDAM + r"|theva\w* ?ill\w*|தேவையில்ல\S*)"
)
_OF = r"(?:\s+(?:the|my|this|that|ye|yeh|mera|meri|ko|ka|wala|request|pickup|order|को|का|मेरा))*\s+"
_RET = r"(?:returns?|wapsi|vapsi|रिटर्न|वापसी|ரிட்டர்ன்|ரிட்டன்)"
_UNDO = r"(?:cancel+|cancell?ation(?: of)?|undo|withdraw|revoke|कैंसल|कैंसिल|कैन्सल|रद्द|கேன்சல்|கேன்ஸல்|ரத்து)"
UNDORETURN = _r(rf"(?:^|\W){_UNDO}{_OF}{_RET}(?=\W|$)|(?:^|\W){_RET}{_OF}{_UNDO}(?=\W|$)")  # keep the parcel, or refuse it?
RETURNQ = _r(  # questions about a return, often written without a question mark
    r"\b(?:how|if|agar|kaise|kese|kaisa|epp?[ai]?di|kya|kitn[aei]|yen|enn?a|evv?alavu|charges?|fees?|free|refund|money|paisa|paise)\b"
    r"|^\W*(?:yes |ok |but )*(?:is|are|do|does|did|can|could|should|will|would|shall|must|may)\s+(?:i|it|you|we|the|this|there|that)\b"
    r"|^\W*en\s|\b\w+(?:num|nu|la|ka|lam)a\W*$"
    r"|कैसे|अगर|क्या|कितन|पैसे|पैसा|शुल्क|எப்படி|என்ன|எவ்வளவு|பணம்|கட்டணம்|\S(?:ணுமா|லாமா|க்கா|ங்களா)(?=\W|$)"
)
TOME = _r(  # "yes send it to me", "send it again": wants the parcel, and "send" alone is a yes to sending it back
    r"\b(?:(?:to|for) (?:me|us|my \w+)|home|again|once more|mujhe|hume|mere (?:ghar|paas)|ghar|phir se|fir se|dobara"
    r"|enakk?u|engalukk?u|veetu?kk?u|marupadi(?:yum)?|thirumbavum)\b"
    r"|मुझे|हमें|घर|फिर से|दोबारा|எனக்கு|எங்களுக்கு|வீட்டுக்கு|மறுபடி|மீண்டும்"
)
SLOTSWAP = _r(r"cancel\W+(?:the |that |my |this )?(?:\w+ )?(?:slot|timing|time|morning|evening|afternoon)\b")


def predict(text):
    p = _b.predict(text)
    a = p["act"]
    t = text.replace("\u2019", "'")
    n = None
    if a == "refuse_delivery" and (NOTCANCEL.search(t) or SLOTSWAP.search(t)):
        k = _b.Msg(text)
        d, s = _b._day(k), _b._slot(k)
        return (
            {"act": "request_slot", "day": d, "slot": s}
            if d not in (None, "PAST") and not SLOTSWAP.search(t)
            else {"act": "unclear", "day": None, "slot": None}
        )
    if a == "refuse_delivery" and (DENIED.search(t) or NOTTHATDAY.search(t) or UNDORETURN.search(t)):
        return {"act": "unclear", "day": None, "slot": None}
    if p["day"] == "TOMORROW" and FORDAYS.search(t):
        return {"act": "unclear", "day": None, "slot": None}
    if a != "opt_out" and STOP.search(t):
        n = "opt_out"
    elif a == "refuse_delivery" and re.search(r"^\W*the+va+i?\W*il+ama\W*$", t, re.I):
        n = "unclear"  # "unnecessarily"
    elif a == "deny" and NOWORRY.search(t):
        n = "confirm"
    elif a == "request_slot" and SEEYOU.search(t):
        n = "off_topic"
    elif a == "refuse_delivery" and CANCELLED.search(t):
        n = "ask_concession" if MONEY.search(t) else "off_topic"
    elif a == "fix_address" and PINQ.search(t):
        n = "delivery_question"
    elif a == "fix_address" and NOTADDR.search(t):
        n = "off_topic"
    elif a in ("confirm", "request_slot", "deny") and PRAISE.search(t):
        n = "off_topic"
    elif a == "confirm" and GREETING.search(t):
        n = "off_topic"
    elif a == "pay_online" and PAIDQ.search(t):
        n = "off_topic"
    elif a == "request_slot" and LATE.search(t):
        n = "delivery_question" if re.search(r"deliver", t, re.I) else "off_topic"
    return p if n is None else {"act": n, "day": None, "slot": None}

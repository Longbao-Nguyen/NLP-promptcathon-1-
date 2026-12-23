#!/usr/bin/env python3
"""
Hậu xử lý địa chỉ: nối lại số nhà mà CRF bỏ sót.
Tập huấn luyện chỉ có 4 số nhà khác nhau nên CRF hay cắt "3 Lê Lợi Huế" thành "Lê Lợi Huế".
"""

import re
import unicodedata

# 12 | 12A | 45/12 | 22/2B
_NUM = r"\d{1,4}[A-Za-z]?(?:/\d{1,4}[A-Za-z]?)*"
_UNIT = r"(?:số nhà|so nha|số|so|hẻm|hem|ngõ|ngo|ngách|ngach|kiệt|kiet|tổ|đường số|duong so)"
_HOUSE = rf"(?:{_UNIT}\s*)*{_NUM}(?:,?\s+{_UNIT}\s*{_NUM})*(?:\s+(?:đường|duong|phố))?"
HOUSE_BEFORE_RE = re.compile(rf"(?<![\w/.])({_HOUSE})\s+$", re.IGNORECASE)
# "hẻm" đứng trước địa chỉ đã bắt đầu bằng số: "hẻm" + "27 Lý Thường Kiệt"
UNIT_BEFORE_RE = re.compile(rf"(?<!\w)({_UNIT})\s+$", re.IGNORECASE)
_CUE = r"(?:địa chỉ|dia chi|đ/c|đc|dc|giao|ship|gửi|gui|về|tới|đến|tại|ở|nhận hàng|nhà)"
# "giao cho em ở 12", "địa chỉ nhận hàng: 12"
CUE_BEFORE_RE = re.compile(
    rf"(?<!\w){_CUE}(?:\s+(?:cho|em|e|mình|mk|nhà|hàng|nhận|về|tới|đến|tại|ở))*\s*(?:là)?\s*[:,-]?\s*$", re.IGNORECASE
)
# Từ viết hoa trong tên đường, hoặc Q5, P.4, "phường 4", "quận Hải Châu"
# (dải À-Ỹ lẫn cả chữ thường nên phải liệt kê chữ hoa)
_UPPER = "".join(c for c in map(chr, range(0x41, 0x1EFA)) if c.isupper() and unicodedata.name(c, "").startswith("LATIN"))
_WORD = rf"(?:(?-i:[{_UPPER}])[^\W\d_]*|(?:quận|phường|xã|huyện|tp\.?|thành phố|đường)(?!\w))"
_AREA_NUM = r"(?:(?:quận|phường|q|p)\.?\s*\d{1,2})(?!\w)"
FULL_ADDRESS_RE = re.compile(
    rf"({_HOUSE}\s+{_WORD}\s+(?:{_AREA_NUM}|{_WORD})(?:,?\s+(?:{_AREA_NUM}|{_WORD}))*)", re.IGNORECASE
)

# Tỉnh, thành phố: số đứng trước chỉ một tên tỉnh ("M 2 Hà Nội") là số lượng hoặc size, không phải số nhà
_PLACES = """an giang|ba ria|vung tau|bac giang|bac kan|bac lieu|bac ninh|ben tre|binh dinh|binh duong|binh phuoc|
binh thuan|ca mau|can tho|cao bang|cao lanh|chau doc|da lat|da nang|dak lak|dak nong|dien bien|di an|dong hoi|dong nai|
dong thap|gia lai|go cong|go vap|ha giang|ha long|ha nam|ha noi|ha tinh|hai duong|hai phong|hau giang|ho chi minh|hoa binh|
hoi an|hung yen|khanh hoa|kien giang|kon tum|lai chau|lam dong|lang son|lao cai|long an|long xuyen|my tho|nam dinh|nghe an|
nha trang|ninh binh|ninh thuan|phan rang|phan thiet|phu ly|phu tho|phu yen|pleiku|quang binh|quang nam|quang ngai|quang ninh|
quang tri|quy nhon|rach gia|sa dec|sai gon|soc trang|son la|tay ninh|thai binh|thai nguyen|thanh hoa|thua thien|hue|
thu duc|thu dau mot|tien giang|tra vinh|tuy hoa|tuyen quang|vinh long|vinh phuc|vinh yen|vinh|viet tri|yen bai|bien hoa|
buon ma thuot|hcm|hn|sg"""
_PLACE_ONLY_RE = re.compile(
    r"(?:(?:tp|thanh pho|tinh|\s|[.,-]|(?:quan|phuong|q|p)\.?\s*\d+|" + _PLACES.replace("\n", "") + r")(?![a-z]))+", re.IGNORECASE
)


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in text if not unicodedata.combining(c)).lower().strip()


def _is_place_only(text: str) -> bool:
    return _PLACE_ONLY_RE.fullmatch(_plain(text)) is not None


def _replace(entities: list[dict], start: int, end: int, raw_text: str) -> list[dict]:
    """Đặt một DIA_CHI vào [start, end), bỏ các nhãn bị nó phủ lên."""
    kept = [e for e in entities if e["end"] <= start or e["start"] >= end]
    kept.append({"label": "DIA_CHI", "text": raw_text[start:end], "start": start, "end": end})
    return sorted(kept, key=lambda x: x["start"])


def _after_phone(raw_text: str, entities: list[dict], start: int) -> bool:
    return any(
        e["label"] == "SDT" and e["end"] <= start and not raw_text[e["end"] : start].strip(" ,.;-") for e in entities
    )


def restore_house_numbers(raw_text: str, entities: list[dict]) -> list[dict]:
    result = []
    for ent in entities:
        if ent["label"] == "DIA_CHI":
            # CRF hay ôm cả dấu câu phía trước: ", 12 Lê Lợi"
            lead = len(ent["text"]) - len(ent["text"].lstrip(" ,.:;-"))
            ent = {**ent, "text": ent["text"][lead:], "start": ent["start"] + lead}
            if not re.search(r"[^\W\d_]", ent["text"]):  # chỉ có chữ số (thường là mảnh số điện thoại)
                continue
        result.append(ent)
    result.sort(key=lambda x: x["start"])

    for ent in [e for e in result if e["label"] == "DIA_CHI"]:
        if ent["text"][0].isdigit() and (u := UNIT_BEFORE_RE.search(raw_text[: ent["start"]])):
            result = _replace(result, u.start(1), ent["end"], raw_text)
            continue
        m = HOUSE_BEFORE_RE.search(raw_text[: ent["start"]])
        if not m:
            continue
        start, number, before = m.start(1), m.group(1), raw_text[: m.start(1)]
        shaped = bool(re.search(r"/|[^\W\d]", number))  # có "/", "ngõ", "số", "12A": chắc là số nhà
        cue = bool(CUE_BEFORE_RE.search(before))
        if not shaped and _is_place_only(ent["text"]):
            continue
        covered = [e for e in result if e is not ent and e["start"] < ent["start"] and e["end"] > start]
        if any(e["label"] in ("SDT", "MA", "SP", "MAU") for e in covered):
            continue
        after_phone = _after_phone(raw_text, result, start)
        separated = not before.strip() or before.rstrip()[-1] in ",;.:\n"
        # CRF đã gán số này là số lượng/size thì chỉ sửa khi có dấu hiệu chắc chắn
        if shaped or cue or ((after_phone or separated) and all(e["label"] == "DIA_CHI" for e in covered)):
            first = min([start] + [e["start"] for e in covered if e["label"] == "DIA_CHI"])
            result = _replace(result, first, ent["end"], raw_text)

    # CRF không thấy địa chỉ nào: nhận câu dạng "giao 12A Lý Thường Kiệt Huế"
    if not any(e["label"] == "DIA_CHI" for e in result):
        for m in FULL_ADDRESS_RE.finditer(raw_text):
            s, e = m.span(1)
            hit = [x["label"] for x in result if x["start"] < e and x["end"] > s]
            if (CUE_BEFORE_RE.search(raw_text[:s]) or _after_phone(raw_text, result, s)) and not {"SDT", "MA", "SP", "MAU"} & set(hit):
                result = _replace(result, s, e, raw_text)
                break
    return result

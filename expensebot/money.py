"""Money is integer paise everywhere; floats never touch totals."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

MAX_PAISE = 10**11  # 100 crore rupees: anything above is a parsing mistake


def to_paise(value: object) -> int:
    try:
        d = Decimal(str(value).replace(",", "").strip())
        if not d.is_finite():
            raise ValueError(f"bad amount: {value!r}")
        paise = int((d * 100).quantize(Decimal(1), ROUND_HALF_UP))
    except InvalidOperation as e:
        raise ValueError(f"bad amount: {value!r}") from e
    if not 0 < paise <= MAX_PAISE:
        raise ValueError(f"amount out of range: {value!r}")
    return paise


def fmt(paise: int) -> str:
    sign, paise = ("-" if paise < 0 else ""), abs(paise)
    rupees, p = divmod(paise, 100)
    s = str(rupees)
    if len(s) > 3:  # Indian grouping: 12,34,567
        head, tail, groups = s[:-3], s[-3:], []
        while head:
            groups.insert(0, head[-2:])
            head = head[:-2]
        s = ",".join(groups + [tail])
    return f"{sign}₹{s}" + (f".{p:02d}" if p else "")

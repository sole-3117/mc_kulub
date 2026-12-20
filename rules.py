"""Qoidalar: darajalar, ballar, jarima va test chegaralari (admin o'zgartira oladi)."""
import db

# Daraja kodlari -> ball va ko'rinadigan nom
POINTS = {"alo": 3, "yaxshi": 2, "qoniqarli": 1, "yoq": 0}
LEVEL_NAMES = {
    "alo": "A'lo",
    "yaxshi": "Yaxshi",
    "qoniqarli": "Qoniqarli",
    "yoq": "Talabga javob bermaydi",
}
LEVEL_ICONS = {"alo": "🌟", "yaxshi": "👍", "qoniqarli": "🆗", "yoq": "❌"}

DEFAULT_STRIKE_LIMIT = 3
DEFAULT_STRIKE_WEEKS = 1
DEFAULT_THRESHOLDS = (90, 70, 50)  # A'lo, Yaxshi, Qoniqarli (foiz)


def level_label(level: str | None) -> str:
    if not level:
        return "—"
    return f"{LEVEL_ICONS.get(level, '')} {LEVEL_NAMES.get(level, level)}".strip()


def strike_rule() -> tuple[int, int]:
    """(nechta jarima, necha hafta ichida)"""
    return (
        db.get_int("strike_limit", DEFAULT_STRIKE_LIMIT),
        db.get_int("strike_weeks", DEFAULT_STRIKE_WEEKS),
    )


def thresholds() -> tuple[int, int, int]:
    return (
        db.get_int("lvl_alo", DEFAULT_THRESHOLDS[0]),
        db.get_int("lvl_yaxshi", DEFAULT_THRESHOLDS[1]),
        db.get_int("lvl_qoniqarli", DEFAULT_THRESHOLDS[2]),
    )


def level_for_percent(percent: float) -> str:
    alo, yaxshi, qoniqarli = thresholds()
    if percent >= alo:
        return "alo"
    if percent >= yaxshi:
        return "yaxshi"
    if percent >= qoniqarli:
        return "qoniqarli"
    return "yoq"


def rules_text() -> str:
    limit, weeks = strike_rule()
    period = "1 hafta" if weeks == 1 else f"{weeks} hafta"
    return (
        "1. Berilgan vazifalarni dedlayngacha bajarish shart.\n"
        "2. Vazifani bajarmaslik 1 ta jarima (strike) berilishiga sabab bo'ladi. Testlar uchun jarima yo'q.\n"
        f"3. {period} ichida {limit} ta jarima to'plagan a'zo guruhdan chiqariladi. "
        "U admin bilan bog'lanadi, admin vazifa beradi va qaytishga ruxsatni admin belgilaydi.\n"
        "4. Jarimalar har dushanba 00:00 da tozalanadi (yangi hafta boshlanadi).\n"
        "5. Savol berishdan oldin qo'llanma bilan tanishib chiqing."
    )

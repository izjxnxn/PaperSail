"""DeepSeek model billing windows. No dependency on the computer's local time zone."""
from datetime import datetime, timedelta, timezone
import time
from urllib.parse import urlsplit

BEIJING = timezone(timedelta(hours=8))
# National statutory holidays only. Do not assume that extra weekdays in a long
# holiday break qualify. Saturdays and Sundays always use the weekend rule.
FIXED = {(1, 1), (5, 1), (5, 2), (10, 1), (10, 2), (10, 3)}
# Lunar new year's eve through day three, Qingming, Dragon Boat and Mid-Autumn.
MOVING = {
    2026: {(2, 16), (2, 17), (2, 18), (2, 19), (4, 5), (6, 19), (9, 25)},
    2027: {(2, 5), (2, 6), (2, 7), (2, 8), (4, 5), (6, 9), (9, 15)},
}


def now():
    return datetime.now(BEIJING)


def boundary(instant):
    """Return (is_peak, next change in Beijing), using half-open intervals."""
    local = instant.astimezone(BEIJING)
    day = local.replace(hour=0, minute=0, second=0, microsecond=0)
    while True:
        md = day.month, day.day
        if day.weekday() < 5 and md not in FIXED and md not in MOVING.get(day.year, ()):
            for hour, peak in ((9, False), (12, True), (14, False), (18, True)):
                change = day.replace(hour=hour)
                if local < change:
                    return peak, change
        day += timedelta(days=1)


def deepseek(provider, base=""):
    return provider == "deepseek" or (provider == "custom" and
                                      urlsplit(base or "").hostname == "api.deepseek.com")


def blocked(enabled):
    return bool(enabled) and boundary(now())[0]


def applies(settings, task):
    if settings.get(task + "_agent"):
        return False
    provider = (settings.get("translate_provider") if task == "translate" else None) or settings.get("llm_provider")
    return deepseek(provider, settings.get("llm_bases", {}).get(provider, ""))


def wait_for_window(enabled, cancelled):
    # Run before HTTP, outside the socket timeout. Recheck on wake and on live
    # changes to the switch, including after sleep or a clock correction.
    while blocked(enabled()):
        if cancelled():
            return False
        time.sleep(0.5)
    return not cancelled()

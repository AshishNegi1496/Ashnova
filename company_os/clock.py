"""Time: stored in UTC, scheduled and shown in Asia/Kolkata."""
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

KOLKATA = ZoneInfo("Asia/Kolkata")
WINDOW_OPENS = time(22, 0)
WINDOW_LENGTH = timedelta(hours=6)
_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def now() -> datetime:
    return datetime.now(UTC)


def stamp(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("a time needs a time zone")
    return moment.astimezone(UTC).strftime(_FORMAT)


def parse(text: str) -> datetime:
    return datetime.strptime(text, _FORMAT).replace(tzinfo=UTC)


def show(text: str | None) -> str:
    """A stored time as the owner reads it, for example '22 Dec, 10:05 PM'."""
    if not text:
        return ""
    local = parse(text).astimezone(KOLKATA)
    return f"{local.day} {local:%b}, {local.hour % 12 or 12}:{local:%M %p}"


def window(night: date) -> tuple[datetime, datetime]:
    opens = datetime.combine(night, WINDOW_OPENS, KOLKATA)
    return opens, opens + WINDOW_LENGTH


def current_night(moment: datetime) -> date | None:
    """The night whose window contains this moment, or None in the daytime."""
    today = moment.astimezone(KOLKATA).date()
    for night in (today, today - timedelta(days=1)):
        opens, closes = window(night)
        if opens <= moment < closes:
            return night
    return None


def month(moment: datetime) -> str:
    return moment.astimezone(KOLKATA).strftime("%Y-%m")

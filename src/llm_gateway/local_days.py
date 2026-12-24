from datetime import date, datetime, timedelta


def midnight_ms(day: date) -> int:
    return int(datetime(day.year, day.month, day.day).astimezone().timestamp() * 1000)


def day_limits_ms(day: date) -> tuple[int, int]:
    return midnight_ms(day), midnight_ms(day + timedelta(days=1))

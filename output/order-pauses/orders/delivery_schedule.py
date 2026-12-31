from datetime import date, datetime, time, timedelta

from django.utils import timezone
from django.utils.formats import date_format

from orders.delivery_pricing import lead_minutes_for_delivery
from orders.models import Order, OrderPause

OPEN_TIME = time(10, 0)
# Вс–чт: приём заказов до 20:30, пт–сб: до 21:30.
SLOT_SUNDAY_THROUGH_THURSDAY = time(20, 30)
SLOT_FRIDAY_SATURDAY = time(21, 30)
SLOT_INTERVAL = timedelta(minutes=5)


def lead_for_delivery_type(delivery_type: str) -> timedelta:
    return timedelta(minutes=lead_minutes_for_delivery(delivery_type))


def last_slot_for_date(day: date) -> time:
    # Python weekday: пн=0 … вс=6. Пт=4, сб=5 — до 21:30, вс–чт — до 20:30.
    if day.weekday() in (4, 5):
        return SLOT_FRIDAY_SATURDAY

    return SLOT_SUNDAY_THROUGH_THURSDAY


def combine_local(day: date, value: time) -> datetime:
    return timezone.make_aware(datetime.combine(day, value))


def _round_up_to_interval(value: datetime, interval_minutes: int = 5) -> datetime:
    local_value = timezone.localtime(value)
    total_minutes = local_value.hour * 60 + local_value.minute
    remainder = total_minutes % interval_minutes

    if remainder == 0 and local_value.second == 0 and local_value.microsecond == 0:
        return local_value.replace(second=0, microsecond=0)

    rounded_minutes = total_minutes + (interval_minutes - remainder)

    base = local_value.replace(hour=0, minute=0, second=0, microsecond=0)
    return base + timedelta(minutes=rounded_minutes)


def min_delivery_datetime(now: datetime, delivery_type: str) -> datetime:
    local_now = timezone.localtime(now)
    today = local_now.date()
    open_dt = combine_local(today, OPEN_TIME)
    earliest = local_now + lead_for_delivery_type(delivery_type)

    if earliest < open_dt:
        return open_dt

    return earliest


def max_delivery_datetime(now: datetime) -> datetime:
    local_now = timezone.localtime(now)
    today = local_now.date()

    return combine_local(today, last_slot_for_date(today))


def _regular_opening(at: datetime) -> datetime:
    """Первый рабочий момент начиная с at по обычному расписанию."""
    local = timezone.localtime(at)
    day = local.date()
    if local.time() < OPEN_TIME:
        return combine_local(day, OPEN_TIME)
    if local.time() >= last_slot_for_date(day):
        return combine_local(day + timedelta(days=1), OPEN_TIME)
    return local


def _pauses(now: datetime):
    return OrderPause.objects.filter(enabled=True, ends_at__gt=now).order_by('starts_at')


def _reopening(at: datetime, pauses: list[OrderPause]) -> datetime:
    opening = _regular_opening(at)
    for pause in pauses:
        if pause.starts_at > opening:
            break
        if opening < pause.ends_at:
            opening = _regular_opening(pause.ends_at)
    return opening


def _closed_message(opening: datetime) -> str:
    return f'Приём заказов приостановлен. Ждём вас {date_format(opening, "j E")} с {opening:%H:%M}!'


def pause_notice(now: datetime) -> str:
    pauses = list(_pauses(now))
    if not pauses:
        return ''
    start = timezone.localtime(pauses[0].starts_at)
    if start <= now:
        return _closed_message(_reopening(now, pauses))
    if start.date() == timezone.localdate(now) and OPEN_TIME < start.time() < last_slot_for_date(start.date()):
        opening = _reopening(start, pauses)
        return (
            f'{date_format(start, "j E")} принимаем заказы до {start:%H:%M}. '
            f'Снова откроемся {date_format(opening, "j E")} в {opening:%H:%M}.'
        )
    return ''


def check_order_pause(now: datetime) -> None:
    pauses = list(_pauses(now))
    if pauses and pauses[0].starts_at <= now:
        from rest_framework.exceptions import ValidationError

        raise ValidationError(
            {'detail': _closed_message(_reopening(now, pauses))},
            code='ordering_closed',
        )


def is_kitchen_closed(now: datetime) -> bool:
    return _regular_opening(now) != now or _pauses(now).filter(starts_at__lte=now).exists()


def is_ordering_open(now: datetime, delivery_type: str) -> bool:
    """Приём заказов открыт по расписанию кухни (без учёта lead time)."""
    return not is_kitchen_closed(now)


def has_delivery_slots_today(now: datetime, delivery_type: str) -> bool:
    if is_kitchen_closed(now):
        return False

    local_now = timezone.localtime(now)
    min_dt = min_delivery_datetime(local_now, delivery_type)
    max_dt = max_delivery_datetime(local_now)

    return min_dt <= max_dt


def next_ordering_opens_at(now: datetime) -> datetime:
    pauses = list(_pauses(now))
    opening = _reopening(now, pauses)
    if opening > now:
        return opening
    tomorrow = timezone.localdate(now) + timedelta(days=1)
    return _reopening(combine_local(tomorrow, OPEN_TIME), pauses)


def available_slot_times(now: datetime, delivery_type: str) -> list[str]:
    if is_kitchen_closed(now):
        return []

    local_now = timezone.localtime(now)
    min_slot = _round_up_to_interval(min_delivery_datetime(local_now, delivery_type))
    max_slot = max_delivery_datetime(local_now)

    if min_slot > max_slot:
        return [max_slot.strftime('%H:%M')]

    slots: list[str] = []
    cursor = min_slot

    while cursor <= max_slot:
        slots.append(cursor.strftime('%H:%M'))
        cursor += SLOT_INTERVAL

    return slots


def validate_order_delivery_window(
    *,
    now: datetime,
    delivery_type: str,
    delivery_time_type: str,
    delivery_time: str,
) -> None:
    from rest_framework import serializers

    check_order_pause(now)
    if _regular_opening(now) != now:
        opens_at = next_ordering_opens_at(now)
        raise serializers.ValidationError(
            'Приём заказов сейчас закрыт. '
            f'Оформление снова будет доступно {date_format(opens_at, "j E")} с {opens_at:%H:%M}.',
            code='ordering_closed',
        )

    if delivery_time_type != Order.DeliveryTimeType.BY_TIME:
        return

    allowed = set(available_slot_times(now, delivery_type))
    normalized_time = (delivery_time or '').strip()

    if normalized_time not in allowed:
        raise serializers.ValidationError(
            'Выбранное время доставки недоступно. Обновите время и попробуйте снова.'
        )

from calendar import monthrange
from datetime import date

from django.utils import timezone

from push.models import Birthday

from .models import BonusProgram, Order


def birthday_year(month_day, today, before=2, after=2):
    """Use the anniversary's year even when its window crosses New Year."""
    if not month_day:
        return None
    month, day = map(int, month_day.split('-'))
    for year in (today.year, today.year - 1, today.year + 1):
        anniversary = date(year, month, min(day, monthrange(year, month)[1]))
        if -before <= (today - anniversary).days <= after:
            return year
    return None


def available_year(customer, program=None):
    if not getattr(customer, 'pk', None):
        return None
    program = program or BonusProgram.current()
    if not program.birthday_percent:
        return None
    value = Birthday.objects.filter(customer=customer).values_list('month_day', flat=True).first()
    year = birthday_year(value, timezone.localdate(), program.days_before, program.days_after)
    if year is None:
        return None
    # Checkout holds the customer row lock. Reserve while a bank session can still be paid.
    reserved = Order.objects.filter(customer=customer, birthday_year=year).exclude(
        payment_status=Order.PaymentStatus.FAILED, status=Order.Status.CANCELED,
    )
    return None if reserved.exists() else year

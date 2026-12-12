from calendar import monthrange
from datetime import date

from django.utils import timezone

from push.models import Birthday

from .models import Order


BIRTHDAY_PERCENT = 20


def birthday_year(month_day, today):
    """Use the anniversary's year even when its five-day window crosses New Year."""
    if not month_day:
        return None
    month, day = map(int, month_day.split('-'))
    for year in (today.year, today.year - 1, today.year + 1):
        anniversary = date(year, month, min(day, monthrange(year, month)[1]))
        if abs((today - anniversary).days) <= 2:
            return year
    return None


def available_year(customer):
    if not getattr(customer, 'pk', None):
        return None
    value = Birthday.objects.filter(customer=customer).values_list('month_day', flat=True).first()
    year = birthday_year(value, timezone.localdate())
    if year is None:
        return None
    # Checkout holds the customer row lock. Reserve while a bank session can still be paid.
    reserved = Order.objects.filter(customer=customer, birthday_year=year).exclude(
        payment_status=Order.PaymentStatus.FAILED, status=Order.Status.CANCELED,
    )
    return None if reserved.exists() else year

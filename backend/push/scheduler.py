import calendar
from datetime import timedelta

from django.db.models import OuterRef, Subquery
from django.utils import timezone

from customers.models import BonusTransaction, Customer
from legal.documents import LEGAL_DOCS_VERSION
from orders.models import Order

from . import providers
from .models import Campaign, Delivery, Device


def audience():
    latest = Device.objects.filter(customer_id=OuterRef('pk')).order_by('-updated_at', 'pk')
    return Customer.objects.filter(
        is_active=True, marketing_consent_at__isnull=False,
        terms_accepted_at__isnull=False, privacy_accepted_at__isnull=False,
        pd_consent_accepted_at__isnull=False, legal_docs_version=LEGAL_DOCS_VERSION,
    ).annotate(device_id=Subquery(latest.values('pk')[:1])).filter(device_id__isnull=False)


def candidates(campaign, now, only_customer=None):
    today = now.date()
    users = audience()
    if only_customer is not None:
        users = users.filter(pk=only_customer)
    kind = campaign.trigger
    if kind == Campaign.Trigger.BONUS:
        earned = BonusTransaction.objects.filter(
            transaction_type=BonusTransaction.TransactionType.EARN,
            amount__gt=0, created_at__gte=now - timedelta(hours=1),
            created_at__lte=now, customer__in=users,
        ).annotate(
            device_id=Subquery(users.filter(pk=OuterRef('customer_id')).values('device_id')[:1]),
        )
        for tx in earned.iterator():
            yield tx.customer_id, tx.device_id, f'bonus:{tx.pk}', campaign.body.replace('{amount}', str(tx.amount))
        return
    if now.time() < campaign.send_time:
        return
    if kind == Campaign.Trigger.INACTIVE:
        paid = Order.objects.filter(
            customer_id=OuterRef('pk'), payment_status=Order.PaymentStatus.PAID,
            paid_at__isnull=False,
        ).exclude(status=Order.Status.CANCELED).order_by('-paid_at', '-pk')
        users = users.annotate(
            last_order=Subquery(paid.values('pk')[:1]),
            last_paid=Subquery(paid.values('paid_at')[:1]),
        ).filter(last_paid__date=today - timedelta(days=campaign.days))
    elif kind == Campaign.Trigger.BIRTHDAY:
        dates = [today.strftime('%m-%d')]
        if dates == ['02-28'] and not calendar.isleap(today.year):
            dates.append('02-29')
        users = users.filter(birthday__month_day__in=dates)
        event = f'birthday:{today.year}'
    elif kind == Campaign.Trigger.BROADCAST and campaign.send_date == today:
        event = f'broadcast:{campaign.pk}'
    else:
        return
    if kind != Campaign.Trigger.INACTIVE:
        users = users.exclude(delivery__event=event)
    for user in users.iterator():
        if kind == Campaign.Trigger.INACTIVE:
            event = f'inactive:{campaign.days}:{user.last_order}'
        yield user.pk, user.device_id, event, campaign.body


def run_campaign(campaign, now, *, apply=False, only_customer=None):
    planned = accepted = failed = 0
    for customer, installation, event, body in candidates(campaign, now, only_customer):
        if campaign.trigger in (Campaign.Trigger.BONUS, Campaign.Trigger.INACTIVE) and (
            Delivery.objects.filter(customer_id=customer, event=event).exists()
        ):
            continue
        device = Device.objects.filter(pk=installation, customer_id=customer).first()
        if not device:
            continue
        if campaign.trigger == Campaign.Trigger.BONUS and not BonusTransaction.objects.filter(
            pk=event.split(':')[1], created_at__gte=device.enabled_at,
        ).exists():
            continue
        planned += 1
        if not apply:
            continue
        # Recheck after potentially slow requests for earlier recipients.
        if not Campaign.objects.filter(pk=campaign.pk, enabled=True).exists():
            break
        if not any(row[1:3] == (installation, event) for row in candidates(campaign, now, customer)):
            continue
        # Commit before the HTTP request. A timeout does not prove non-delivery.
        delivery, claimed = Delivery.objects.get_or_create(
            customer_id=customer, event=event, defaults={'campaign': campaign},
        )
        if not claimed:
            continue
        try:
            providers.send(device, campaign, body, delivery.pk)
        except providers.SendError as exc:
            if str(exc) in ('not_configured', 'credentials_error'):
                # The provider was never contacted. Keep this event eligible.
                delivery.delete()
                raise
            delivery.error = str(exc)
            delivery.save(update_fields=['error'])
            if delivery.error == 'unregistered':
                Device.objects.filter(pk=installation, token=device.token).delete()
            failed += 1
        else:
            delivery.accepted_at = timezone.now()
            delivery.save(update_fields=['accepted_at'])
            accepted += 1
    return planned, accepted, failed

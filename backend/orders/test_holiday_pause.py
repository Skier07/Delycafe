from datetime import datetime, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from catalog.models import Category, Product
from customers.models import Customer
from customers.authentication import CustomerPrincipal
from legal.services import save_customer_consents
from orders.delivery_schedule import (
    available_slot_times, pause_notice, is_ordering_open, next_ordering_opens_at,
)
from orders.models import Order, OrderPause
from orders.serializers import OrderCreateSerializer


BEFORE = datetime.fromisoformat('2026-12-31T11:29:59+00:00')
START = datetime.fromisoformat('2026-12-31T11:30:00+00:00')
END = datetime.fromisoformat('2027-01-04T05:00:00+00:00')


@override_settings(ALFA_PAYMENT_ENABLED=False, SABY_DELIVERY_MODE='item',
                   ORDER_ADMIN_EMAIL_ENABLED=False)
class HolidayPauseTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.customer = Customer.objects.create(phone='79000000101', bonus_balance=100)
        self.client.force_authenticate(user=CustomerPrincipal(self.customer))
        save_customer_consents(customer=self.customer, terms=True, privacy=True, pd_consent=True)
        product = Product.objects.create(
            category=Category.objects.create(title='Тест', slug='test', show_in_app=True),
            title='Тест', price=1000, saby_id=880001, show_in_app=True,
        )
        self.payload = {
            'phone': self.customer.phone, 'customer_name': 'Тест', 'delivery_type': 'pickup',
            'delivery_time_type': 'asap', 'payment_type': 'card', 'bonus_spent': 50,
            'items': [{'product_api_id': f'api_{product.pk}', 'product_title': product.title,
                       'saby_id': product.saby_id, 'quantity': 1, 'price': product.price}],
        }

    def test_schedule(self):
        for now in (START, datetime.fromisoformat('2027-01-01T14:00:00+05:00'),
                    datetime.fromisoformat('2027-01-03T17:00:00+05:00'),
                    datetime.fromisoformat('2027-01-04T09:59:59+05:00')):
            self.assertEqual(next_ordering_opens_at(now), END)
            for zone in Order.DeliveryType.values:
                self.assertFalse(is_ordering_open(now, zone))
                self.assertEqual(available_slot_times(now, zone), [])
        self.assertIn('16:30', pause_notice(BEFORE))
        self.assertEqual(pause_notice(END), '')
        self.assertTrue(is_ordering_open(datetime.fromisoformat('2028-01-02T13:00:00+05:00'), 'pickup'))

    def post_order(self, payload):
        return self.client.post('/api/orders/', payload, format='json')

    def test_before_and_reopening(self):
        for now in (BEFORE, END):
            with patch('django.utils.timezone.now', return_value=now):
                result = self.post_order(self.payload)
                self.assertEqual(result.status_code, 201, result.data)

    @override_settings(ALFA_PAYMENT_ENABLED=True)
    @patch('orders.views.create_alfa_payment')
    @patch('django.utils.timezone.now', return_value=START)
    def test_closed_api(self, clock, bank):
        for zone in Order.DeliveryType.values:
            for mode in Order.DeliveryTimeType.values:
                result = self.post_order({
                    **self.payload, 'delivery_type': zone, 'address': 'Тест, д. 1',
                    'delivery_time_type': mode, 'delivery_time': '19:00',
                })
                self.assertEqual(result.status_code, 400, result.data)
                self.assertIn('4 января с 10:00', str(result.data['detail']))
        bank.assert_not_called()
        self.assertFalse(Order.objects.exists())
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.bonus_balance, 100)
        zones = self.client.get('/api/orders/delivery-config/').data['zones']
        self.assertTrue(zones)
        for zone in zones:
            self.assertIn('4 января', zone['checkout_description'])

    def test_crossing_cutoff_during_checkout(self):
        serializer = OrderCreateSerializer(data=self.payload)
        with patch('django.utils.timezone.now', return_value=BEFORE):
            serializer.is_valid(raise_exception=True)
        with patch('django.utils.timezone.now', return_value=START):
            with self.assertRaises(ValidationError):
                serializer.save()
        self.assertFalse(Order.objects.exists())

    @override_settings(ALFA_PAYMENT_ENABLED=True)
    @patch('orders.views.create_alfa_payment')
    def test_mobile_closure_text_only_for_legacy_clients(self, bank):
        headers = {'HTTP_USER_AGENT': 'Dart/3.12 (dart:io)'}
        with patch('django.utils.timezone.now', return_value=START):
            response = self.client.post('/api/orders/', self.payload, format='json', **headers)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response['Content-Type'], 'text/plain; charset=utf-8')
            self.assertEqual(response.content.decode(), 'Приём заказов приостановлен. Ждём вас 4 января с 10:00!')
            modern = self.client.post('/api/orders/', self.payload, format='json',
                                      HTTP_ACCEPT='application/json', **headers)
            self.assertIn('detail', modern.json())
            invalid = self.client.post('/api/orders/', {}, format='json', **headers)
            self.assertIn('items', invalid.json())
        with patch('django.utils.timezone.now', return_value=END + timedelta(hours=12)):
            response = self.client.post('/api/orders/', self.payload, format='json', **headers)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response['Content-Type'], 'text/plain; charset=utf-8')
            self.assertIn('5 января с 10:00', response.content.decode())
        self.assertFalse(Order.objects.exists())
        bank.assert_not_called()

    def test_existing_schedule_can_be_disabled_immediately(self):
        pause = OrderPause.objects.get()
        self.assertEqual((pause.starts_at, pause.ends_at), (START, END))
        pause.enabled = False
        pause.save()
        with patch('django.utils.timezone.now', return_value=START):
            self.assertEqual(pause_notice(START), '')
            self.assertEqual(self.post_order(self.payload).status_code, 201)

    def test_pauses_connected_by_closed_hours(self):
        start = datetime.fromisoformat('2027-01-05T16:00:00+05:00')
        OrderPause.objects.create(starts_at=start, ends_at=start + timedelta(hours=6))
        self.assertIn('6 января с 10:00', pause_notice(start))
        OrderPause.objects.create(starts_at=start + timedelta(hours=17), ends_at=start + timedelta(hours=20))
        self.assertIn('6 января с 12:00', pause_notice(start))
        self.assertTrue(is_ordering_open(start + timedelta(hours=20), 'pickup'))


class OrderPauseAdminTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.client.force_login(get_user_model().objects.create(
            username='editor', is_staff=True, is_superuser=True,
        ))
        self.url = reverse('admin:orders_orderpause_add')
        self.data = {
            'title': 'Перерыв на уборку', 'enabled': 'on',
            'starts_at_0': '15.02.2027', 'starts_at_1': '12:30',
            'ends_at_0': '15.02.2027', 'ends_at_1': '14:15',
        }

    def test_admin_saves_local_time_and_updates_live(self):
        self.assertContains(self.client.get(reverse('admin:index')), 'Перерывы в приёме заказов')
        self.assertContains(self.client.get(self.url), 'Время по Екатеринбургу')
        self.assertEqual(self.client.post(self.url, self.data).status_code, 302)
        pause = OrderPause.objects.get(title=self.data['title'])
        start = datetime.fromisoformat('2027-02-15T07:30:00+00:00')
        self.assertEqual(pause.starts_at, start)
        self.assertIn('15 февраля с 14:15', pause_notice(start))
        self.assertFalse(is_ordering_open(start, 'pickup'))
        self.assertTrue(is_ordering_open(pause.ends_at, 'pickup'))
        url = reverse('admin:orders_orderpause_change', args=[pause.pk])
        self.assertEqual(self.client.post(url, dict(self.data, ends_at_1='15:00')).status_code, 302)
        self.assertIn('15 февраля с 15:00', pause_notice(start))
        self.data.pop('enabled')
        self.assertEqual(self.client.post(url, self.data).status_code, 302)
        self.assertTrue(is_ordering_open(start, 'pickup'))
        self.assertEqual(pause_notice(start), '')

    def test_admin_rejects_reversed_or_overlapping_intervals(self):
        for end in ('12:00', '12:30'):
            response = self.client.post(self.url, dict(self.data, ends_at_1=end))
            self.assertContains(response, 'позже начала перерыва')
        self.assertEqual(self.client.post(self.url, self.data).status_code, 302)
        response = self.client.post(self.url, dict(self.data, starts_at_1='13:10'))
        self.assertContains(response, 'Время пересекается')
        response = self.client.post(self.url, dict(self.data, starts_at_1='14:15', ends_at_1='15:00'))
        self.assertEqual(response.status_code, 302)

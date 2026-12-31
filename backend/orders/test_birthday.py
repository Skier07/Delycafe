from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from catalog.models import Category, Product
from customers.models import Customer
from customers.services.auth_token_service import create_customer_access_token
from push.models import Birthday

from .birthday import available_year, birthday_year
from .catalog_pricing import apply_validated_item_prices
from .models import BonusProgram, Order, OrderPause
from .serializers import OrderCreateSerializer
from .services import SabyOrderService, apply_partial_order_return, build_saby_comment


@override_settings(SABY_PRICE_LIST_ID=4, SABY_DELIVERY_MODE='native')
class BirthdayTests(TestCase):
    def setUp(self):
        OrderPause.objects.update(enabled=False)
        self.customer = Customer.objects.create(phone='79000000011', bonus_balance=100)
        Birthday.objects.create(customer=self.customer, month_day=timezone.localdate().strftime('%m-%d'))
        for key, title, price in [(71, 'Пицца', 831), (72, 'Пироги', 400)]:
            category = Category.objects.create(title=title, slug=str(key), show_in_app=True)
            Product.objects.create(title=title, category=category, saby_id=key, price=price,
                                   is_active=True, show_in_app=True)

    def checkout(self, ids=(71, 72), zone='pickup', bonus=0):
        items = apply_validated_item_prices([
            dict(product_title='Пицца', price=1, saby_id=key, quantity=2, birthday_eligible=True)
            for key in ids
        ])
        return OrderCreateSerializer().create(dict(
            phone=self.customer.phone, delivery_type=zone, items=items, bonus_spent=bonus,
            payment_type='card', delivery_time_type='asap',
        ))

    def test_window(self):
        for today in (date(2025, 12, 30), date(2026, 1, 3)):
            self.assertEqual(birthday_year('01-01', today), 2026)
        self.assertIsNone(birthday_year('01-01', date(2025, 12, 29)))
        self.assertIsNone(birthday_year('01-01', date(2026, 1, 4)))
        self.assertEqual(birthday_year('12-31', date(2027, 1, 2)), 2026)
        self.assertEqual(birthday_year('02-29', date(2027, 2, 26)), 2027)
        self.assertIsNone(birthday_year('02-29', date(2028, 2, 26)))

    def test_pickup_mixed_and_once(self):
        order = self.checkout()
        self.assertEqual(order.discount_amount, 334)
        self.assertEqual(order.payment_amount, 2128)
        self.assertIn('паспорт', build_saby_comment(order))
        self.assertNotIn('5%', build_saby_comment(order))
        rows = SabyOrderService()._build_nomenclatures(order)
        self.assertEqual([row['cost'] for row in rows], [664, 400])
        self.assertIsNone(available_year(self.customer))
        order.payment_status = Order.PaymentStatus.PAID
        order.save()
        returned = apply_partial_order_return(order, [(order.items.get(saby_id=71), 1)])
        self.assertEqual(returned.products_total, 664)
        second = self.checkout()
        self.assertIsNone(second.birthday_year)
        self.assertEqual(second.discount_amount, 124)

    def test_pies_do_not_consume_discount_and_closed_payment_releases_it(self):
        order = self.checkout((72,))
        self.assertEqual(order.discount_amount, 40)
        self.assertIsNone(order.birthday_year)
        pending = self.checkout()
        pending.status = Order.Status.CANCELED
        pending.payment_status = Order.PaymentStatus.FAILED
        pending.save()
        self.assertTrue(self.checkout().birthday_year)

    @patch('orders.serializers.calculate_delivery_price', return_value=250)
    def test_delivery_after_discount_and_bonus(self, price):
        order = self.checkout(zone='ozersk', bonus=33)
        price.assert_called_once_with('ozersk', 2095)
        self.assertEqual(order.payment_amount, 2345)
        rows = SabyOrderService()._build_nomenclatures(order)
        self.assertEqual(sum(Decimal(str(r['cost'])) * r['count'] for r in rows), 2095)

    def test_checkout_preview_without_push_subscription(self):
        client = APIClient()
        path = '/api/orders/delivery-config/'
        self.assertEqual(client.get(path).data['birthday_discount_percent'], 0)
        token = create_customer_access_token(customer_id=self.customer.pk, phone=self.customer.phone)
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + token)
        self.assertEqual(client.get(path).data['birthday_discount_percent'], 20)
        self.checkout()
        self.assertEqual(client.get(path).data['birthday_discount_percent'], 0)

    def test_birthday_spending_blocked_but_earning_allowed(self):
        BonusProgram.objects.update(birthday_spend=False)
        with self.assertRaises(ValidationError) as error:
            self.checkout(bonus=33)
        self.assertIn('bonus_spent', error.exception.detail)
        self.assertFalse(Order.objects.exists())
        order = self.checkout()
        self.assertEqual(order.discount_amount, 334)
        self.assertEqual(order.bonus_earned, 63)

    def test_birthday_earning_blocked_but_spending_allowed(self):
        BonusProgram.objects.update(birthday_earn=False)
        order = self.checkout(bonus=33)
        self.assertEqual(order.bonus_spent, 33)
        self.assertEqual(order.payment_amount, 2095)
        self.assertEqual(order.bonus_earned, 0)
        self.assertEqual(order.earn_percent, 0)

    def test_no_birthday_restrictions_on_excluded_products(self):
        BonusProgram.objects.update(birthday_earn=False, birthday_spend=False)
        order = self.checkout((72,), bonus=33)
        self.assertIsNone(order.birthday_year)
        self.assertEqual(order.bonus_spent, 33)
        self.assertGreater(order.bonus_earned, 0)

    def test_checkout_percentages_for_existing_clients(self):
        client = APIClient()
        path = '/api/orders/delivery-config/'
        token = create_customer_access_token(customer_id=self.customer.pk, phone=self.customer.phone)
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + token)
        for spend, earn in [(True, True), (False, True), (True, False), (False, False)]:
            BonusProgram.objects.update(birthday_spend=spend, birthday_earn=earn,
                                        max_spend_percent=15, earn_percent=3)
            data = client.get(path).data
            self.assertEqual(data['birthday_discount_percent'], 20)
            self.assertEqual(data['promotions']['max_spend_percent'], 15 if spend else 0)
            self.assertEqual(data['promotions']['earn_percent'], 3 if earn else 0)
        self.assertEqual(self.checkout().bonus_earned, 0)
        normal = client.get(path).data['promotions']
        self.assertEqual((normal['max_spend_percent'], normal['earn_percent']), (15, 3))

    def test_custom_birthday_settings(self):
        from .history_serializers import OrderHistorySerializer
        BonusProgram.objects.update(birthday_percent=15, days_before=0, days_after=1)
        self.assertIsNone(birthday_year('01-02', date(2026, 1, 1), 0, 1))
        order = self.checkout()
        self.assertEqual(order.discount_amount, 250)
        BonusProgram.objects.update(birthday_percent=0)
        self.assertEqual(OrderHistorySerializer(order).data['birthday_percent'], 15)
        self.assertEqual(self.checkout().birthday_year, None)

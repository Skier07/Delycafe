from unittest.mock import patch

from django.core import mail
from django.test import TestCase, override_settings

from catalog.models import Category, Product
from customers.models import Customer
from push.models import Birthday
from orders.models import Order, OrderItem
from orders.services import confirm_order_paid
from orders.order_notification_service import (
    _should_send_admin_email,
    try_send_admin_order_email,
)


@override_settings(
    ORDER_ADMIN_EMAIL_ENABLED=True,
    ORDER_ADMIN_EMAIL='admin@example.com',
    EMAIL_HOST_USER='smtp@example.com',
    EMAIL_HOST_PASSWORD='test-password',
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
)
class AdminOrderEmailTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(
            title='Соусы',
            slug='sousy',
        )
        self.product = Product.objects.create(
            category=self.category,
            title='Соус барбекю',
            price=40,
            saby_id=525,
        )
        self.order = Order.objects.create(
            customer_name='Тест',
            phone='79001234567',
            delivery_type=Order.DeliveryType.PICKUP,
            payment_type=Order.PaymentType.CARD,
            payment_status=Order.PaymentStatus.PAID,
            status=Order.Status.ACCEPTED,
            total_price=40,
            payment_amount=40,
        )
        OrderItem.objects.create(
            order=self.order,
            product_title=self.product.title,
            quantity=1,
            price=40,
            total_price=40,
            saby_id=self.product.saby_id,
        )

    def test_should_send_without_saby_number(self):
        self.assertEqual(self.order.saby_order_number, '')
        self.assertEqual(self.order.saby_sale_id, '')
        self.assertTrue(_should_send_admin_email(self.order))

    def test_birthday_email_uses_profile_day_and_month(self):
        self.order.customer = Customer.objects.create(phone=self.order.phone)
        Birthday.objects.create(customer=self.order.customer, month_day='02-29')
        self.order.birthday_year = 2027
        self.order.discount_amount = 8
        self.order.save()
        self.assertTrue(try_send_admin_order_email(self.order.id))
        self.assertIn(
            'День рождения −20%: −8 ₽\nДата рождения клиента: 29.02. Проверьте паспорт.',
            mail.outbox[0].body,
        )

    def test_missing_birthday_does_not_block_email(self):
        self.order.birthday_year = 2026
        self.order.save()
        self.assertTrue(try_send_admin_order_email(self.order.id))
        self.assertIn('Дата рождения клиента: не указана', mail.outbox[0].body)

    def test_regular_order_omits_profile_birthday(self):
        self.order.customer = Customer.objects.create(phone=self.order.phone)
        Birthday.objects.create(customer=self.order.customer, month_day='12-24')
        self.order.save()
        self.assertTrue(try_send_admin_order_email(self.order.id))
        self.assertNotIn('Дата рождения клиента', mail.outbox[0].body)

    def test_email_shows_actual_credit_and_balance_once(self):
        customer = Customer.objects.create(phone=self.order.phone, bonus_balance=90)
        self.order.customer = customer
        self.order.bonus_spent = 10
        self.order.bonus_earned = 1
        self.order.payment_status = Order.PaymentStatus.UNPAID
        self.order.save()
        with patch('orders.services._dispatch_order_to_saby_core'):
            confirm_order_paid(self.order)
            confirm_order_paid(self.order)
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        self.assertIn('Списано бонусов: 10', body)
        self.assertIn('Начислено бонусов: 1', body)
        self.assertIn('Всего бонусов у клиента: 91', body)
        customer.refresh_from_db()
        self.assertEqual(customer.bonus_balance, 91)

    def test_no_credit_keeps_existing_balance(self):
        self.order.customer = Customer.objects.create(phone=self.order.phone, bonus_balance=80)
        self.order.save()
        self.assertTrue(try_send_admin_order_email(self.order.pk))
        self.assertIn('Начислено бонусов: 0', mail.outbox[0].body)
        self.assertIn('Всего бонусов у клиента: 80', mail.outbox[0].body)

    def test_delayed_credit_does_not_block_email_or_dispatch(self):
        self.order.customer = Customer.objects.create(phone=self.order.phone, bonus_balance=80)
        self.order.bonus_earned = 1
        self.order.save()
        with (
            patch('orders.services._record_bonus_earn', side_effect=[RuntimeError(), None]) as earn,
            patch('orders.services._dispatch_order_to_saby_core') as dispatch,
        ):
            confirm_order_paid(self.order)
        dispatch.assert_called_once()
        self.assertEqual(earn.call_count, 2)
        self.assertIn('Ожидается начисление бонусов: 1', mail.outbox[0].body)
        self.assertIn('Текущий баланс бонусов: 80', mail.outbox[0].body)

    def test_should_not_resend_after_sent(self):
        self.order.admin_email_sent_at = self.order.created_at
        self.order.save(update_fields=['admin_email_sent_at'])
        self.assertFalse(_should_send_admin_email(self.order))

    @override_settings(
        ORDER_ADMIN_EMAIL_ENABLED=True,
        ORDER_ADMIN_EMAIL='admin@example.com',
        EMAIL_HOST_USER='smtp@example.com',
        EMAIL_HOST_PASSWORD='secret',
        EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    )
    def test_send_paid_order_without_saby(self):
        sent = try_send_admin_order_email(self.order.id)
        self.assertTrue(sent)

        self.order.refresh_from_db()
        self.assertIsNotNone(self.order.admin_email_sent_at)

    def test_zero_messages_does_not_mark_email_sent(self):
        with patch('orders.order_notification_service.send_mail', return_value=0):
            self.assertFalse(try_send_admin_order_email(self.order.id))
        self.order.refresh_from_db()
        self.assertIsNone(self.order.admin_email_sent_at)

    def test_smtp_timeout_does_not_prevent_saby_dispatch(self):
        with (
            patch(
                'orders.order_notification_service.send_mail',
                side_effect=TimeoutError('SMTP timed out'),
            ),
            patch('orders.services._dispatch_order_to_saby_core') as dispatch,
        ):
            confirm_order_paid(self.order)
        dispatch.assert_called_once()
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.PAID)
        self.assertIsNone(self.order.admin_email_sent_at)

    def test_unpaid_order_does_not_send_email(self):
        self.order.payment_status = Order.PaymentStatus.UNPAID
        self.order.save(update_fields=['payment_status'])
        with patch('orders.order_notification_service.send_mail') as send:
            self.assertFalse(try_send_admin_order_email(self.order.id))
        send.assert_not_called()

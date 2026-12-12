import uuid
from datetime import datetime, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from customers.models import BonusTransaction, Customer
from customers.services.auth_token_service import create_customer_access_token
from legal.services import save_customer_consents
from orders.models import Order

from .models import Birthday, Campaign, Delivery, Device
from .providers import SendError, send
from .scheduler import run_campaign


class PushTests(TestCase):
    def setUp(self):
        self.customer = Customer.objects.create(phone='79000000011')
        self.client = APIClient()
        self.installation = str(uuid.uuid4())
        self.now = timezone.localtime().replace(hour=18)
        self.campaign = Campaign.objects.create(
            enabled=True, trigger='inactive', days=30, title='Меню', body='Привет!',
        )
        self.authenticate(self.customer)
        self.consent(True)

    def authenticate(self, customer):
        token = create_customer_access_token(customer_id=customer.pk, phone=customer.phone)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + token)

    def consent(self, marketing):
        save_customer_consents(
            customer=self.customer, terms=True, privacy=True, pd_consent=True, marketing=marketing,
        )

    def prefs(self, **params):
        return self.client.post('/api/push/preferences/', {
            'installation': self.installation, **params,
        }, format='json')

    def enable(self):
        return self.prefs(action='enable', provider='fcm', token='test-device')

    def admin_client(self, allowed=True):
        admin = Client()
        admin.force_login(get_user_model().objects.create(
            username='tester', is_staff=True, is_superuser=allowed,
        ))
        return admin

    @patch('push.providers.endpoint', return_value=('https://example.test', 'fake'))
    @patch('push.providers.requests.post')
    def test_admin_repeat_without_enabling_or_counting(self, post, endpoint):
        self.enable()
        self.campaign.enabled = False
        self.campaign.image = 'https://example.test/test.png'
        self.campaign.save()
        admin = self.admin_client()
        url = reverse('admin:push_campaign_test', args=[self.campaign.pk])
        change = reverse('admin:push_campaign_change', args=[self.campaign.pk])
        self.assertContains(admin.get(change), url)
        self.assertContains(admin.get(url), 'Отправить тест')
        post.assert_not_called()
        for status in (200, 200, 500):
            post.return_value.status_code = status
            self.assertEqual(admin.post(url, {'customer': self.customer.pk}).status_code, 302)
        self.assertEqual(post.call_count, 3)
        message = post.call_args.kwargs['json']['message']
        self.assertEqual(message['token'], 'test-device')
        self.assertEqual(message['android']['priority'], 'HIGH')
        self.assertEqual(message['notification']['image'], self.campaign.image)
        self.assertEqual(Delivery.objects.filter(event__startswith='test:').count(), 3)
        delivery = Delivery.objects.filter(accepted_at__isnull=False).first()
        self.client.post('/api/push/opened/', {'id': str(delivery.pk)}, format='json')
        delivery.refresh_from_db()
        self.assertIsNotNone(delivery.opened_at)
        campaign = admin.get(change).context['original']
        self.assertFalse(campaign.enabled)
        self.assertEqual((campaign.accepted_count, campaign.opened_count, campaign.failed_count),
                         (0, 0, 0))

    @patch('push.providers.send')
    def test_admin_requires_permission_and_subscription(self, send):
        url = reverse('admin:push_campaign_test', args=[self.campaign.pk])
        data = {'customer': self.customer.pk}
        self.enable()
        admin = self.admin_client(allowed=False)
        self.assertEqual(admin.post(url, data).status_code, 403)
        get_user_model().objects.filter(username='tester').update(is_superuser=True)
        self.consent(False)
        self.assertTrue(admin.post(url, data).context['form'].errors)
        send.assert_not_called()

    def test_date_and_auth(self):
        self.assertEqual(self.prefs(birthday='02-29').data['birthday'], '02-29')
        for bad in ['02-30', '12-00', '13-15', '2000-09-10']:
            self.assertEqual(self.prefs(birthday=bad).status_code, 400)
        self.assertEqual(self.prefs().data['birthday'], '02-29')
        self.assertEqual(self.prefs(birthday=None).status_code, 400)
        self.assertEqual(self.prefs(birthday='03-01').status_code, 400)
        self.assertEqual(self.prefs(birthday='02-29').data['birthday'], '02-29')
        self.client.credentials()
        self.assertIn(self.enable().status_code, [401, 403])

    def test_consent_and_no_silent_reactivation(self):
        self.assertTrue(self.enable().data['enabled'])
        self.assertFalse(self.prefs(action='disable').data['enabled'])
        self.assertFalse(self.prefs(action='refresh', provider='fcm', token='new').data['enabled'])
        self.enable()
        self.consent(False)
        self.assertFalse(Device.objects.exists())
        self.assertEqual(self.enable().status_code, 403)

    def test_device_transfer(self):
        self.enable()
        other = Customer.objects.create(phone='79000000012')
        save_customer_consents(customer=other, terms=True, privacy=True, pd_consent=True, marketing=True)
        self.authenticate(other)
        self.enable()
        self.assertEqual(Device.objects.get().customer_id, other.pk)
        self.authenticate(self.customer)
        self.prefs(action='disable')
        self.assertTrue(Device.objects.filter(customer=other).exists())

    def test_disabled_templates(self):
        self.assertEqual(Campaign.objects.filter(enabled=False).count(), 5)

    @override_settings(PUSH_FCM_CREDENTIALS='')
    def test_missing_credentials_do_not_consume_event(self):
        self.enable()
        self.campaign.trigger = 'broadcast'
        self.campaign.send_date = self.now.date()
        with self.assertRaises(SendError):
            run_campaign(self.campaign, self.now, apply=True)
        self.assertFalse(Delivery.objects.exists())

    @patch('push.providers.requests.post')
    @override_settings(PUSH_RUSTORE_PROJECT='test-project', PUSH_RUSTORE_TOKEN='example')
    def test_provider_payload(self, post):
        post.return_value.status_code = 200
        self.prefs(action='enable', provider='rustore', token='test-device')
        device = Device.objects.get()
        key = uuid.uuid4()
        self.campaign.image = 'https://example.org/pizza.png'
        send(device, self.campaign, 'Привет!', key)
        self.assertEqual(post.call_args.args[0],
                         'https://vkpns.rustore.ru/v1/projects/test-project/messages:send')
        message = post.call_args.kwargs['json']['message']
        self.assertEqual(message['data'], {'delivery_id': str(key)})
        self.assertEqual(message['notification']['image'], self.campaign.image)
        self.assertNotIn('apns', message)
        device.provider = 'fcm'
        with patch('push.providers.endpoint', return_value=('https://example.org', 'example')):
            send(device, self.campaign, 'Привет!', key)
        self.assertIn('apns', post.call_args.kwargs['json']['message'])

    @patch('push.providers.send')
    def test_broadcast_once_even_with_two_phones(self, mocked):
        self.enable()
        self.installation = str(uuid.uuid4())
        self.prefs(action='enable', provider='rustore', token='second')
        self.campaign.trigger = 'broadcast'
        self.campaign.send_date = self.now.date()
        for _ in range(2):
            run_campaign(self.campaign, self.now, apply=True)
        mocked.assert_called_once()
        self.assertEqual(mocked.call_args.args[0].token, 'second')

    @patch('push.providers.send')
    def test_inactive_reset_preview_and_open(self, send):
        self.enable()
        order = Order.objects.create(customer=self.customer, payment_status='paid',
                                     paid_at=self.now - timedelta(days=30))
        Order.objects.create(customer=self.customer, payment_status='unpaid')
        self.assertEqual(run_campaign(self.campaign, self.now), (1, 0, 0))
        self.assertFalse(Delivery.objects.exists())
        run_campaign(self.campaign, self.now.replace(hour=9), apply=True)
        send.assert_not_called()
        for _ in range(2):
            run_campaign(self.campaign, self.now, apply=True)
        send.assert_called_once()
        key = str(Delivery.objects.get().pk)
        self.client.post('/api/push/opened/', {'id': key}, format='json')
        self.assertTrue(Delivery.objects.get().opened_at)
        order.pk = None
        order.paid_at = self.now
        order.save()
        self.assertEqual(run_campaign(self.campaign, self.now), (0, 0, 0))
        run_campaign(self.campaign, self.now + timedelta(days=30), apply=True)
        self.assertEqual(send.call_count, 2)

    @patch('push.providers.send')
    def test_birthday_once_and_february(self, send):
        self.enable()
        self.prefs(birthday='02-29')
        self.campaign.trigger = 'birthday'
        for year, day in [(2027, 28), (2028, 29)]:
            now = timezone.make_aware(datetime(year, 2, day, 14))
            run_campaign(self.campaign, now - timedelta(days=1), apply=True)
            run_campaign(self.campaign, now, apply=True)
            run_campaign(self.campaign, now, apply=True)
        self.assertEqual(send.call_count, 2)
        self.customer.delete()
        self.assertFalse(Birthday.objects.exists())
        self.assertFalse(Device.objects.exists())

    @patch('push.providers.send')
    def test_bonus(self, send):
        self.enable()
        self.campaign.trigger = 'bonus'
        self.campaign.body = 'Баллы +{amount}'
        BonusTransaction.objects.create(customer=self.customer, transaction_type='earn', amount=30)
        BonusTransaction.objects.create(customer=self.customer, transaction_type='spend', amount=25)
        for _ in range(2):
            run_campaign(self.campaign, timezone.localtime(), apply=True)
        send.assert_called_once()
        self.assertEqual(send.call_args.args[2], 'Баллы +30')

    @patch('push.providers.send', side_effect=SendError('unregistered'))
    def test_disabled_token(self, send):
        self.enable()
        self.campaign.trigger = 'broadcast'
        self.campaign.send_date = self.now.date()
        self.assertEqual(run_campaign(self.campaign, self.now, apply=True), (1, 0, 1))
        self.assertFalse(Device.objects.exists())

from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.exceptions import ValidationError

from catalog.models import Category, Product, ProductVariant
from customers.models import Customer
from orders.catalog_pricing import apply_validated_item_prices
from orders.models import Combo, ComboSlot, MenuOffer, Order
from orders.serializers import OrderCreateSerializer, OrderSerializer
from orders.services import SabyOrderService


@override_settings(SABY_PRICE_LIST_ID=4, SABY_DELIVERY_MODE='native')
class MenuOfferTests(TestCase):
    def setUp(self):
        self.offer = MenuOffer.objects.create(gift_enabled=True)
        self.lunch = Combo.objects.create(title='Бизнес-ланч', enabled=True, legacy_lunch_id=self.offer.pk)
        self.customer = Customer.objects.create(phone='79000000011', bonus_balance=100)
        self.combo = []
        group = uuid4()
        for i, name in enumerate(['Супы', 'Салаты', 'Напитки', 'Пицца'], 1):
            category = Category.objects.create(title=name, slug=str(i), show_in_app=True)
            product = Product.objects.create(
                category=category, title=name, saby_id=i, price=i * 100,
                show_in_app=True, has_variants=i == 4,
            )
            if i < 4:
                self.lunch.slots.create(label=name).products.add(product)
                self.combo.append(dict(saby_id=i, price=1, quantity=1, combo_group=group))
            else:
                self.offer.gifts.add(product)
        for key, title in [(5, 'Большая'), (6, 'Маленькая')]:
            ProductVariant.objects.create(product=product, title=title, price=800, saby_id=key)
        self.large = dict(saby_id=5, price=0, quantity=2)
        self.gift = dict(saby_id=6, price=1, quantity=1, gift=True)

    def checkout(self, items, bonus=0):
        return OrderCreateSerializer().create(dict(
            phone=self.customer.phone, delivery_type='pickup', payment_type='card',
            bonus_spent=bonus, items=apply_validated_item_prices(items),
        ))

    def test_available_choices(self):
        data = self.client.get('/api/orders/offers/').json()
        self.assertEqual([len(g) for g in data['groups']], [1, 1, 1])
        self.assertEqual([v['title'] for v in data['gifts'][0]['variants']], ['Маленькая'])
        Product.objects.filter(saby_id=1).update(is_active=False)
        self.assertNotIn('groups', self.client.get('/api/orders/offers/').json())

    def test_existing_products_only_in_admin(self):
        self.client.force_login(get_user_model().objects.create(
            username='tester', is_staff=True, is_superuser=True,
        ))
        for url in [reverse('admin:orders_combo_add'),
                    reverse('admin:orders_menuoffer_change', args=[self.offer.pk])]:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            # The sidebar still links to the product editor. Only the form's popup is unwanted.
            self.assertNotContains(response, 'related-widget-wrapper-link add-related')
            self.assertNotContains(response, reverse('admin:catalog_product_add') + '?')
            self.assertContains(response, 'selectfilter')

    def test_create_two_groups_from_admin_and_explain_missing_products(self):
        self.client.force_login(get_user_model().objects.create(
            username='editor', is_staff=True, is_superuser=True,
        ))
        data = {
            'title': 'Пицца и напиток', 'percent': 10, 'enabled': 'on',
            'slots-TOTAL_FORMS': '2', 'slots-INITIAL_FORMS': '0',
            'slots-0-label': 'Пицца', 'slots-0-products': [Product.objects.get(saby_id=4).pk],
            'slots-1-label': 'Напиток', 'slots-1-products': [Product.objects.get(saby_id=3).pk],
            '_save': 'Сохранить',
        }
        response = self.client.post(reverse('admin:orders_combo_add'), data)
        self.assertEqual(response.status_code, 302)
        url = reverse('admin:orders_combo_change', args=[Combo.objects.get(title=data['title']).pk])
        self.assertContains(self.client.get(url), 'Показывается')
        Product.objects.filter(saby_id=3).update(is_active=False)
        self.assertContains(self.client.get(url), 'Нет доступных товаров в группах «Напиток»')
        self.assertNotIn('combos', self.client.get('/api/orders/offers/').json())

    def test_custom_combo_alongside_lunch(self):
        combo = Combo.objects.create(title='Пицца и напиток', enabled=True, percent=15)
        pizza = ComboSlot.objects.create(combo=combo, label='Пицца')
        pizza.products.add(Product.objects.get(saby_id=4))
        drink = ComboSlot.objects.create(combo=combo, label='Напиток')
        drink.products.add(Product.objects.get(saby_id=3))
        data = self.client.get('/api/orders/offers/').json()
        self.assertEqual(len(data['groups']), 3)
        self.assertEqual(data['combos'][0]['slots'], [pizza.pk, drink.pk])
        self.assertEqual(len(data['combos'][0]['groups'][0][0]['variants']), 2)
        fields = dict(quantity=1, combo_group=uuid4(), combo_id=combo.pk)
        a = dict(fields, saby_id=5, combo_slot=pizza.pk)
        b = dict(fields, saby_id=3, combo_slot=drink.pk)
        for invalid in [[a], [a, a], [a, dict(b, saby_id=1)], [a, dict(b, combo_id=0)]]:
            with self.assertRaises(ValidationError):
                self.checkout(invalid)
        self.offer.delete()
        order = self.checkout([a, b])
        self.assertEqual(order.products_total, 935)
        SabyOrderService()._build_nomenclatures(order)
        combo.enabled = False
        combo.save()
        with self.assertRaises(ValidationError):
            self.checkout([a, b])

    @patch('orders.serializers.validate_order_delivery_window')
    def test_checkout_retry_uses_the_same_offer_order(self, window):
        data = dict(
            checkout_key=str(uuid4()), phone=self.customer.phone, delivery_type='pickup',
            delivery_time_type='asap', payment_type='card', terms_accepted=True,
            privacy_accepted=True, pd_consent_accepted=True,
            items=[dict(r, combo_group=str(r['combo_group']), product_title='test') for r in self.combo],
        )
        for _ in range(2):
            serializer = OrderCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            order = serializer.save()
            self.assertEqual(order.products_total, 540)
            self.assertTrue(OrderSerializer(order).data['items'][0]['offer_label'])
        self.assertEqual(Order.objects.count(), 1)

    def test_combo_gift_and_paid_small_pizza_are_distinct(self):
        order = self.checkout([*self.combo, self.large, self.gift, dict(self.gift, gift=False)], 33)
        self.assertEqual(order.products_total, 540 + 1600 + 800)
        self.assertEqual(order.payment_amount, 2940 * 95 // 100 - 1 - 33)
        prices = list(order.items.order_by('pk').values_list('price', flat=True))
        self.assertEqual(prices, [90, 180, 270, 800, 0, 800])
        rows = SabyOrderService()._build_nomenclatures(order)
        self.assertEqual(round(sum(r['cost'] * r['count'] for r in rows), 2), order.payment_amount)

    def test_invalid_claims(self):
        for items in [
            self.combo[:2], [*self.combo, self.combo[0]],
            [*self.combo[:2], dict(self.combo[2], quantity=2)],
            [self.gift], [dict(self.large, quantity=1), self.gift],
            [self.large, self.gift, self.gift], [self.large, dict(self.gift, quantity=2)],
            [self.large, dict(self.gift, saby_id=5)],
            [self.large, dict(self.gift, saby_id=2, product_title='Пицца')],
        ]:
            with self.subTest(items=items), self.assertRaises(ValidationError):
                self.checkout(items)
        self.assertFalse(Order.objects.exists())
        self.offer.gifts.clear()
        with self.assertRaises(ValidationError):
            self.checkout([self.large, self.gift])
        self.lunch.enabled = False
        self.lunch.save()
        with self.assertRaises(ValidationError):
            self.checkout(self.combo)

    def test_gift_settings_are_independent(self):
        self.client.force_login(get_user_model().objects.create(
            username='gifteditor', is_staff=True, is_superuser=True,
        ))
        url = reverse('admin:orders_menuoffer_change', args=[self.offer.pk])
        response = self.client.get(url)
        self.assertContains(response, 'name="gifts"')
        for field in ('combo_enabled', 'title', 'percent', 'soups', 'salads', 'drinks'):
            self.assertNotContains(response, f'name="{field}"')
        self.assertEqual(self.client.post(url, {'_save': 'Сохранить'}).status_code, 302)
        data = self.client.get('/api/orders/offers/').json()
        self.assertNotIn('gifts', data)
        self.assertEqual(data['title'], self.lunch.title)
        self.assertNotIn('combos', data)
        self.assertEqual(self.checkout(self.combo).products_total, 540)

    def test_gift_picker_skips_duplicates_and_names_invalid_selections(self):
        self.client.force_login(get_user_model().objects.create(
            username='giftpicker', is_staff=True, is_superuser=True,
        ))
        url = reverse('admin:orders_menuoffer_change', args=[self.offer.pk])
        pizza = self.offer.gifts.get()
        hidden = Product.objects.create(category=pizza.category, title='Скрытая', is_active=False)
        missing = Product.objects.create(category=pizza.category, title='Без кода',
                                         show_in_app=True, has_variants=True)
        ProductVariant.objects.create(product=missing, title='Маленькая', price=450)
        response = self.client.get(url)
        field = response.context['adminform'].form.fields['gifts']
        self.assertEqual(list(field.queryset), [pizza])
        self.assertContains(response, f'№{pizza.pk} · 800 ₽')
        data = {'gift_enabled': 'on', 'gifts': [pizza.pk, hidden.pk, missing.pk], '_save': 'Сохранить'}
        response = self.client.post(url, data)
        errors = ' '.join(response.context['adminform'].form.errors['gifts'])
        self.assertIn(f'№{hidden.pk} · Скрытая', errors)
        self.assertIn(f'№{missing.pk} · Без кода', errors)
        self.assertNotIn(f'№{pizza.pk} ·', errors)
        self.assertEqual(self.offer.gifts.get(), pizza)
        self.offer.gifts.add(hidden)
        self.assertContains(self.client.get(url), f'№{hidden.pk} · Скрытая')
        data['gifts'] = [pizza.pk]
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(self.offer.gifts.get(), pizza)

    def test_published_pizza_matches_catalog_rules(self):
        Product.objects.update(show_in_app=False)
        data = self.client.get('/api/orders/offers/').json()
        self.assertEqual(len(data['gifts']), 1)
        self.assertEqual(len(data['groups']), 3)
        self.assertEqual(self.checkout([self.large, self.gift]).products_total, 1600)
        Category.objects.filter(title='Пицца').update(show_in_app=False)
        self.assertEqual(self.client.get('/api/orders/offers/').json()['gifts'], [])
        with self.assertRaises(ValidationError):
            self.checkout([self.large, self.gift])


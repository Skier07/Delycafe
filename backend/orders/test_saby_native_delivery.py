from datetime import datetime
import json
from decimal import Decimal
from unittest.mock import Mock, patch

import requests
from django.test import TestCase, override_settings

from orders.models import Order, OrderItem
from orders.saby_delivery_address import verified_address
from orders.services import SabyOrderError, SabyOrderService, confirm_order_paid


DISTRICTS = {'ozersk': 7744, 'promploshadka': 7746, 'tatysh': 7745}

# Тарифы из ответа retail/district/list точки 187 от 17.10.2026.
TARIFFS = {
    7744: [(50, 300), (1000, 250), (2000, 0)],
    7746: [(0, 400)],
    7745: [(0, 550)],
}


def saby_tariff(district_id, goods_total):
    eligible = [price for threshold, price in TARIFFS[district_id]
                if goods_total >= threshold]
    if not eligible:
        raise AssertionError('API fixture has no tariff below the first threshold')
    return eligible[-1]


@override_settings(
    SABY_POINT_ID=187, SABY_PRICE_LIST_ID=4,
    SABY_DELIVERY_MODE='native', SABY_DELIVERY_DISTRICT_IDS=DISTRICTS,
)
class SabyNativeDeliveryTests(TestCase):
    address = {'Locality': 'Озёрск', 'Address': 'Пушкина, д. 10А', 'AptNum': '3'}
    candidate = {
        'Locality': 'Озерск', 'Address': 'Озерск, улица Пушкина, д. 10А',
        'Street': 'улица Пушкина', 'HouseNum': 'д. 10а',
        'Coordinates': {'Lat': 55.76, 'Lon': 60.7},
    }

    @staticmethod
    def suggestions(*candidates):
        return Mock(status_code=200, json=Mock(return_value={
            'addresses': [{'addressJSON': json.dumps(c)} for c in candidates],
        }))

    def test_259_verified_address_keeps_single_native_fee(self):
        order = self.make_order(2320, 250)
        order.birthday_year = 2026
        order.discount_amount = 464
        order.payment_amount = order.total_price = 2106
        order.address = self.address['Address']
        order.address_locality = 'Озёрск'
        order.address_apartment = '3'
        order.address_floor = '5'
        order.address_entrance = '1'
        order.save()
        order.items.update(birthday_unit_price=1856)
        with (
            patch('orders.services.SabyCatalogService.get_token', return_value='test'),
            patch('orders.saby_delivery_address.requests.get', side_effect=[
                self.suggestions(self.candidate),
                Mock(status_code=200, json=Mock(return_value={'district': 7744, 'cost': 250})),
            ]) as get,
            patch('orders.services.requests.post', return_value=Mock(
                status_code=200, json=Mock(return_value={'sale_id': 95683}),
            )) as post,
        ):
            SabyOrderService().create_order(order)
        post.assert_called_once()
        payload = post.call_args.kwargs['json']
        quote = get.call_args.kwargs['params']
        self.assertEqual(quote['price'], 1856)
        self.assertEqual(payload['delivery']['addressJSON'], quote['address'])
        self.assertEqual(payload['delivery']['district'], 7744)
        address = json.loads(quote['address'])
        self.assertEqual(address['Coordinates'], self.candidate['Coordinates'])
        self.assertEqual((address['AptNum'], address['Entrance'], address['Floor']), ('3', '1', '5'))
        self.assertEqual([r['cost'] for r in payload['nomenclatures']], [1856])
        service = SabyOrderService()
        service._assert_sale_total(order, {'totalPrice': 2106})
        for wrong in (1856, 2356):
            with self.assertRaises(SabyOrderError):
                service._assert_sale_total(order, {'totalPrice': wrong})

    def test_rejects_other_house_street_locality_or_multiple_matches(self):
        for candidates in (
            [dict(self.candidate, HouseNum='10')],
            [dict(self.candidate, Street='Пушкинская')],
            [dict(self.candidate, Locality='Татыш')],
            [dict(self.candidate, Coordinates=None)],
            [self.candidate, self.candidate],
        ):
            with patch('orders.saby_delivery_address.requests.get',
                       return_value=self.suggestions(*candidates)) as get:
                address, _ = verified_address(self.address, 7744, 1856, 250, 'test')
                self.assertIsNone(address)
                get.assert_called_once()

    def test_179_does_not_infer_house_from_suggestions(self):
        with patch('orders.saby_delivery_address.requests.get') as get:
            address, _ = verified_address(dict(self.address, Address='Пушкина'), 7744, 1540, 250, 'test')
            self.assertIsNone(address)
            get.assert_not_called()

    def test_road_type_and_private_match_diagnostics(self):
        source = dict(self.address, Address='пр-т Ленина, д. 10А')
        for kind, expected in [('проспект', 'verified'), ('переулок', 'no_exact_match')]:
            diagnostics = {}
            candidate = dict(self.candidate, Street=f'Ленина {kind}', Address='Ленина, 10А')
            with patch('orders.saby_delivery_address.requests.get', side_effect=[
                self.suggestions(candidate),
                Mock(status_code=200, json=Mock(return_value={'district': 7744, 'cost': 250})),
            ]) as get:
                _, status = verified_address(source, 7744, 1856, 250, 'test', diagnostics=diagnostics)
            self.assertEqual(status, expected)
            self.assertEqual(get.call_count, 2 if status == 'verified' else 1)
            details = diagnostics['candidates'][0]
            self.assertTrue(details['street_name_matches'])
            self.assertEqual(details['street_matches'], status == 'verified')
            self.assertEqual(details['saby_road_type'], kind)
            for private in ('Ленина', '10А', '10а', '55.76', 'Озерск'):
                self.assertNotIn(private, str(diagnostics))

    def test_259_unspecified_type_and_city_in_separate_field(self):
        candidate = dict(self.candidate, Locality='Озёрский городской округ',
                         City='Озерск', Street='проспект Пушкина')
        diagnostics = {}
        with patch('orders.saby_delivery_address.requests.get', side_effect=[
            self.suggestions(candidate),
            Mock(status_code=200, json=Mock(return_value={'district': 7744, 'cost': 250})),
        ]) as get:
            normalized, status = verified_address(
                self.address, 7744, 1856, 250, 'test', diagnostics=diagnostics,
            )
        self.assertEqual(status, 'verified')
        self.assertTrue(diagnostics['candidates'][0]['locality_matches'])
        self.assertTrue(diagnostics['candidates'][0]['street_matches'])
        self.assertEqual(get.call_args.kwargs['params']['address'], normalized)
        self.assertEqual(get.call_args.kwargs['params']['price'], 1856)
        for source, choices in (
            (dict(self.address, Address='ул. Пушкина, 10А'), [candidate]),
            (self.address, [candidate, self.candidate]),
            (self.address, [dict(candidate, HouseNum='10Б')]),
            (self.address, [dict(candidate, Locality='п. Татыш')]),
            (self.address, [dict(candidate, City='Другой город')]),
        ):
            with patch('orders.saby_delivery_address.requests.get',
                       return_value=self.suggestions(*choices)) as get:
                self.assertIsNone(verified_address(source, 7744, 1856, 250, 'test')[0])
                get.assert_called_once()

    def test_quote_requires_district_and_exact_price_including_free_delivery(self):
        for district, cost, result in (
            (7745, 0, 'district_mismatch'), (7744, 250, 'cost_mismatch'),
            (7744, None, 'lookup_failed'), (7744, 0, 'verified'),
        ):
            with patch('orders.saby_delivery_address.requests.get', side_effect=[
                self.suggestions(self.candidate),
                Mock(status_code=200, json=Mock(return_value={'district': district, 'cost': cost})),
            ]):
                normalized, reason = verified_address(self.address, 7744, 2100, 0, 'test')
                self.assertEqual(reason, result)
                self.assertEqual(bool(normalized), result == 'verified')

    def test_timeout_keeps_original_address_without_inserting_delivery(self):
        order = self.make_order(1350, 250)
        order.address_locality = 'Озерск'
        order.address = 'Пушкина, 10'
        order.save(update_fields=['address_locality', 'address'])
        with (
            patch('orders.services.SabyCatalogService.get_token', return_value='test'),
            patch('orders.saby_delivery_address.requests.get', side_effect=requests.Timeout()),
            patch('orders.services.requests.post', return_value=Mock(
                status_code=200, json=Mock(return_value={'sale_id': 123}),
            )) as post,
        ):
            SabyOrderService().create_order(order)
        post.assert_called_once()
        payload = post.call_args.kwargs['json']
        self.assertEqual(json.loads(payload['delivery']['addressJSON'])['Address'], order.address)
        self.assertEqual([r['cost'] for r in payload['nomenclatures']], [1350])

    def make_order(self, goods_total, delivery_price, zone='ozersk'):
        order = Order.objects.create(
            phone='79000000000', delivery_type=zone, address='Тестовый адрес',
            payment_status=Order.PaymentStatus.PAID,
            products_total=goods_total, delivery_price=delivery_price,
            payment_amount=goods_total + delivery_price,
            total_price=goods_total + delivery_price,
        )
        OrderItem.objects.create(
            order=order, product_title='Тестовый товар', saby_id=394,
            price=goods_total, quantity=1, total_price=goods_total,
        )
        return order

    def test_native_orders_match_confirmed_tariffs_and_register_once(self):
        cases = [
            ('ozersk', 600, 300),   # №173: итог 900 вместо 1200.
            ('ozersk', 720, 300),   # №174: итог 1020 вместо 1270.
            ('ozersk', 1350, 250),  # №177: итог 1600 вместо 1850.
            ('ozersk', 999, 300),
            ('ozersk', 1000, 250),
            ('ozersk', 1999, 250),
            ('ozersk', 2000, 0),
            ('promploshadka', 600, 400),
            ('tatysh', 600, 550),
        ]
        for zone, goods_total, delivery_price in cases:
            with self.subTest(zone=zone, goods=goods_total):
                order = self.make_order(goods_total, delivery_price, zone)
                remote_sale = {}

                def accept_post(url, *, json, **kwargs):
                    if url == SabyOrderService.ORDER_URL:
                        self.assertFalse(any('nomNumber' in row for row in json['nomenclatures']))
                        self.assertEqual(json['delivery']['district'], DISTRICTS[zone])
                        self.assertIs(json['delivery']['isPickup'], False)
                        sent_sum = sum(Decimal(str(row['cost'])) * row['count']
                                       for row in json['nomenclatures'])
                        self.assertEqual(sent_sum, goods_total)
                        remote_sale['totalPrice'] = float(
                            sent_sum + saby_tariff(json['delivery']['district'], sent_sum))
                        data = {
                            'resultCode': 0, 'sale_id': order.pk + 10000,
                            'saleKey': f'test-sale-{order.pk}', **remote_sale,
                        }
                    else:
                        self.assertEqual(url, SabyOrderService.REGISTER_PAYMENT_URL.format(
                            external_id=f'test-sale-{order.pk}'))
                        self.assertEqual(json['bankSum'], goods_total + delivery_price)
                        self.assertEqual(json['bankSum'], remote_sale['totalPrice'])
                        data = {'successFlag': True, 'taskId': order.pk}
                    return Mock(status_code=200, json=Mock(return_value=data),
                                text=str(data))

                with (
                    patch('orders.services.requests.post', side_effect=accept_post) as post,
                    patch('orders.services.SabyCatalogService.get_token', return_value='test'),
                    patch.object(SabyOrderService, 'read_sale', side_effect=lambda order: dict(remote_sale)),
                    patch.object(SabyOrderService, '_read_sale_resource', return_value={'payments': []}),
                    patch.object(SabyOrderService, '_resolve_delivery_datetime', return_value=datetime(2026, 10, 17, 13, 0)),
                    patch('orders.order_notification_service.try_send_admin_order_email'),
                    patch('orders.saby_order_status_service.SabyOrderStatusService.sync_order_status'),
                ):
                    confirm_order_paid(order)
                    confirm_order_paid(order)
                    self.assertEqual(post.call_count, 2)
                order.refresh_from_db()
                self.assertTrue(order.saby_payment_registered)
                self.assertEqual(order.saby_payment_error, '')

    def test_native_address_matches_json_string_contract_and_keeps_district(self):
        order = self.make_order(1540, 250)
        order.address_locality = 'Озёрск'
        order.address = 'Пушкина, 10'
        order.address_entrance = '1'
        order.address_apartment = '3'
        payload = SabyOrderService()._build_payload(order, [])
        delivery = payload['delivery']
        self.assertIsInstance(delivery['addressJSON'], str)
        self.assertEqual(delivery['district'], 7744)
        self.assertIs(delivery['isPickup'], False)
        address = json.loads(delivery['addressJSON'])
        self.assertEqual(address['Locality'], 'Озёрск')
        self.assertEqual(address['Address'], 'Пушкина, 10')
        self.assertEqual(address['Entrance'], '1')
        self.assertEqual(address['AptNum'], '3')

    def test_179_missing_native_delivery_stops_payment_without_recreating_sale(self):
        order = self.make_order(1540, 250)
        order.saby_sale_id = '93726'
        order.saby_order_number = '93726'
        order.saby_external_id = 'test-order-179'
        order.save()
        with (
            patch.object(SabyOrderService, 'read_sale', return_value={'totalPrice': 1540}),
            patch('orders.services.requests.post') as post,
            patch('orders.order_notification_service.try_send_admin_order_email'),
            patch('orders.saby_order_status_service.SabyOrderStatusService.sync_order_status'),
        ):
            confirm_order_paid(order)
            post.assert_not_called()
        order.refresh_from_db()
        self.assertFalse(order.saby_payment_registered)
        self.assertIn('оплачено 1790', order.saby_payment_error)

    @override_settings(SABY_DELIVERY_MODE='item', SABY_DELIVERY_NOM_NUMBER='X7443708')
    def test_item_mode_plus_saby_tariff_reproduces_reported_totals(self):
        service = SabyOrderService()
        for goods, delivery, observed in [(600, 300, 1200), (720, 300, 1270), (1350, 250, 1850)]:
            with self.subTest(goods=goods):
                order = self.make_order(goods, delivery)
                rows = service._build_nomenclatures(order)
                base = sum(row['cost'] * row['count'] for row in rows)
                remote_total = base + saby_tariff(7744, base)
                self.assertEqual(remote_total, observed)
                with self.assertRaises(SabyOrderError):
                    service._assert_sale_total(order, {'totalPrice': remote_total})

    def test_missing_or_invalid_district_stops_before_remote_creation(self):
        order = self.make_order(600, 300)
        for districts in ({}, {'ozersk': None}, {'ozersk': True}, {'ozersk': -1}):
            with (
                self.subTest(districts=districts),
                override_settings(SABY_DELIVERY_DISTRICT_IDS=districts),
                patch('orders.services.requests.post') as post,
            ):
                with self.assertRaisesMessage(SabyOrderError, 'Не задан район Saby'):
                    SabyOrderService().create_order(order)
                post.assert_not_called()

    @override_settings(SABY_DELIVERY_DISTRICT_IDS={})
    def test_pickup_does_not_require_or_send_district(self):
        order = self.make_order(600, 0, 'pickup')
        payload = SabyOrderService()._build_payload(order, [])
        self.assertIs(payload['delivery']['isPickup'], True)
        self.assertNotIn('district', payload['delivery'])

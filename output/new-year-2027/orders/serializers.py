from datetime import timedelta
import logging
import hashlib
import json

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers

from customers.models import BonusTransaction, Customer
from legal.services import LegalConsentError, ensure_customer_can_place_order, save_customer_consents
from legal.services import customer_has_required_consents
from catalog.preorder import cannot_order_message, product_can_order_now

from .catalog_pricing import apply_validated_item_prices, resolve_catalog_product
from .birthday import available_year
from .offers import apply_offers
from .delivery_pricing import (
    calculate_delivery_price,
    delivery_requires_address,
    delivery_zone_exists,
    get_default_locality,
    get_delivery_zone_title,
    is_pickup_delivery,
    native_delivery_pricing,
)
from .saby_delivery_sync import DeliverySyncError, sync_delivery_tariffs
from .delivery_schedule import check_holiday_pause, validate_order_delivery_window
from .models import BonusProgram, Order, OrderItem
from .promotions import (
    APP_FIRST_ORDER_DISCOUNT_ENABLED,
    discounted_unit_price,
    pickup_discount_amount,
)

logger = logging.getLogger(__name__)

UNPAID_ORDER_REUSE_HOURS = 24


def normalize_phone(phone):
    raw_phone = str(phone or '').strip()
    digits = ''.join(char for char in raw_phone if char.isdigit())

    if len(digits) == 11 and digits.startswith('8'):
        digits = '7' + digits[1:]

    if len(digits) == 10:
        digits = '7' + digits

    if len(digits) == 11 and digits.startswith('7'):
        return digits

    return digits or raw_phone


def phone_order_filter(phone):
    normalized = normalize_phone(phone)
    variants = {normalized, str(phone or '').strip()}

    if len(normalized) == 11 and normalized.startswith('7'):
        variants.add(f'+{normalized}')
        variants.add(f'8{normalized[1:]}')

    return Q(phone__in=[value for value in variants if value])


class OrderItemCreateSerializer(serializers.Serializer):
    combo_group = serializers.UUIDField(required=False)
    combo_id = serializers.IntegerField(min_value=1, required=False)
    combo_slot = serializers.IntegerField(min_value=1, required=False)
    gift = serializers.BooleanField(required=False)
    gift_rule = serializers.IntegerField(min_value=1, required=False)
    product_title = serializers.CharField(max_length=180)

    variant_title = serializers.CharField(
        max_length=80,
        required=False,
        allow_blank=True,
    )

    product_api_id = serializers.CharField(
        max_length=80,
        required=False,
        allow_blank=True,
    )

    saby_id = serializers.IntegerField(
        required=False,
        allow_null=True,
    )

    quantity = serializers.IntegerField(min_value=1)
    price = serializers.IntegerField(min_value=0)

    def validate_product_title(self, value):
        value = value.strip()

        if not value:
            raise serializers.ValidationError(
                'Название товара не может быть пустым.'
            )

        return value


class OrderCreateSerializer(serializers.Serializer):
    checkout_key = serializers.UUIDField(required=False)
    phone = serializers.CharField(max_length=30)

    customer_name = serializers.CharField(
        max_length=120,
        required=False,
        allow_blank=True,
    )

    delivery_type = serializers.CharField(max_length=50)

    def validate_delivery_type(self, value):
        code = str(value or '').strip()

        if not delivery_zone_exists(code):
            raise serializers.ValidationError(
                'Выбранный способ получения недоступен.'
            )

        return code

    address = serializers.CharField(
        required=False,
        allow_blank=True,
    )

    address_locality = serializers.CharField(
        max_length=120,
        required=False,
        allow_blank=True,
    )

    address_entrance = serializers.CharField(
        max_length=20,
        required=False,
        allow_blank=True,
    )

    address_floor = serializers.CharField(
        max_length=20,
        required=False,
        allow_blank=True,
    )

    address_apartment = serializers.CharField(
        max_length=20,
        required=False,
        allow_blank=True,
    )

    delivery_time_type = serializers.ChoiceField(
        choices=Order.DeliveryTimeType.choices,
    )

    delivery_time = serializers.CharField(
        max_length=20,
        required=False,
        allow_blank=True,
    )

    payment_type = serializers.ChoiceField(
        choices=[
            Order.PaymentType.CARD,
            Order.PaymentType.SBP,
        ],
    )

    comment = serializers.CharField(
        required=False,
        allow_blank=True,
    )

    bonus_spent = serializers.IntegerField(
        required=False,
        default=0,
        min_value=0,
    )

    terms_accepted = serializers.BooleanField(required=False, default=False)
    privacy_accepted = serializers.BooleanField(required=False, default=False)
    pd_consent_accepted = serializers.BooleanField(required=False, default=False)
    marketing_consent_accepted = serializers.BooleanField(required=False, default=False)

    items = OrderItemCreateSerializer(many=True)

    def validate_phone(self, value):
        phone = normalize_phone(value)
        digits = ''.join(char for char in phone if char.isdigit())

        if len(digits) < 10:
            raise serializers.ValidationError(
                'Введите корректный номер телефона.'
            )

        return phone

    def validate_customer_name(self, value):
        return value.strip()

    def validate_address(self, value):
        return value.strip()

    def validate_delivery_time(self, value):
        return value.strip()

    def validate_comment(self, value):
        return value.strip()

    def validate(self, attrs):
        items = attrs.get('items') or []

        if not items:
            raise serializers.ValidationError(
                'В заказе должна быть хотя бы одна позиция.'
            )

        delivery_type = attrs.get('delivery_type')
        address = (attrs.get('address') or '').strip()

        if delivery_requires_address(delivery_type) and not address:
            raise serializers.ValidationError(
                'Для доставки нужно указать адрес.'
            )

        delivery_time_type = attrs.get('delivery_time_type')
        delivery_time = (attrs.get('delivery_time') or '').strip()

        if (
            delivery_time_type == Order.DeliveryTimeType.BY_TIME
            and not delivery_time
        ):
            raise serializers.ValidationError(
                'Если выбрана доставка ко времени, нужно указать время.'
            )

        validate_order_delivery_window(
            now=timezone.now(),
            delivery_type=delivery_type,
            delivery_time_type=delivery_time_type,
            delivery_time=delivery_time,
        )

        missing_saby = [
            item.get('product_title') or 'позиция'
            for item in items
            if not item.get('saby_id')
        ]

        if missing_saby:
            raise serializers.ValidationError(
                {
                    'items': (
                        'У каждой позиции нужен saby_id для отправки в Presto: '
                        + ', '.join(missing_saby)
                    ),
                }
            )

        closed_products = []

        for item in items:
            product = resolve_catalog_product(item)

            if product is not None and not product_can_order_now(product):
                closed_products.append(product)

        if closed_products:
            reason = cannot_order_message(closed_products[0].category)
            titles = ', '.join(product.title for product in closed_products)
            raise serializers.ValidationError(
                {
                    'items': (
                        f'Сейчас нельзя заказать: {titles}'
                        + (f'. {reason}' if reason else '')
                    ),
                }
            )

        attrs['items'] = apply_validated_item_prices(items)

        phone = normalize_phone(attrs.get('phone'))
        customer, _ = Customer.objects.get_or_create(
            phone=phone,
            defaults={
                'first_order_discount_available': APP_FIRST_ORDER_DISCOUNT_ENABLED,
                'first_order_discount_used': False,
            },
        )

        if not customer_has_required_consents(customer):
            if (
                attrs.get('terms_accepted')
                and attrs.get('privacy_accepted')
                and attrs.get('pd_consent_accepted')
            ):
                save_customer_consents(
                    customer=customer,
                    terms=True,
                    privacy=True,
                    pd_consent=attrs.get('pd_consent_accepted'),
                    marketing=bool(attrs.get('marketing_consent_accepted')),
                )
            else:
                try:
                    ensure_customer_can_place_order(customer)
                except LegalConsentError as error:
                    raise serializers.ValidationError({'detail': str(error)}) from error
        else:
            try:
                ensure_customer_can_place_order(customer)
            except LegalConsentError as error:
                raise serializers.ValidationError({'detail': str(error)}) from error

        return attrs

    def save(self, **kwargs):
        validated_data = dict(self.validated_data)
        if validated_data.get('checkout_key'):
            validated_data['checkout_fingerprint'] = hashlib.sha256(
                json.dumps(self.initial_data, sort_keys=True, ensure_ascii=False).encode()
            ).hexdigest()

        for key in (
            'terms_accepted',
            'privacy_accepted',
            'pd_consent_accepted',
            'marketing_consent_accepted',
        ):
            validated_data.pop(key, None)

        return self.create_or_reuse(validated_data)

    def _build_checkout_items_signature(self, items_data):
        signatures = []

        for item in items_data:
            signatures.append(
                (
                    str(item.get('product_api_id') or ''),
                    str(item.get('variant_title') or ''),
                    int(item.get('saby_id') or 0),
                    int(item['quantity']),
                    int(item['price']),
                )
            )

        return tuple(sorted(signatures))

    def _build_order_items_signature(self, order):
        signatures = []

        for item in order.items.all():
            signatures.append(
                (
                    str(item.product_api_id or ''),
                    str(item.variant_title or ''),
                    int(item.saby_id or 0),
                    int(item.quantity),
                    int(item.price),
                )
            )

        return tuple(sorted(signatures))

    def _find_reusable_unpaid_order(self, phone, items_data):
        signature = self._build_checkout_items_signature(items_data)
        cutoff = timezone.now() - timedelta(hours=UNPAID_ORDER_REUSE_HOURS)

        candidates = (
            Order.objects.filter(
                phone_order_filter(phone),
                payment_status=Order.PaymentStatus.UNPAID,
                status=Order.Status.NEW,
                created_at__gte=cutoff,
            )
            .prefetch_related('items')
            .order_by('-created_at')
        )

        for order in candidates:
            if self._build_order_items_signature(order) != signature:
                continue

            return order

        return None

    def _calculate_order_pricing(
        self,
        *,
        customer,
        items_data,
        delivery_type,
        requested_bonus_spent,
    ):
        program = BonusProgram.current()
        can_spend = can_earn = program.enabled
        for row in items_data:
            if row.get('combo_group'):
                can_spend &= program.combo_spend
                can_earn &= program.combo_earn
            if row.get('gift'):
                rule = row.get('_rule')
                can_spend &= program.gift_spend if not rule or rule.allow_spend is None else rule.allow_spend
                can_earn &= program.gift_earn if not rule or rule.allow_earn is None else rule.allow_earn
        if requested_bonus_spent > 0 and (not can_spend or not program.max_spend_percent):
            raise serializers.ValidationError({
                'bonus_spent': 'Списание бонусов недоступно для этого заказа. Отключите списание или измените состав корзины.'
            })

        products_total = 0

        for item_data in items_data:
            quantity = item_data['quantity']
            price = item_data['price']
            products_total += quantity * price

        first_order_discount_applied = False

        year = available_year(customer, program)
        birthday_prices = [
            discounted_unit_price(row['price'], program.birthday_percent)
            if year and row.get('birthday_eligible') else row['price']
            for row in items_data
        ]
        discount_amount = sum(
            (row['price'] - cost) * row['quantity']
            for row, cost in zip(items_data, birthday_prices)
        )
        if not discount_amount:
            year = None
        if year:
            if requested_bonus_spent > 0 and not program.birthday_spend:
                raise serializers.ValidationError({
                    'bonus_spent': 'Со скидкой на день рождения списать бонусы нельзя. '
                                   'Отключите списание и повторите оформление.'
                })
            can_earn &= program.birthday_earn
        if not year and is_pickup_delivery(delivery_type):
            discount_amount = pickup_discount_amount(
                (
                    (item_data['price'], item_data['quantity'])
                    for item_data in items_data
                ),
                program.pickup_discount_percent,
            )

        products_after_discount = max(products_total - discount_amount, 0)

        bonus_spent = 0

        if requested_bonus_spent > 0:
            max_bonus_spend = (
                products_after_discount * program.max_spend_percent // 100
            )

            bonus_spent = min(
                requested_bonus_spent,
                customer.bonus_balance,
                max_bonus_spend,
                products_after_discount,
            )

        paid_products_total = max(
            products_after_discount - bonus_spent,
            0,
        )

        # Saby sees overridden item prices after local discounts/bonuses.
        delivery_base = paid_products_total if native_delivery_pricing() else products_total
        try:
            delivery_price = calculate_delivery_price(delivery_type, delivery_base)
        except ValueError as error:
            raise serializers.ValidationError({'delivery_type': str(error)}) from error

        # Начисляем на баланс после оплаты по условиям заказа.
        bonus_earned = 0
        if can_earn and paid_products_total > 0:
            bonus_earned = paid_products_total * program.earn_percent // 100

        total_price = paid_products_total + delivery_price

        return {
            'program': program,
            'birthday_year': year,
            'birthday_prices': birthday_prices,
            'earn_percent': program.earn_percent if can_earn else 0,
            'products_total': products_total,
            'delivery_price': delivery_price,
            'discount_amount': discount_amount,
            'bonus_spent': bonus_spent,
            'bonus_earned': bonus_earned,
            'first_order_discount_applied': first_order_discount_applied,
            'total_price': total_price,
        }

    def _sync_customer_for_checkout(
        self,
        *,
        customer,
        customer_name,
        order_address,
        delivery_type,
    ):
        customer_update_fields = []

        if customer_name and customer.name != customer_name:
            customer.name = customer_name
            customer_update_fields.append('name')

        if (
            delivery_requires_address(delivery_type)
            and order_address
            and customer.default_address != order_address
        ):
            customer.default_address = order_address
            customer_update_fields.append('default_address')

        if customer_update_fields:
            customer_update_fields.append('updated_at')
            customer.save(update_fields=customer_update_fields)

        return customer

    def create_or_reuse(self, validated_data):
        data = dict(validated_data)
        if native_delivery_pricing() and not is_pickup_delivery(data.get('delivery_type')):
            try:
                # Before creating an order or a bank session, even for legacy app versions.
                sync_delivery_tariffs()
            except DeliverySyncError as error:
                raise serializers.ValidationError({
                    'detail': 'Не удалось проверить стоимость доставки. Попробуйте ещё раз чуть позже.'
                }) from error
        # Bank cleanup runs in cron, not in an unrelated customer's HTTP request.
        return self._create_or_reuse_atomic(data)

    @transaction.atomic
    def _create_or_reuse_atomic(self, data):
        # Serialize attempts for one verified account. Existing paid sessions are immutable.
        customer = Customer.objects.select_for_update().get(phone=data['phone'])
        if not customer.is_active:
            raise serializers.ValidationError({'detail': 'Аккаунт отключён.'})
        if data.get('checkout_key'):
            existing = Order.objects.filter(checkout_key=data['checkout_key']).first()
            if existing is not None:
                if (existing.customer_id != customer.pk or
                        existing.checkout_fingerprint != data['checkout_fingerprint']):
                    raise serializers.ValidationError({'detail': 'Идентификатор оформления уже использован.'})
                if existing.status == Order.Status.CANCELED or existing.payment_status == Order.PaymentStatus.REFUNDED:
                    raise serializers.ValidationError({'detail': 'Срок оформления истёк. Повторите заказ.'})
                return existing
            return self.create(data)
        if any(row.get('combo_group') or row.get('gift') for row in data['items']):
            return self.create(data)
        candidate = self._find_reusable_unpaid_order(data['phone'], data['items'])
        if candidate is not None and candidate.customer_id == customer.pk:
            fields = ('customer_name', 'delivery_type', 'address', 'address_locality',
                      'address_entrance', 'address_floor', 'address_apartment',
                      'delivery_time_type', 'delivery_time', 'payment_type', 'comment')
            same = all(str(getattr(candidate, field) or '') == str(data.get(field) or '')
                       for field in fields)
            requested = data.get('bonus_spent', 0)
            if (same and requested == candidate.bonus_spent
                    and (candidate.birthday_year or not available_year(customer))):
                # Recheck delivery against the saved discounted merchandise amount.
                base = candidate.products_total - candidate.discount_amount - candidate.bonus_spent
                if calculate_delivery_price(data['delivery_type'], base if native_delivery_pricing() else candidate.products_total) == candidate.delivery_price:
                    return candidate
        return self.create(data)

    @transaction.atomic
    def create(self, validated_data):
        items_data = validated_data.pop('items')
        requested_bonus_spent = validated_data.pop('bonus_spent', 0)

        phone = validated_data['phone']
        customer_name = validated_data.get('customer_name', '').strip()
        delivery_type = validated_data.get('delivery_type')

        if not validated_data.get('address_locality'):
            default_locality = get_default_locality(delivery_type)
            if default_locality:
                validated_data['address_locality'] = default_locality

        if (
            not delivery_requires_address(delivery_type)
            and not (validated_data.get('address') or '').strip()
        ):
            validated_data['address'] = (
                validated_data.get('address_locality')
                or get_delivery_zone_title(delivery_type)
                or 'Без адреса'
            )

        order_address = (validated_data.get('address') or '').strip()

        customer, created = Customer.objects.get_or_create(
            phone=phone,
            defaults={
                'name': customer_name,
                'default_address': order_address
                if delivery_requires_address(delivery_type)
                else '',
                'first_order_discount_available': APP_FIRST_ORDER_DISCOUNT_ENABLED,
                'first_order_discount_used': False,
            },
        )
        customer = Customer.objects.select_for_update().get(pk=customer.pk)

        self._sync_customer_for_checkout(
            customer=customer,
            customer_name=customer_name,
            order_address=order_address,
            delivery_type=delivery_type,
        )

        apply_offers(items_data, customer)
        pricing = self._calculate_order_pricing(
            customer=customer,
            items_data=items_data,
            delivery_type=delivery_type,
            requested_bonus_spent=requested_bonus_spent,
        )

        # A tariff refresh or customer lock can take checkout past closing time.
        check_holiday_pause(timezone.now())
        order = Order.objects.create(
            **validated_data,
            customer=customer,
            products_total=pricing['products_total'],
            delivery_price=pricing['delivery_price'],
            discount_amount=pricing['discount_amount'],
            birthday_year=pricing['birthday_year'],
            pickup_percent=pricing['program'].pickup_discount_percent,
            birthday_percent=pricing['program'].birthday_percent,
            earn_percent=pricing['earn_percent'],
            first_gift=any(r.get('_rule') and r['_rule'].first_only for r in items_data),
            bonus_spent=pricing['bonus_spent'],
            bonus_earned=pricing['bonus_earned'],
            first_order_discount_applied=pricing['first_order_discount_applied'],
            total_price=pricing['total_price'],
            payment_status=Order.PaymentStatus.UNPAID,
            payment_amount=pricing['total_price'],
        )

        order_items = []

        for item_data, cost in zip(items_data, pricing['birthday_prices']):
            quantity = item_data['quantity']
            price = item_data['price']

            order_items.append(
                OrderItem(
                    offer_label=item_data.get('offer_label', ''),
                    birthday_unit_price=cost if order.birthday_year else None,
                    order=order,
                    product_title=item_data['product_title'],
                    variant_title=item_data.get('variant_title', ''),
                    product_api_id=item_data.get('product_api_id', ''),
                    saby_id=item_data.get('saby_id'),
                    quantity=quantity,
                    price=price,
                    total_price=quantity * price,
                )
            )

        OrderItem.objects.bulk_create(order_items)

        customer_bonus_update_fields = []

        if pricing['bonus_spent'] > 0:
            customer.bonus_balance -= pricing['bonus_spent']

            product_titles = []
            for item in order_items:
                title = item.product_title
                if item.variant_title:
                    title = f'{title} ({item.variant_title})'
                product_titles.append(f'{title} ×{item.quantity}')

            products_label = (
                ', '.join(product_titles) if product_titles else 'товары'
            )

            BonusTransaction.objects.create(
                customer=customer,
                transaction_type=BonusTransaction.TransactionType.SPEND,
                amount=-pricing['bonus_spent'],
                order_id=order.id,
                comment=(
                    f'Списание по заказу #{order.id}: {products_label}'
                ),
            )
            customer_bonus_update_fields.append('bonus_balance')

        # Начисление бонусов на локальный баланс — после оплаты (_record_bonus_earn).
        # Здесь только фиксируем ожидаемую сумму в order.bonus_earned.

        if customer_bonus_update_fields:
            customer_bonus_update_fields.append('updated_at')
            customer.save(
                update_fields=list(set(customer_bonus_update_fields)),
            )

        return order


class OrderItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderItem
        fields = (
            'id',
            'product_title',
            'offer_label',
            'variant_title',
            'product_api_id',
            'saby_id',
            'quantity',
            'price',
            'total_price',
        )


class OrderSerializer(serializers.ModelSerializer):
    items = OrderItemSerializer(many=True, read_only=True)
    customer_id = serializers.IntegerField(
        source='customer.id',
        read_only=True,
        allow_null=True,
    )

    class Meta:
        model = Order
        fields = (
            'id',
            'customer_id',
            'phone',
            'customer_name',
            'delivery_type',
            'address',
            'delivery_time_type',
            'delivery_time',
            'payment_type',
            'payment_status',
            'payment_amount',
            'payment_provider',
            'payment_external_id',
            'payment_url',
            'paid_at',
            'comment',
            'products_total',
            'delivery_price',
            'discount_amount',
            'birthday_year', 'birthday_percent',
            'bonus_spent',
            'bonus_earned',
            'first_order_discount_applied',
            'total_price',
            'status',
            'saby_order_number',
            'saby_sale_id',
            'saby_external_id',
            'created_at',
            'updated_at',
            'items',
        )

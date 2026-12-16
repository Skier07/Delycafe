from collections import defaultdict

from django.utils import timezone
from django.db.models import Prefetch, Q
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from catalog.models import Product, ProductVariant
from catalog.preorder import product_can_order_now
from catalog.serializers import ProductSerializer

from customers.authentication import get_request_customer

from .models import Combo, MenuOffer, Order, GiftRule, BonusProgram
from .promotions import discounted_unit_price


LUNCH_CATEGORIES = ('Супы', 'Салаты', 'Напитки')


def available_products(manager, category, size=""):
    variants = ProductVariant.objects.filter(is_active=True, saby_id__gt=0, price__gt=0)
    if category == 'Пицца':
        size = 'Маленькая'
    if size:
        variants = variants.filter(title=size)
    products = manager.filter(
        is_active=True, category__is_active=True,
        category__show_in_app=True,
    ).select_related('category').prefetch_related(
        'gallery_images', Prefetch('variants', queryset=variants, to_attr='active_variants'),
    ).order_by('sort_order', 'pk')
    result = []
    for product in products:
        if category and product.category.title != category:
            continue
        if not product_can_order_now(product):
            continue
        if not product.has_variants:
            if size or not product.saby_id or product.price <= 0:
                continue
            product.active_variants = []
        elif not product.active_variants:
            continue
        result.append(product)
    return result


def combo_groups(combo):
    return [(slot.label, available_products(slot.products, None)) for slot in combo.slots.all()]


def is_legacy_lunch(combo, slots):
    # Older builds send only a group UUID, with categories identifying each slot.
    return (combo.legacy_lunch_id is not None
            and tuple(s.label for s in slots) == LUNCH_CATEGORIES
            and all(not s.products.exclude(category__title=s.label).exists() for s in slots))


def first_gift_available(customer):
    if not getattr(customer, 'pk', None):
        return False
    return not Order.objects.filter(customer=customer).filter(
        Q(payment_status__in=[Order.PaymentStatus.PAID, Order.PaymentStatus.REFUNDED])
        | Q(first_gift=True, payment_status=Order.PaymentStatus.UNPAID)
    ).exists()


def gift_rules(request):
    now = timezone.localtime()
    first = None
    for rule in GiftRule.objects.filter(enabled=True).order_by('pk').prefetch_related('categories', 'products'):
        if not rule.active_at(now):
            continue
        if rule.first_only:
            if first is None:
                first = first_gift_available(get_request_customer(request))
            if not first:
                continue
        choices = available_products(rule.gifts, None, rule.gift_size)
        if choices:
            yield dict(
                id=rule.pk, title=rule.title, description=rule.description,
                banner=request.build_absolute_uri(rule.banner.url) if rule.banner else '',
                categories=[c.title for c in rule.categories.all()],
                category_products=[str(pk) for pk in Product.objects.filter(
                    category_id__in=[c.pk for c in rule.categories.all()], is_active=True,
                ).values_list('pk', flat=True)],
                first_only=rule.first_only,
                products={str(p.pk): p.title for p in rule.products.all()},
                size=rule.size, quantity=rule.quantity, min_total=rule.min_total,
                limit=rule.limit, stackable=rule.stackable, allow_combo=rule.allow_combo,
                allow_spend=rule.allow_spend, allow_earn=rule.allow_earn,
                gifts=ProductSerializer(choices, many=True, context={'request': request}).data,
            )


class OffersView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        offer = MenuOffer.objects.first()
        data = {'gift_rules': list(gift_rules(request)), 'promotions': BonusProgram.current().public()}
        if offer and offer.gift_enabled:
            data['gifts'] = ProductSerializer(
                available_products(offer.gifts, 'Пицца'), many=True, context={'request': request},
            ).data
        combos = []
        for combo in Combo.objects.filter(enabled=True).order_by('pk').prefetch_related('slots'):
            slots = list(combo.slots.all())
            products = combo_groups(combo)
            if len(products) < 2 or not all(items for _, items in products):
                continue
            groups = [ProductSerializer(items, many=True, context={'request': request}).data
                      for _, items in products]
            if 'groups' not in data and is_legacy_lunch(combo, slots):
                data.update(title=combo.title, percent=combo.percent, groups=groups)
            else:
                combos.append(dict(id=combo.pk, title=combo.title, percent=combo.percent,
                                   groups=groups, labels=[s.label for s in slots],
                                   slots=[s.pk for s in slots]))
        if combos:
            data['combos'] = combos
        return Response(data, headers={'Cache-Control': 'private, no-store'})


def apply_offers(rows, customer=None):
    """Only trusted catalog identities and prices reach this point."""
    groups = defaultdict(list)
    gifts = []
    large = 0
    for row in rows:
        if row.get('gift_rule') and not row.get('gift'):
            raise serializers.ValidationError({'items': 'Неверно указана акция с подарком.'})
        if (row.get('combo_id') or row.get('combo_slot')) and not row.get('combo_group'):
            raise serializers.ValidationError({'items': 'Не указан набор комбо.'})
        if row.get('combo_group'):
            groups[row['combo_group']].append(row)
        elif row.get('gift'):
            gifts.append(row)
        elif (row.get('catalog_category') == 'пицца' and row['variant_title'] == 'Большая'
              and row['price'] > 0):
            large += row['quantity']
    if not groups and not gifts:
        return
    if groups:
        selected = {row['combo_id'] for row in rows if row.get('combo_id')}
        query = Q(pk__in=selected)
        if any(not group[0].get('combo_id') for group in groups.values()):
            query |= Q(legacy_lunch_id__isnull=False)
        custom = {c.pk: c for c in Combo.objects.select_for_update().filter(
            query, enabled=True,
        ).order_by('pk').prefetch_related('slots__products')}
        for number, group in enumerate(groups.values(), 1):
            key = group[0].get('combo_id')
            if key:
                combo = custom.get(key)
                if not combo:
                    raise serializers.ValidationError({'items': 'Комбо больше недоступно.'})
                allowed = {s.pk: {p.pk for p in s.products.all()} for s in combo.slots.all()}
                slot = 'combo_slot'
            else:
                combo = next((c for c in custom.values() if c.legacy_lunch_id), None)
                if (not combo or not is_legacy_lunch(combo, list(combo.slots.all()))
                        or any(r.get('combo_slot') for r in group)):
                    raise serializers.ValidationError({'items': 'Обед больше недоступен.'})
                allowed = {s.label.casefold(): {p.pk for p in s.products.all()} for s in combo.slots.all()}
                slot = 'catalog_category'
            if (len(allowed) < 2 or len(group) != len(allowed)
                    or {row.get('combo_id') for row in group} != {key}
                    or {row.get(slot) for row in group} != set(allowed)
                    or len({row['quantity'] for row in group}) != 1):
                raise serializers.ValidationError({'items': 'Комбо изменилось. Соберите его заново.'})
            for row in group:
                product_id = int(row['product_api_id'].removeprefix('api_'))
                if (row.get('gift') or row['price'] <= 0
                        or product_id not in allowed[row[slot]]):
                    raise serializers.ValidationError({'items': 'Блюдо недоступно в комбо.'})
                row['price'] = discounted_unit_price(row['price'], combo.percent)
                row['offer_label'] = f'Комбо {number} · {combo.title}'
    if any(row.get('gift_rule') for row in gifts):
        apply_gift_rules(rows, gifts, customer, bool(groups))
    elif gifts:
        offer = MenuOffer.objects.select_for_update().first()
        gift = gifts[0]
        if (not offer or not offer.gift_enabled or large < 2 or len(gifts) != 1 or gift['quantity'] != 1
                or gift['price'] <= 0 or gift['catalog_category'] != 'пицца'
                or gift['variant_title'] != 'Маленькая'
                or not offer.gifts.filter(pk=int(gift['product_api_id'].removeprefix('api_'))).exists()):
            raise serializers.ValidationError({'items': 'Проверьте подарок и две большие пиццы.'})
        gift.update(price=0, offer_label='Подарок')


def apply_gift_rules(rows, gifts, customer, has_combo):
    selected = defaultdict(list)
    for row in gifts:
        selected[row.get('gift_rule')].append(row)
    rules = list(GiftRule.objects.select_for_update().filter(
        pk__in=selected, enabled=True,
    ).order_by('pk').prefetch_related('categories', 'products', 'gifts'))
    if len(rules) != len(selected) or (len(rules) > 1 and not all(r.stackable for r in rules)):
        raise serializers.ValidationError({'items': 'Подарки недоступны или не совместимы. Обновите корзину.'})

    paid = [r for r in rows if not r.get('gift') and r['price'] > 0]
    total = sum(r['quantity'] * r['price'] for r in paid)
    now = timezone.localtime()
    for rule in rules:
        categories = {c.pk for c in rule.categories.all()}
        products = {p.pk for p in rule.products.all()}
        # A plain threshold also admits a cart made up entirely of combos.
        plain = rule.quantity == 1 and not (categories or products or rule.size)
        count = sum(
            r['quantity'] for r in paid
            if (plain or not r.get('combo_group'))
            and (not rule.size or rule.size == r['variant_title'])
            and (not (categories or products) or r['catalog_category_id'] in categories
                 or int(r['product_api_id'].removeprefix('api_')) in products)
        )
        choices = selected[rule.pk]
        allowed = {p.pk for p in rule.gifts.all()}
        if (not rule.active_at(now) or not total or total < rule.min_total
                or count < rule.quantity or (has_combo and not rule.allow_combo)
                or (rule.first_only and not first_gift_available(customer))
                or sum(r['quantity'] for r in choices) > rule.limit):
            raise serializers.ValidationError({'items': f'Проверьте условия акции «{rule.title}».'})
        for row in choices:
            if (row['price'] <= 0 or int(row['product_api_id'].removeprefix('api_')) not in allowed
                    or (rule.gift_size and row['variant_title'] != rule.gift_size)):
                raise serializers.ValidationError({'items': 'Этот подарок недоступен. Выберите другой.'})
            row.update(price=0, offer_label=f'Подарок · {rule.title}', _rule=rule)

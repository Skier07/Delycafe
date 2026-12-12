from collections import defaultdict

from django.db.models import Prefetch, Q
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from catalog.models import ProductVariant
from catalog.preorder import product_can_order_now
from catalog.serializers import ProductSerializer

from .models import Combo, MenuOffer
from .promotions import discounted_unit_price


LUNCH_CATEGORIES = ('Супы', 'Салаты', 'Напитки')


def available_products(manager, category):
    variants = ProductVariant.objects.filter(is_active=True, saby_id__gt=0, price__gt=0)
    if category == 'Пицца':
        variants = variants.filter(title='Маленькая')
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
            if category == 'Пицца' or not product.saby_id or product.price <= 0:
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


class OffersView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        offer = MenuOffer.objects.first()
        data = {}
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
        return Response(data)


def apply_offers(rows):
    """Only trusted catalog identities and prices reach this point."""
    groups = defaultdict(list)
    gifts = []
    large = 0
    for row in rows:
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
    if gifts:
        offer = MenuOffer.objects.select_for_update().first()
        gift = gifts[0]
        if (not offer or not offer.gift_enabled or large < 2 or len(gifts) != 1 or gift['quantity'] != 1
                or gift['price'] <= 0 or gift['catalog_category'] != 'пицца'
                or gift['variant_title'] != 'Маленькая'
                or not offer.gifts.filter(pk=int(gift['product_api_id'].removeprefix('api_'))).exists()):
            raise serializers.ValidationError({'items': 'Проверьте подарок и две большие пиццы.'})
        gift.update(price=0, offer_label='Подарок')

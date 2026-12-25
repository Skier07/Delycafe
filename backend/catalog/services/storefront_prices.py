from django.db.models import Q

from catalog.models import Product


def refresh_storefront_prices(changed_product_ids=()):
    # Исправляем и ранее сохранённую цену пиццы при неизменных ценах размеров.
    products = Product.objects.filter(
        Q(category__title__iexact='Пицца') | Q(pk__in=changed_product_ids),
        has_variants=True,
    ).select_related('category').prefetch_related('variants')

    updated = 0
    for product in products:
        is_pizza = product.category.title.strip().casefold() == 'пицца'
        active = [
            v for v in product.variants.all()
            if v.is_active and (not is_pizza or v.price > 0)
        ]
        if not active:
            continue

        price = min(v.price for v in active)
        if is_pizza:
            price = next(
                (v.price for v in active if v.title.strip().casefold() == 'средняя'),
                price,
            )

        if product.price != price:
            product.price = price
            product.save(update_fields=['price'])
            updated += 1
    return updated

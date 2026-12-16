import 'package:delycafe/models/cart_item.dart';
import 'package:delycafe/models/catalog_item.dart';
import 'package:delycafe/models/content_post.dart';
import 'package:delycafe/utils/catalog_ids.dart';

class GiftRule {
  final int id, quantity, minTotal, limit;
  final String title, description, banner, size;
  final List<String> categories;
  final Set<String> categoryProducts;
  final bool firstOnly;
  final Map<String, String> products;
  final bool stackable, allowCombo;
  final bool? allowSpend, allowEarn;
  final List<CatalogItem> gifts;

  const GiftRule(
      {required this.id,
      required this.title,
      required this.gifts,
      this.quantity = 1,
      this.minTotal = 0,
      this.limit = 1,
      this.size = '',
      this.description = '',
      this.banner = '',
      this.categories = const [],
      this.categoryProducts = const {},
      this.firstOnly = false,
      this.products = const {},
      this.stackable = false,
      this.allowCombo = true,
      this.allowSpend,
      this.allowEarn});

  factory GiftRule.pizza(List<CatalogItem> gifts) => GiftRule(
      id: 0,
      title: 'Маленькая пицца в подарок',
      gifts: gifts,
      quantity: 2,
      categories: const ['Пицца'],
      size: 'Большая');

  factory GiftRule.fromJson(Map<String, dynamic> data) => GiftRule(
      id: data['id'],
      title: data['title'],
      description: data['description'],
      banner: data['banner'],
      size: data['size'],
      quantity: data['quantity'],
      minTotal: data['min_total'],
      limit: data['limit'],
      stackable: data['stackable'],
      allowCombo: data['allow_combo'],
      allowSpend: data['allow_spend'],
      allowEarn: data['allow_earn'],
      categories: List<String>.from(data['categories']),
      categoryProducts: Set<String>.from(data['category_products'] ?? []),
      firstOnly: data['first_only'] == true,
      products: Map<String, String>.from(data['products']),
      gifts: [for (final row in data['gifts']) CatalogItem.fromJson(row)]);

  int count(List<CartItem> items) {
    final plain =
        quantity == 1 && size.isEmpty && categories.isEmpty && products.isEmpty;
    var count = 0;
    for (final item in items) {
      if (item.gift ||
          (!plain && item.comboGroup != null) ||
          item.unitPrice <= 0) {
        continue;
      }
      if (size.isNotEmpty && size != item.variant?.title) continue;
      if (categories.isNotEmpty || products.isNotEmpty) {
        final pk = CatalogIds.orderProductApiId(item.product.id);
        final matches =
            id == 0 ? item.largePizza : categoryProducts.contains(pk);
        if (!matches && !products.containsKey(pk)) {
          continue;
        }
      }
      count += item.quantity;
    }
    return count;
  }

  bool eligible(List<CartItem> items) =>
      (allowCombo || !items.any((i) => i.comboGroup != null)) &&
      count(items) >= quantity &&
      items.fold<int>(0, (n, i) => n + i.totalPrice) >= minTotal;

  bool accepts(CartItem item) => gifts.any((p) =>
      p.id == item.product.id &&
      (p.variants.isEmpty
          ? item.variant == null
          : p.variants.any((v) => v.id == item.variant?.id)));

  String get condition {
    if (id == 0) return 'За две большие пиццы';
    final names = [...categories, ...products.values];
    return [
      if (firstOnly) 'Первый заказ',
      if (names.isNotEmpty) names.join(' / '),
      if (size.isNotEmpty) size,
      if (quantity > 1 || names.isNotEmpty || size.isNotEmpty)
        'от $quantity шт.',
      if (minTotal > 0) 'от $minTotal ₽',
      if (!allowCombo) 'без комбо',
    ].join(' · ');
  }
}

class BonusPolicy {
  final bool spend, earn;
  BonusPolicy(PromotionPercents p, Iterable<GiftRule> gifts, bool combo)
      : spend = p.enabled &&
            p.maxSpendPercent > 0 &&
            (!combo || p.comboSpend) &&
            gifts.every((g) => g.allowSpend ?? p.giftSpend),
        earn = p.enabled &&
            p.earnPercent > 0 &&
            (!combo || p.comboEarn) &&
            gifts.every((g) => g.allowEarn ?? p.giftEarn);

  String get selectionNotice {
    if (!spend && !earn) {
      return 'Если выберете подарок, бонусы за весь заказ не спишутся и не начислятся.';
    }
    if (!spend) {
      return 'Если выберете подарок, списать бонусы за заказ не получится.';
    }
    if (!earn) return 'Если выберете подарок, бонусы за заказ не начислятся.';
    return '';
  }

  String get notice {
    if (!spend && !earn) {
      return 'Бонусы за весь заказ не списываются и не начисляются.';
    }
    if (!spend) return 'Списать бонусы за этот заказ нельзя.';
    if (!earn) return 'Бонусы за этот заказ не начисляются.';
    return '';
  }
}

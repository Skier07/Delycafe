import 'package:delycafe/models/catalog_item.dart';

import 'package:delycafe/models/gift_rule.dart';

class CartItem {
  final GiftRule? giftRule;
  final CatalogItem product;
  final ProductVariant? variant;
  int quantity;
  final String? comboGroup;
  final int? comboId;
  final int? comboSlot;
  final String? comboTitle;
  final int comboPercent;
  final bool gift;

  CartItem({
    required this.product,
    this.variant,
    this.quantity = 1,
    this.comboGroup,
    this.comboId,
    this.comboSlot,
    this.comboTitle,
    this.comboPercent = 0,
    this.gift = false,
    this.giftRule,
  });

  int get regularPrice => variant?.price ?? product.price;
  int get unitPrice => gift ? 0 : regularPrice * (100 - comboPercent) ~/ 100;
  bool get largePizza =>
      !gift &&
      comboGroup == null &&
      product.category.trim().toLowerCase() == 'пицца' &&
      variant?.title == 'Большая' &&
      regularPrice > 0;

  int get totalPrice => unitPrice * quantity;

  String get displayTitle {
    if (variant == null) return product.title;
    return '${product.title} (${variant!.title})';
  }

  String get displayWeight {
    return variant?.weight ?? product.weight ?? '';
  }
}

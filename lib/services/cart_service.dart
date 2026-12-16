import 'package:delycafe/models/gift_rule.dart';
import 'package:delycafe/models/cart_item.dart';
import 'package:delycafe/models/catalog_item.dart';
import 'package:delycafe/utils/catalog_ids.dart';
import 'package:flutter/material.dart';
import 'package:uuid/uuid.dart';

class CartService extends ChangeNotifier {
  final List<CartItem> _items = [];

  List<CartItem> get items => List.unmodifiable(_items);

  int get totalItems {
    var total = 0;

    for (final item in _items) {
      total += item.quantity;
    }

    return total;
  }

  int get totalPrice {
    var total = 0;

    for (final item in _items) {
      total += item.totalPrice;
    }

    return total;
  }

  bool get isEmpty => _items.isEmpty;

  int get largePizzas =>
      _items.where((i) => i.largePizza).fold<int>(0, (n, i) => n + i.quantity);

  void addCombo(String title, int percent, List<CartItem> choices,
      {int? id, List<int> slots = const []}) {
    if (choices.length < 2 ||
        (id == null ? choices.length != 3 : choices.length != slots.length)) {
      return;
    }
    final group = const Uuid().v4();
    for (final (index, item) in choices.indexed) {
      _items.add(CartItem(
          comboId: id,
          comboSlot: id == null ? null : slots[index],
          product: item.product,
          variant: item.variant,
          comboGroup: group,
          comboTitle: title,
          comboPercent: percent));
    }
    _pruneGifts();
    notifyListeners();
  }

  List<GiftRule> get selectedGifts =>
      _items.map((i) => i.giftRule).whereType<GiftRule>().toList();
  bool get hasCombo => _items.any((i) => i.comboGroup != null);

  bool compatible(GiftRule rule) => selectedGifts
      .every((g) => g.id == rule.id || (rule.stackable && g.stackable));

  void chooseGift(GiftRule rule, CartItem item, {CartItem? replace}) {
    if (!rule.eligible(_items) || !compatible(rule) || !rule.accepts(item)) {
      return;
    }
    if (replace != null &&
        (replace.giftRule?.id != rule.id || !_items.contains(replace))) {
      return;
    }
    if (replace == null &&
        selectedGifts.where((g) => g.id == rule.id).length >= rule.limit) {
      return;
    }
    if (replace != null) _items.remove(replace);
    _items.add(CartItem(
        product: item.product,
        variant: item.variant,
        gift: true,
        giftRule: rule));
    notifyListeners();
  }

  // Keep the customer's selection until they explicitly remove a discontinued gift.
  // Never turn it into a paid product on refresh.
  void refreshGiftRules(List<GiftRule> rules) {
    final byId = {for (final rule in rules) rule.id: rule};
    var changed = false;
    for (final (index, item) in _items.indexed) {
      final current = byId[item.giftRule?.id];
      if (current == null || !current.accepts(item)) continue;
      final product = current.gifts.firstWhere((p) => p.id == item.product.id);
      final variant =
          product.variants.where((v) => v.id == item.variant?.id).firstOrNull;
      _items[index] = CartItem(
          product: product, variant: variant, gift: true, giftRule: current);
      changed = true;
    }
    if (changed) notifyListeners();
  }

  bool giftsValid(List<GiftRule> rules) {
    final byId = {for (final rule in rules) rule.id: rule};
    for (final item in _items.where((item) => item.gift)) {
      final rule = byId[item.giftRule?.id];
      if (rule == null ||
          !rule.accepts(item) ||
          !rule.eligible(_items) ||
          !compatible(rule) ||
          selectedGifts.where((g) => g.id == rule.id).length > rule.limit) {
        return false;
      }
    }
    return true;
  }

  void _pruneGifts() {
    final items = this.items;
    _items.removeWhere((i) => i.gift && i.giftRule?.eligible(items) != true);
  }

  void addToCart(
    CatalogItem product, {
    ProductVariant? variant,
    int quantity = 1,
  }) {
    if (quantity < 1) {
      return;
    }

    final index = _items.indexWhere(
      (item) =>
          !item.gift &&
          item.comboGroup == null &&
          item.product.id == product.id &&
          item.variant?.id == variant?.id,
    );

    if (index != -1) {
      _items[index].quantity += quantity;
    } else {
      _items.add(
        CartItem(
          product: product,
          variant: variant,
          quantity: quantity,
        ),
      );
    }

    notifyListeners();
  }

  void increaseCartItem(CartItem cartItem) {
    if (cartItem.gift) return;
    for (final item in groupFor(cartItem)) {
      item.quantity++;
    }
    notifyListeners();
  }

  List<CartItem> groupFor(CartItem item) => item.comboGroup == null
      ? [item]
      : _items.where((i) => i.comboGroup == item.comboGroup).toList();

  void decreaseCartItem(CartItem cartItem) {
    for (final item in groupFor(cartItem)) {
      if (--item.quantity <= 0) _items.remove(item);
    }
    _pruneGifts();
    notifyListeners();
  }

  List<Map<String, dynamic>> toOrderApiItems() {
    return _items.map((cartItem) {
      final product = cartItem.product;
      final variant = cartItem.variant;

      final price = variant?.price ?? product.price;
      final sabyId = CatalogIds.orderSabyId(
        catalogProductId: product.id,
        productSabyId: product.sabyId,
        variantSabyId: variant?.sabyId,
      );

      return {
        if (cartItem.comboGroup != null) 'combo_group': cartItem.comboGroup,
        if (cartItem.comboId != null) 'combo_id': cartItem.comboId,
        if (cartItem.comboSlot != null) 'combo_slot': cartItem.comboSlot,
        if (cartItem.gift) 'gift': true,
        if ((cartItem.giftRule?.id ?? 0) > 0)
          'gift_rule': cartItem.giftRule!.id,
        'product_title': product.title,
        'variant_title': variant?.title ?? '',
        'product_api_id': CatalogIds.orderProductApiId(product.id),
        'saby_id': sabyId,
        'quantity': cartItem.quantity,
        'price': price,
      };
    }).toList();
  }

  void clearCart() {
    _items.clear();
    notifyListeners();
  }

  void clear() {
    clearCart();
  }
}

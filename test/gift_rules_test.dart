import 'package:delycafe/models/cart_item.dart';
import 'package:delycafe/models/catalog_item.dart';
import 'package:delycafe/models/content_post.dart';
import 'package:delycafe/models/gift_rule.dart';
import 'package:delycafe/services/cart_service.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:delycafe/screens/combo_screen.dart';
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

void main() {
  const pizza = CatalogItem(
      id: 'api_42',
      title: 'Пицца',
      category: 'Пицца',
      price: 800,
      image: '',
      description: '');
  const large =
      ProductVariant(id: '99', title: 'Большая', price: 800, sabyId: 99);
  const drink = CatalogItem(
      id: 'api_10',
      title: 'Морс',
      category: 'Напитки',
      price: 120,
      image: '',
      description: '',
      sabyId: 10);
  const rule = GiftRule(
      id: 7,
      title: 'Напиток',
      gifts: [drink],
      limit: 2,
      size: 'Большая',
      quantity: 2,
      minTotal: 1600,
      products: {'42': 'Пицца'},
      allowSpend: true,
      allowCombo: false);

  test('Подарки добавляются по выбору, уходят при уменьшении количества', () {
    final cart = CartService();
    cart.addToCart(pizza, variant: large);
    final gift = CartItem(product: drink);
    cart.chooseGift(rule, gift);
    expect(cart.selectedGifts, isEmpty);
    cart.increaseCartItem(cart.items.first);
    expect(cart.selectedGifts, isEmpty);
    for (var i = 0; i < 3; i++) {
      cart.chooseGift(rule, gift);
    }
    expect(cart.selectedGifts.length, 2);
    expect(cart.totalPrice, 1600);
    expect(cart.toOrderApiItems().last['gift_rule'], 7);
    expect(cart.toOrderApiItems().last['gift'], true);
    expect(cart.toOrderApiItems().first.containsKey('gift_rule'), false);
    cart.decreaseCartItem(cart.items.last);
    expect(cart.selectedGifts.length, 1);
    cart.decreaseCartItem(cart.items.first);
    expect(cart.selectedGifts, isEmpty);
  });

  testWidgets('Подарок в узкой корзине с крупным шрифтом', (tester) async {
    final cart = CartService()..addToCart(pizza, variant: large, quantity: 2);
    addTearDown(cart.dispose);
    await tester.pumpWidget(ChangeNotifierProvider.value(
        value: cart,
        child: MaterialApp(
            home: MediaQuery(
                data: const MediaQueryData(textScaler: TextScaler.linear(1.8)),
                child: Scaffold(
                    body: SizedBox(
                        width: 320,
                        child: ListView(
                            padding: const EdgeInsets.all(16),
                            children: [
                              GiftCard(rule, PromotionPercents.fallback())
                            ])))))));
    await tester.pumpAndSettle();
    expect(find.text('Выбрать подарок'), findsOneWidget);
    cart.chooseGift(rule, CartItem(product: drink));
    await tester.pumpAndSettle();
    expect(find.text('Заменить'), findsOneWidget);
    expect(cart.giftsValid([]), isFalse);
    cart.refreshGiftRules([
      const GiftRule(
          id: 7, title: 'Новое условие', gifts: [drink], allowSpend: false)
    ]);
    expect(cart.selectedGifts.first.allowSpend, isFalse);
    expect(tester.takeException(), isNull);
  });

  test('Комбо исключает несовместимый подарок', () {
    final cart = CartService()..addToCart(pizza, variant: large, quantity: 2);
    cart.chooseGift(rule, CartItem(product: drink));
    expect(cart.selectedGifts.length, 1);
    cart.addCombo(
        'Обед', 10, [CartItem(product: drink), CartItem(product: drink)],
        id: 3, slots: [1, 2]);
    expect(cart.selectedGifts, isEmpty);
    expect(rule.eligible(cart.items), isFalse);
  });

  test('Настройки программы, нули и переопределение отдельной акции', () {
    final p = PromotionPercents.fromJson({
      'earn_percent': 0,
      'pickup_discount_percent': 0,
      'combo_spend': false
    });
    expect(p.pickupDiscountPercent, 0);
    expect(BonusPolicy(p, [], false).earn, isFalse);
    expect(BonusPolicy(p, [rule], false).spend, isTrue);
    expect(BonusPolicy(p, [rule], true).spend, isFalse);
    expect(
        BonusPolicy(
                PromotionPercents.fromJson({'enabled': false}), [rule], false)
            .spend,
        isFalse);
    expect(BonusPolicy(p, [rule, GiftRule.pizza([])], false).spend, isFalse);
  });
}

import 'package:delycafe/features/auth/auth_screen.dart';
import 'package:delycafe/models/menu_offers.dart';
import 'package:delycafe/screens/combo_screen.dart';
import 'package:delycafe/exceptions/auth_required_exception.dart';
import 'package:delycafe/ui/components/glass/glass_back_button.dart';
import 'dart:async';

import 'package:delycafe/screens/order_payment_screen.dart';
import 'package:delycafe/services/api_auth_storage.dart';
import 'package:delycafe/services/auth_service.dart';
import 'package:delycafe/services/cart_service.dart';
import 'package:delycafe/services/checkout_draft_service.dart';
import 'package:delycafe/services/legal_consent_service.dart';
import 'package:delycafe/services/order_api_service.dart';
import 'package:delycafe/services/payment_api_service.dart';
import 'package:delycafe/ui/tokens/app_colors.dart';
import 'package:delycafe/utils/checkout_error.dart';
import 'package:delycafe/utils/haptic_feedback.dart';
import 'package:delycafe/utils/url_allowlist.dart';
import 'package:delycafe/widgets/checkout/guest_checkout_form.dart';
import 'package:delycafe/widgets/checkout/price_change_dialog.dart';
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

class CheckoutScreens extends StatefulWidget {
  const CheckoutScreens({super.key});

  @override
  State<CheckoutScreens> createState() => _CheckoutScreensState();
}

class _CheckoutScreensState extends State<CheckoutScreens> {
  late Future<MenuOffers> _offers;
  String? _phone;
  late final AppLifecycleListener _lifecycle;

  void _loadOffers() {
    final request = MenuOffers.load();
    _offers = request;
    request.then((offers) {
      if (!mounted || request != _offers || offers.promotions == null) return;
      context.read<CartService>().refreshGiftRules(offers.giftRules);
    });
  }

  void _refreshOffers() {
    if (mounted) setState(_loadOffers);
  }

  @override
  void dispose() {
    _lifecycle.dispose();
    super.dispose();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final phone = Provider.of<AuthService>(context).currentUser?.phone ?? '';
    if (_phone != phone) {
      _phone = phone;
      _loadOffers();
    }
  }

  @override
  void initState() {
    super.initState();
    _lifecycle = AppLifecycleListener(onResume: _refreshOffers);

    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;

      final auth = context.read<AuthService>();
      if (auth.isLoggedIn) {
        unawaited(auth.refreshCurrentUser());
      }
    });
  }

  Future<void> _finishPaidCheckout(OrderCreateResult order) async {
    final auth = context.read<AuthService>();
    final cart = context.read<CartService>();
    try {
      if (auth.isLoggedIn) await auth.refreshCurrentUser();
    } catch (error) {
      debugPrint('Не удалось обновить бонусы после оплаты: $error');
    }
    if (!mounted) return;
    cart.clearCart();
    await OrderApiService.clearPendingCheckout();
    await CheckoutDraftService.instance.clear();
    await ApiAuthStorage.instance.clearOrderAccessToken();
    if (!mounted) return;
    final message = order.status == 'canceled'
        ? 'Оплата заказа №${order.id} получена. Свяжитесь с кафе для проверки заказа.'
        : 'Заказ №${order.id} оплачен';
    ScaffoldMessenger.of(context)
        .showSnackBar(SnackBar(content: Text(message)));
    Navigator.pop(context);
  }

  @override
  Widget build(BuildContext context) {
    final cart = context.watch<CartService>();
    final auth = context.watch<AuthService>();
    final user = auth.currentUser;

    return Scaffold(
      backgroundColor: const Color(0xFFFEF7FF),
      appBar: AppBar(
        automaticallyImplyLeading: false,
        backgroundColor: AppColors.header,
        surfaceTintColor: Colors.transparent,
        elevation: 0,
        toolbarHeight: 64,
        titleSpacing: 16,
        title: const Row(
          children: [
            GlassBackButton(),
            SizedBox(width: 12),
            Text(
              'Оформление заказа',
              style: TextStyle(
                color: Colors.white,
                fontSize: 22,
              ),
            ),
          ],
        ),
      ),
      body: cart.items.isEmpty
          ? const Center(
              child: Text(
                'Корзина пуста',
                style: TextStyle(
                  fontSize: 18,
                  fontWeight: FontWeight.w600,
                ),
              ),
            )
          : GestureDetector(
              behavior: HitTestBehavior.translucent,
              onTap: () => FocusManager.instance.primaryFocus?.unfocus(),
              child: ListView(
                padding: const EdgeInsets.fromLTRB(16, 16, 16, 24),
                children: [
                  _CartSummaryCard(cart: cart),
                  FutureBuilder<MenuOffers>(
                    future: _offers,
                    builder: (_, snapshot) {
                      final offers = snapshot.data;
                      if (offers == null || offers.promotions == null) {
                        return const SizedBox.shrink();
                      }
                      final rules = offers.giftRules;
                      return Column(children: [
                        if (!cart.giftsValid(rules))
                          const Padding(
                              padding: EdgeInsets.only(top: 12),
                              child: Text(
                                  'Условия акции изменились. Уберите недоступный подарок из корзины и проверьте выбор.')),
                        for (final rule in rules)
                          GiftCard(rule, offers.promotions!),
                      ]);
                    },
                  ),
                  const SizedBox(height: 24),
                  if (user == null)
                    FilledButton(
                      onPressed: () => Navigator.push<void>(
                          context,
                          MaterialPageRoute(
                              builder: (_) => const AuthScreen())),
                      child: const Text('Войти для оформления заказа'),
                    )
                  else
                    GuestCheckoutForm(
                      key: ValueKey(user.phone),
                      birthdayLines: [
                        for (final item in cart.items)
                          if (item.product.category.trim().toLowerCase() !=
                              'пироги')
                            (
                              unitPrice: item.unitPrice,
                              quantity: item.quantity
                            ),
                      ],
                      cartTotal: cart.totalPrice,
                      cartLines: [
                        for (final item in cart.items)
                          (unitPrice: item.unitPrice, quantity: item.quantity),
                      ],
                      initialName: user.name,
                      initialAddress: user.checkoutAddress,
                      initialPhone: user.phone,
                      savedAddresses: user.addresses,
                      availableBonuses: user.bonusBalance,
                      selectedGifts: cart.selectedGifts,
                      hasCombo: cart.hasCombo,
                      firstOrderDiscountAvailable:
                          user.firstOrderDiscountAvailable,
                      onSubmit: (data) async {
                        final cartService = context.read<CartService>();
                        final legalConsent =
                            context.read<LegalConsentService>();

                        if (cartService.items.isEmpty) {
                          throw Exception('Корзина пуста');
                        }

                        final order = await OrderApiService()
                            .createOrder(
                          phone: data.phone,
                          customerName: data.name,
                          deliveryType: data.deliveryTypeCode,
                          address: data.address,
                          addressLocality: data.addressLocality,
                          addressEntrance: data.addressEntrance,
                          addressFloor: data.addressFloor,
                          addressApartment: data.addressApartment,
                          deliveryTimeType: data.urgency.apiValue,
                          deliveryTime: data.deliveryTime ?? '',
                          paymentType: data.paymentMethod.apiValue,
                          comment: data.comment,
                          items: cartService.toOrderApiItems(),
                          bonusSpent: data.bonusSpent,
                          termsAccepted: legalConsent.termsAccepted,
                          privacyAccepted: legalConsent.privacyAccepted,
                          pdConsentAccepted: legalConsent.pdConsentAccepted,
                          marketingConsentAccepted:
                              legalConsent.marketingAccepted,
                        )
                            .onError<Exception>((error, stack) {
                          if (cartService.selectedGifts.isNotEmpty) {
                            _refreshOffers();
                          }
                          throw error;
                        }).onError<AuthRequiredException>((error, stack) async {
                          if (!context.mounted) throw error;
                          await context.read<AuthService>().logout();
                          if (context.mounted) {
                            await Navigator.push<void>(
                                context,
                                MaterialPageRoute(
                                    builder: (_) => const AuthScreen()));
                          }
                          throw error;
                        });

                        if (order.orderAccessToken.isNotEmpty) {
                          await ApiAuthStorage.instance.saveOrderAccessToken(
                            order.orderAccessToken,
                          );
                        }

                        if (!context.mounted) return;

                        if (order.paymentStatus == 'paid') {
                          await _finishPaidCheckout(order);
                          return;
                        }

                        final accepted = await confirmCheckoutPriceChange(
                          context,
                          previousAmount: data.totalPrice,
                          currentAmount: order.paymentAmount,
                        );
                        if (!accepted || !context.mounted) return;

                        final auth = context.read<AuthService>();
                        try {
                          if (auth.isLoggedIn) {
                            await auth.refreshCurrentUser();
                          }
                        } catch (error) {
                          debugPrint(
                            'Не удалось обновить профиль после оформления заказа: $error',
                          );
                        }

                        if (!context.mounted) return;

                        var paymentUrl = normalizePaymentUrl(order.paymentUrl);
                        var paymentError = order.paymentError?.trim();

                        if (paymentUrl.isEmpty) {
                          try {
                            final session = await PaymentApiService()
                                .createPayment(order.id);
                            paymentUrl =
                                normalizePaymentUrl(session.paymentUrl);
                          } catch (error) {
                            paymentError ??= checkoutErrorMessage(error,
                                fallback: paymentErrorFallback);
                          }
                        }

                        if (paymentUrl.isNotEmpty &&
                            !isAllowedPaymentUrl(paymentUrl)) {
                          try {
                            final session = await PaymentApiService()
                                .createPayment(order.id);
                            final refreshed =
                                normalizePaymentUrl(session.paymentUrl);

                            if (refreshed.isNotEmpty &&
                                isAllowedPaymentUrl(refreshed)) {
                              paymentUrl = refreshed;
                            }
                          } catch (error) {
                            paymentError ??= checkoutErrorMessage(error,
                                fallback: paymentErrorFallback);
                          }
                        }

                        if (paymentUrl.isNotEmpty) {
                          paymentError = null;
                        }

                        if (paymentUrl.isEmpty) {
                          AppHaptics.error();
                          throw Exception(
                            paymentError?.isNotEmpty == true
                                ? paymentError!
                                : 'Не удалось получить ссылку на оплату '
                                    'для заказа №${order.id}.',
                          );
                        }

                        if (!isAllowedPaymentUrl(paymentUrl)) {
                          AppHaptics.error();
                          throw Exception(paymentUrlRejectionHint(paymentUrl));
                        }

                        final paid = await Navigator.push<bool>(
                          context,
                          MaterialPageRoute(
                            builder: (_) => OrderPaymentScreen(
                              orderId: order.id,
                              paymentUrl: paymentUrl,
                              paymentAmount: order.paymentAmount,
                              paymentType: order.paymentType,
                            ),
                          ),
                        );

                        if (!context.mounted) return;

                        if (paid != true) {
                          AppHaptics.error();
                          ScaffoldMessenger.of(context).showSnackBar(
                            SnackBar(
                              content: Text(
                                'Оплата не подтверждена. Если деньги списались, '
                                'проверьте заказ №${order.id} в «Истории заказов» '
                                'перед повторным оформлением.',
                              ),
                            ),
                          );
                          Navigator.pop(context);
                          return;
                        }

                        await _finishPaidCheckout(order);
                      },
                    ),
                ],
              ),
            ),
    );
  }
}

class _CartSummaryCard extends StatelessWidget {
  final CartService cart;

  const _CartSummaryCard({
    required this.cart,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: Colors.white.withValues(alpha: 0.96),
        borderRadius: BorderRadius.circular(20),
        boxShadow: [
          BoxShadow(
            color: Colors.black.withValues(alpha: 0.05),
            blurRadius: 12,
            offset: const Offset(0, 5),
          ),
        ],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text(
            'Ваш заказ',
            style: TextStyle(
              fontSize: 19,
              fontWeight: FontWeight.w800,
            ),
          ),
          const SizedBox(height: 12),
          ...cart.items.map((item) {
            final group = cart.groupFor(item);
            if (group.first != item) return const SizedBox.shrink();
            final unit = group.fold<int>(0, (n, line) => n + line.unitPrice);
            if (item.gift) {
              return Row(children: [
                const Icon(Icons.card_giftcard, color: AppColors.header),
                const SizedBox(width: 8),
                Expanded(child: Text(item.displayTitle)),
                const Text('0 ₽'),
                IconButton(
                    tooltip: 'Убрать подарок',
                    onPressed: () => cart.decreaseCartItem(item),
                    icon: const Icon(Icons.close)),
              ]);
            }
            return Padding(
              padding: const EdgeInsets.only(bottom: 14),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.center,
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          item.comboTitle ?? item.displayTitle,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 15,
                            fontWeight: FontWeight.w700,
                            height: 1.25,
                          ),
                        ),
                        if (item.comboGroup != null)
                          Text(group
                              .map((line) => line.displayTitle)
                              .join(' · ')),
                        if (item.comboGroup == null &&
                            item.displayWeight.isNotEmpty) ...[
                          const SizedBox(height: 3),
                          Text(
                            item.displayWeight,
                            style: TextStyle(
                              fontSize: 13,
                              color: Colors.black.withValues(alpha: 0.55),
                            ),
                          ),
                        ],
                        const SizedBox(height: 4),
                        Text(
                          item.comboGroup == null
                              ? '$unit ₽ за шт.'
                              : '$unit ₽ за набор',
                          style: TextStyle(
                            fontSize: 13,
                            color: Colors.black.withValues(alpha: 0.55),
                          ),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(width: 10),
                  GestureDetector(
                    onTap: () {
                      context.read<CartService>().decreaseCartItem(item);
                    },
                    child: Container(
                      padding: const EdgeInsets.all(6),
                      decoration: BoxDecoration(
                        color: Colors.grey.shade300,
                        borderRadius: BorderRadius.circular(8),
                      ),
                      child: const Icon(
                        Icons.remove,
                        size: 20,
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Text(
                    '${item.quantity}',
                    style: const TextStyle(
                      fontSize: 16,
                      fontWeight: FontWeight.bold,
                    ),
                  ),
                  const SizedBox(width: 8),
                  GestureDetector(
                    onTap: () {
                      context.read<CartService>().increaseCartItem(item);
                    },
                    child: Container(
                      padding: const EdgeInsets.all(6),
                      decoration: BoxDecoration(
                        color: AppColors.header,
                        borderRadius: BorderRadius.circular(8),
                      ),
                      child: const Icon(
                        Icons.add,
                        size: 20,
                        color: Colors.white,
                      ),
                    ),
                  ),
                  const SizedBox(width: 12),
                  SizedBox(
                    width: 70,
                    child: Text(
                      '${unit * item.quantity} ₽',
                      textAlign: TextAlign.right,
                      style: const TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.w800,
                        color: AppColors.header,
                      ),
                    ),
                  ),
                ],
              ),
            );
          }),
          const Divider(height: 22),
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              const Text(
                'Товары',
                style: TextStyle(
                  fontSize: 16,
                  fontWeight: FontWeight.w700,
                ),
              ),
              Text(
                '${cart.totalPrice} ₽',
                style: const TextStyle(
                  fontSize: 18,
                  fontWeight: FontWeight.w800,
                  color: AppColors.header,
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

import 'dart:convert';

import 'package:delycafe/exceptions/ordering_closed.dart';
import 'package:delycafe/services/cart_service.dart';
import 'package:delycafe/services/legal_consent_service.dart';
import 'package:delycafe/ui/components/glass/shader_glass_container.dart';
import 'package:delycafe/widgets/checkout/guest_checkout_form.dart';
import 'package:delycafe/widgets/checkout/ordering_closed_banner.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

const _title = 'Приём заказов закрыт';
const _reopening = 'Ждём вас 4 января с 10:00!';
const _notice = 'Приём заказов приостановлен. $_reopening';

class _Consent extends LegalConsentService {
  @override
  bool get canPlaceOrder => true;
}

void main() {
  test('only actual closures stop checkout, not announcements or other errors',
      () {
    expect(OrderingClosed.fromNotice('31 декабря принимаем заказы до 16:30.'),
        isNull);
    expect(OrderingClosed.fromNotice('$_notice\n\nДоставка 250 ₽')?.reopening,
        _reopening);
    expect(OrderingClosed.fromApiError(_notice)?.reopening, _reopening);
    expect(
      OrderingClosed.fromNotice(
              '$_notice\r\nС праздником!\r\n\r\nДоставка 250 ₽')
          ?.reopening,
      '$_reopening\nС праздником!',
    );
    for (final body in [
      {'detail': _notice},
      {
        'detail': [_notice]
      },
      {
        'non_field_errors': ['Приём заказов сейчас закрыт. $_reopening']
      },
    ]) {
      expect(
          OrderingClosed.fromApiError(jsonEncode(body))?.reopening, _reopening);
    }
    expect(OrderingClosed.fromApiError('{"detail":"Неверный адрес"}'), isNull);
    expect(OrderingClosed.fromApiError('<html>'), isNull);
  });

  testWidgets(
      'slides from the top, respects insets, repeats without stacking and expires',
      (tester) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(320, 660);
    tester.view.viewPadding = const FakeViewPadding(top: 42);
    addTearDown(tester.view.reset);
    final key = GlobalKey<OrderingClosedBannerState>();
    await tester.pumpWidget(MaterialApp(
        home: Scaffold(
      appBar: AppBar(),
      body: OrderingClosedBanner(key: key),
    )));
    key.currentState!.show(reopening: _reopening);
    await tester.pump();
    expect(tester.getTopLeft(find.text(_title)).dy, lessThan(0));
    await tester.pumpAndSettle();
    expect(tester.getTopLeft(find.text(_title)).dy, greaterThan(42));
    expect(find.text(_reopening), findsOneWidget);
    await tester.pump(const Duration(seconds: 4));
    key.currentState!.show(reopening: 'Новое время');
    await tester.pumpAndSettle();
    expect(find.text(_title), findsOneWidget);
    expect(find.text(_reopening), findsNothing);
    await tester.pump(const Duration(seconds: 3));
    expect(find.text('Новое время'), findsOneWidget);
    await tester.pump(const Duration(seconds: 4));
    await tester.pumpAndSettle();
    expect(find.text(_title), findsNothing);
    key.currentState!.show();
    await tester.pumpAndSettle();
    await tester.fling(find.text(_title), const Offset(0, -120), 750);
    await tester.pumpAndSettle();
    expect(find.text(_title), findsNothing);
  });

  testWidgets('grows downwards for longer text and shrinks for short text',
      (tester) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(320, 640);
    addTearDown(tester.view.reset);
    final key = GlobalKey<OrderingClosedBannerState>();
    await tester.pumpWidget(MaterialApp(home: OrderingClosedBanner(key: key)));
    final glass = find.byType(ShaderGlassContainer);
    key.currentState!.show(reopening: _reopening);
    await tester.pumpAndSettle();
    final short = tester.getRect(glass);
    const long =
        '$_reopening\nКорзина сохранена. Вы сможете оформить заказ, когда мы откроемся.';
    key.currentState!.show(reopening: long);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    final transition = tester.getRect(glass);
    await tester.pumpAndSettle();
    final expanded = tester.getRect(glass);
    expect(transition.height, greaterThan(short.height));
    expect(expanded.height, greaterThan(transition.height));
    expect(expanded.top, short.top);
    expect(expanded.width, short.width);
    expect(tester.getRect(find.text(long)).bottom, lessThan(expanded.bottom));
    key.currentState!.show(reopening: _reopening);
    await tester.pumpAndSettle();
    expect(tester.getRect(glass), short);

    key.currentState!.show(reopening: List.filled(30, long).join('\n'));
    await tester.pumpAndSettle();
    expect(tester.getRect(glass).bottom, lessThanOrEqualTo(640));
    expect(
        tester
            .state<ScrollableState>(find.byType(Scrollable))
            .position
            .maxScrollExtent,
        greaterThan(0));
    await tester.tap(find.byIcon(Icons.close_rounded));
    await tester.pumpAndSettle();
    expect(glass, findsNothing);
  });

  testWidgets('reduce motion, tap to dismiss and clean up on leaving',
      (tester) async {
    final key = GlobalKey<OrderingClosedBannerState>();
    await tester.pumpWidget(MaterialApp(
        home: MediaQuery(
      data: const MediaQueryData(disableAnimations: true),
      child: OrderingClosedBanner(key: key),
    )));
    key.currentState!.show(reopening: _reopening);
    await tester.pump();
    expect(tester.getTopLeft(find.text(_title)).dy, greaterThan(0));
    await tester.tap(find.byIcon(Icons.close_rounded));
    await tester.pump();
    expect(find.text(_title), findsNothing);
    key.currentState!.show();
    await tester.pump();
    await tester.pumpWidget(const SizedBox.shrink());
    expect(find.text(_title), findsNothing);
  });

  testWidgets(
      'checkout shows administrator reopening time without creating an order',
      (tester) async {
    SharedPreferences.setMockInitialValues({});
    var submissions = 0;
    var notice = _notice;
    final client = MockClient((request) async {
      expect(request.method, 'GET');
      return http.Response.bytes(
          utf8.encode(jsonEncode({
            'zones': [
              {
                'code': 'pickup',
                'title': 'Самовывоз',
                'checkout_description': '$notice\n\nСамовывоз'
              },
            ],
          })),
          200);
    });
    await http.runWithClient(() async {
      await tester.pumpWidget(MultiProvider(
        providers: [
          ChangeNotifierProvider(create: (_) => CartService()),
          ChangeNotifierProvider<LegalConsentService>(
              create: (_) => _Consent()),
        ],
        child: MaterialApp(
            home: Scaffold(
          appBar: AppBar(title: const Text('Оформление заказа')),
          body: ListView(children: [
            GuestCheckoutForm(
                cartTotal: 1200,
                onSubmit: (_) {
                  submissions++;
                }),
          ]),
        )),
      ));
      await tester.pumpAndSettle();
      final button = find.text('Когда откроемся?');
      expect(find.text('Когда доставить'), findsNothing);
      await tester.ensureVisible(button);
      await tester.pumpAndSettle();
      await tester.tap(button);
      await tester.pumpAndSettle();
      expect(find.text(_reopening), findsOneWidget);
      expect(find.byType(SnackBar), findsNothing);
      notice = 'Приём заказов приостановлен. Ждём вас 6 января с 12:00!';
      await tester.tap(button);
      await tester.pumpAndSettle();
      expect(find.text('Ждём вас 6 января с 12:00!'), findsOneWidget);
      expect(find.text(_reopening), findsNothing);
      expect(submissions, 0);
      await tester.pumpWidget(const SizedBox.shrink());
    }, () => client);
  });
}

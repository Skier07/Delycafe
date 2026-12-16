import 'package:delycafe/models/gift_rule.dart';
import 'package:delycafe/services/cart_service.dart';
import 'package:delycafe/services/legal_consent_service.dart';
import 'package:delycafe/widgets/checkout/guest_checkout_form.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _Consent extends LegalConsentService {
  @override
  bool get canPlaceOrder => true;
}

void main() {
  testWidgets('Adding a gift clears spending until the customer opts in again',
      (tester) async {
    SharedPreferences.setMockInitialValues({});
    final selected = ValueNotifier(false);
    addTearDown(selected.dispose);
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider(create: (_) => CartService()),
        ChangeNotifierProvider<LegalConsentService>(create: (_) => _Consent()),
      ],
      child: MaterialApp(
        home: Scaffold(
          body: SingleChildScrollView(
            child: ValueListenableBuilder<bool>(
              valueListenable: selected,
              builder: (_, gift, child) => GuestCheckoutForm(
                cartTotal: 1600,
                availableBonuses: 100,
                selectedGifts: gift ? [GiftRule.pizza([])] : [],
                onSubmit: (_) {},
              ),
            ),
          ),
        ),
      ),
    ));
    await tester.pumpAndSettle();
    final toggle = find.byType(Switch);
    await tester.ensureVisible(toggle);
    await tester.tap(toggle);
    await tester.pumpAndSettle();
    expect(find.text('Списано бонусов'), findsOneWidget);

    selected.value = true;
    await tester.pumpAndSettle();
    expect(toggle, findsNothing);
    expect(find.text('Списано бонусов'), findsNothing);
    expect(
        find.textContaining('не списываются и не начисляются'), findsOneWidget);

    selected.value = false;
    await tester.pumpAndSettle();
    expect(tester.widget<Switch>(toggle).value, isFalse);
    expect(tester.widget<Switch>(toggle).onChanged, isNotNull);
    await tester.pumpWidget(const SizedBox.shrink());
  });
}

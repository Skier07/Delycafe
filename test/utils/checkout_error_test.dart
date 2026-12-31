import 'dart:async';
import 'dart:convert';

import 'package:delycafe/utils/checkout_error.dart';
import 'package:delycafe/utils/user_facing_error.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('extracts just the validation text from DRF responses', () {
    const text = 'Приём заказов приостановлен. Ждём вас 4 января с 10:00!';
    for (final body in [
      {'detail': text},
      {
        'detail': [text]
      },
      {
        'non_field_errors': [text]
      },
      {
        'items': [
          {},
          {
            'product_title': [text]
          }
        ]
      },
    ]) {
      final message =
          checkoutResponseMessage(jsonEncode(body), fallback: 'Ошибка');
      expect(checkoutErrorMessage(Exception(message)), text);
    }
    expect(
      checkoutResponseMessage('{"bonus_spent":["Отключите списание бонусов."]}',
          fallback: 'Ошибка'),
      'Отключите списание бонусов.',
    );
  });

  test('never displays raw HTTP, JSON, HTML or exception details', () {
    for (final body in [
      '<html>Bad Gateway</html>',
      '{"detail":"Не передан order_id."}',
      '{"detail":"Ошибка: 500"}',
      '{"detail":"Traceback ..."}',
      '{"detail":"Неверный ответ <html>"}',
      '{"detail":[]}',
    ]) {
      expect(checkoutResponseMessage(body, fallback: paymentErrorFallback),
          paymentErrorFallback);
    }
    expect(
        checkoutErrorMessage(
            Exception('Ошибка оформления заказа: 400\n{"detail":["Ошибка"]}')),
        checkoutErrorFallback);
    expect(checkoutErrorMessage(TimeoutException('timeout')),
        serverUnavailableMessage);
    expect(checkoutErrorMessage(Exception('Минимальная сумма заказа — 500 ₽.')),
        'Минимальная сумма заказа — 500 ₽.');
  });
}

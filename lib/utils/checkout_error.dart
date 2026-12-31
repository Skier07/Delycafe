import 'dart:convert';

import 'package:delycafe/utils/user_facing_error.dart';

const checkoutErrorFallback =
    'Не удалось оформить заказ. Проверьте историю заказов перед повторной попыткой.';
const paymentErrorFallback =
    'Не удалось подтвердить оплату. Проверьте статус заказа в истории.';

// DRF may wrap a single validation message in field names and lists.
String? _firstMessage(Object? value) {
  if (value is String) return value;
  if (value is Map) {
    return _firstMessage(value['detail'] ??
        value['non_field_errors'] ??
        value['message'] ??
        value.values);
  }
  if (value is Iterable) {
    for (final item in value) {
      final message = _firstMessage(item);
      if (message != null && message.trim().isNotEmpty) return message;
    }
  }
  return null;
}

String checkoutResponseMessage(String body, {required String fallback}) {
  try {
    final message = _firstMessage(jsonDecode(body));
    if (message == null) return fallback;
    return checkoutErrorMessage(message, fallback: fallback);
  } on FormatException {
    return fallback;
  }
}

String checkoutErrorMessage(Object error,
    {String fallback = checkoutErrorFallback}) {
  final message = userFacingError(error);
  if (message == serverUnavailableMessage) return message;
  // Never show raw transport errors, HTML or serialized objects in checkout.
  if (!RegExp(r'^[А-Яа-яЁё]').hasMatch(message) ||
      message.contains(RegExp(
          r'[{}\[\]<>_\r\n]|https?://|:\s*\d{3}\b|Exception|Traceback|HTTP\b'))) {
    return fallback;
  }
  return message;
}

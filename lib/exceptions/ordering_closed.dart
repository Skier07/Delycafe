import 'dart:convert';

/// Both checkout_description and the order endpoint carry this notice on
/// servers with the configurable pause schedule. A blank line separates
/// the notice from delivery prices and conditions.
class OrderingClosed implements Exception {
  const OrderingClosed(this.reopening);

  final String reopening;

  static OrderingClosed? fromNotice(String text) {
    final notice = text.replaceAll('\r\n', '\n').split('\n\n').first.trim();
    for (final prefix in const [
      'Приём заказов приостановлен. ',
      'Приём заказов сейчас закрыт. ',
      'Приём заказов закрыт. ',
    ]) {
      if (notice.startsWith(prefix)) {
        final message = notice.substring(prefix.length).trim();
        if (message.isNotEmpty) return OrderingClosed(message);
      }
    }
    return null;
  }

  static OrderingClosed? fromApiError(String body) {
    final plain = fromNotice(body);
    if (plain != null) return plain;
    try {
      final data = jsonDecode(body);
      if (data is! Map) return null;
      // DRF wraps validation errors in lists during serializer validation.
      final value = data['detail'] ?? data['non_field_errors'];
      final message = value is List && value.isNotEmpty ? value.first : value;
      return message is String ? fromNotice(message) : null;
    } on FormatException {
      return null;
    }
  }
}

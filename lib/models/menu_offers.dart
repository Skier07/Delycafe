import 'dart:convert';
import 'package:delycafe/models/content_post.dart';
import 'package:delycafe/models/gift_rule.dart';
import 'package:delycafe/services/api_auth_storage.dart';
import 'package:delycafe/config/api_config.dart';
import 'package:delycafe/models/cart_item.dart';
import 'package:delycafe/models/catalog_item.dart';
import 'package:http/http.dart' as http;

class MenuOffers {
  final int? id;
  final List<String> labels;
  final List<int> slots;
  final List<MenuOffers> custom;
  final String title;
  final int percent;
  final List<List<CatalogItem>> groups;
  final List<CatalogItem> gifts;
  final List<GiftRule> rules;
  final PromotionPercents? promotions;
  List<GiftRule> get giftRules =>
      [if (gifts.isNotEmpty) GiftRule.pizza(gifts), ...rules];
  const MenuOffers(
      {this.id,
      this.labels = const ['Суп', 'Салат', 'Напиток'],
      this.slots = const [],
      this.custom = const [],
      this.title = '',
      this.percent = 0,
      this.groups = const [],
      this.rules = const [],
      this.promotions,
      this.gifts = const []});

  bool get valid =>
      groups.length >= 2 &&
      groups.length == labels.length &&
      (id == null ? groups.length == 3 : groups.length == slots.length) &&
      groups.every((g) => g.isNotEmpty) &&
      percent > 0;
  List<MenuOffers> get options =>
      [if (valid) this, ...custom.where((o) => o.valid)];
  bool get hasCombo => valid || custom.any((o) => o.valid);

  static Future<MenuOffers> load() async {
    try {
      final auth = ApiAuthStorage.instance;
      final headers =
          auth.hasCustomerSession ? await auth.authorizedHeaders() : null;
      final response = await http
          .get(ApiConfig.uri('/api/orders/offers/'), headers: headers)
          .timeout(const Duration(seconds: 8));
      if (response.statusCode != 200) return const MenuOffers();
      final data =
          jsonDecode(utf8.decode(response.bodyBytes)) as Map<String, dynamic>;
      List<CatalogItem> parse(dynamic rows) => (rows as List)
          .map((r) => CatalogItem.fromJson(r as Map<String, dynamic>))
          .toList();
      return MenuOffers(
          promotions: PromotionPercents.fromJson(data['promotions']),
          rules: [
            for (final row in data['gift_rules'] as List? ?? [])
              GiftRule.fromJson(row)
          ],
          custom: [
            for (final row in data['combos'] as List? ?? [])
              MenuOffers(
                  id: row['id'],
                  title: row['title'],
                  percent: row['percent'],
                  slots: List<int>.from(row['slots']),
                  labels: List<String>.from(row['labels']),
                  groups: (row['groups'] as List)
                      .map(parse)
                      .toList()
                      .cast<List<CatalogItem>>())
          ],
          title: data['title'] ?? '',
          percent: data['percent'] ?? 0,
          groups: (data['groups'] as List? ?? []).map(parse).toList(),
          gifts: parse(data['gifts'] ?? []));
    } catch (_) {
      return const MenuOffers();
    }
  }

  CartItem choice(CatalogItem product, [ProductVariant? variant]) => CartItem(
      product: product,
      variant: variant ?? product.variants.firstOrNull,
      comboPercent: percent);
}

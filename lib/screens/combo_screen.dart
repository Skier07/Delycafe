import 'package:delycafe/models/cart_item.dart';
import 'package:delycafe/models/catalog_item.dart';
import 'package:delycafe/models/menu_offers.dart';
import 'package:delycafe/services/cart_service.dart';
import 'package:delycafe/ui/tokens/app_colors.dart';
import 'package:delycafe/widgets/catalog/product_image.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:provider/provider.dart';

const _ink = AppColors.header;
const _ice = Color(0xffedf5ff);
const _mint = Color(0xffbdf4de);
const _hero = BoxDecoration(
    gradient: LinearGradient(
        colors: [_ink, Color(0xff164ba3)],
        begin: Alignment.topLeft,
        end: Alignment.bottomRight),
    borderRadius: BorderRadius.all(Radius.circular(24)));

Widget _photo(CatalogItem p, double size) => ProductImage(
    image: p.image,
    variants: p.imageVariants[p.image] ?? const [],
    width: size,
    height: size,
    fit: BoxFit.contain);

Future<void> openComboMenu(BuildContext context, MenuOffers offers) async {
  final options = offers.options;
  if (options.isEmpty) return;
  final chosen = options.length == 1
      ? options.first
      : await showModalBottomSheet<MenuOffers>(
          context: context,
          showDragHandle: true,
          useSafeArea: true,
          builder: (sheet) => SafeArea(
                  child: ListView(
                      shrinkWrap: true,
                      padding: const EdgeInsets.fromLTRB(16, 0, 16, 24),
                      children: [
                    const Text('Выберите комбо',
                        style: TextStyle(
                            fontSize: 24,
                            color: _ink,
                            fontWeight: FontWeight.w800)),
                    for (final option in options)
                      Padding(
                          padding: const EdgeInsets.only(top: 12),
                          child: Material(
                              color: _ice,
                              borderRadius: BorderRadius.circular(20),
                              child: ListTile(
                                contentPadding: const EdgeInsets.symmetric(
                                    horizontal: 14, vertical: 10),
                                leading: _photo(option.groups.first.first, 54),
                                title: Text(option.title,
                                    style: const TextStyle(
                                        color: _ink,
                                        fontWeight: FontWeight.w800)),
                                subtitle: Text(option.labels.join(' + ')),
                                trailing: Text('−${option.percent}%',
                                    style: const TextStyle(
                                        color: _ink,
                                        fontWeight: FontWeight.bold)),
                                onTap: () => Navigator.pop(sheet, option),
                              )))
                  ])));
  if (context.mounted && chosen != null) {
    await Navigator.push(
        context, MaterialPageRoute(builder: (_) => ComboScreen(chosen)));
  }
}

class ComboScreen extends StatefulWidget {
  final MenuOffers offers;
  const ComboScreen(this.offers, {super.key});
  @override
  State<ComboScreen> createState() => _ComboScreenState();
}

class _ComboScreenState extends State<ComboScreen> {
  late final selected = [
    for (final group in widget.offers.groups) widget.offers.choice(group.first)
  ];
  Future<void> change(int index, {bool details = false}) async {
    final old = selected[index];
    final item = await _choose(context, widget.offers.groups[index],
        current: old,
        percent: widget.offers.percent,
        title: widget.offers.labels[index],
        details: details);
    if (!mounted || item == null) return;
    HapticFeedback.selectionClick();
    setState(() => selected[index] = item);
  }

  @override
  Widget build(BuildContext context) {
    final sum = selected.fold<int>(0, (n, i) => n + i.unitPrice);
    final regular = selected.fold<int>(0, (n, i) => n + i.regularPrice);
    return Scaffold(
      backgroundColor: const Color(0xfff4f6fb),
      appBar: AppBar(
          title: const Text('Комбо'),
          centerTitle: true,
          backgroundColor: Colors.transparent,
          leading: CloseButton(onPressed: () => Navigator.pop(context))),
      body: ListView(
          padding: const EdgeInsets.fromLTRB(16, 6, 16, 24),
          children: [
            Container(
                decoration: _hero,
                padding: const EdgeInsets.all(21),
                child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text('СОБЕРИТЕ КОМБО   /   −${widget.offers.percent}%',
                          style: const TextStyle(
                              color: _mint,
                              fontWeight: FontWeight.w800,
                              fontSize: 12,
                              letterSpacing: 1)),
                      const SizedBox(height: 8),
                      Text(widget.offers.title,
                          style: const TextStyle(
                              color: Colors.white,
                              fontSize: 27,
                              fontWeight: FontWeight.w800)),
                      const SizedBox(height: 6),
                      const Text(
                          'Выберите по одному товару из каждой группы. Нажмите на блюдо, чтобы узнать состав.',
                          style: TextStyle(color: Colors.white, height: 1.35)),
                    ])),
            for (var i = 0; i < selected.length; i++) ...[
              const SizedBox(height: 12),
              Material(
                  color: Colors.white,
                  borderRadius: BorderRadius.circular(22),
                  clipBehavior: Clip.antiAlias,
                  child: InkWell(
                    onTap: () => change(i, details: true),
                    child: Padding(
                        padding: const EdgeInsets.all(14),
                        child: Row(children: [
                          AnimatedSwitcher(
                              duration: const Duration(milliseconds: 260),
                              child: KeyedSubtree(
                                  key: ValueKey(selected[i].product.id),
                                  child: _photo(
                                      selected[i].product,
                                      MediaQuery.sizeOf(context)
                                              .width
                                              .clamp(250, 460) *
                                          .25))),
                          const SizedBox(width: 12),
                          Expanded(
                              child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                Text(
                                    '${(i + 1).toString().padLeft(2, "0")}   /   ${widget.offers.labels[i]}',
                                    style: const TextStyle(
                                        color: Color(0xff4569a2),
                                        fontWeight: FontWeight.w600,
                                        fontSize: 13)),
                                const SizedBox(height: 4),
                                Text(selected[i].displayTitle,
                                    style: const TextStyle(
                                        color: _ink,
                                        fontWeight: FontWeight.w800,
                                        fontSize: 17)),
                                if (selected[i].displayWeight.isNotEmpty)
                                  Text(selected[i].displayWeight),
                                const SizedBox(height: 6),
                                FilledButton.tonalIcon(
                                    style: FilledButton.styleFrom(
                                        backgroundColor: _ice,
                                        foregroundColor: _ink,
                                        padding: const EdgeInsets.symmetric(
                                            horizontal: 12)),
                                    onPressed: () => change(i),
                                    icon: const Icon(Icons.swap_horiz_rounded,
                                        size: 18),
                                    label: const Text('Заменить')),
                              ])),
                        ])),
                  )),
            ],
          ]),
      bottomNavigationBar: SafeArea(
          child: Padding(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 12),
              child: Column(mainAxisSize: MainAxisSize.min, children: [
                Wrap(spacing: 12, alignment: WrapAlignment.center, children: [
                  Text('Отдельно $regular ₽',
                      style: const TextStyle(
                          decoration: TextDecoration.lineThrough,
                          color: Colors.black54)),
                  Text('Экономия ${regular - sum} ₽',
                      style: const TextStyle(
                          fontWeight: FontWeight.w700,
                          color: Color(0xff087552))),
                ]),
                const SizedBox(height: 8),
                SizedBox(
                    width: double.infinity,
                    child: FilledButton(
                        style: FilledButton.styleFrom(
                            backgroundColor: _ink,
                            minimumSize: const Size(0, 56)),
                        onPressed: () {
                          context.read<CartService>().addCombo(
                              widget.offers.title,
                              widget.offers.percent,
                              selected,
                              id: widget.offers.id,
                              slots: widget.offers.slots);
                          HapticFeedback.lightImpact();
                          Navigator.pop(context);
                          ScaffoldMessenger.of(context).showSnackBar(
                              const SnackBar(content: Text('Комбо в корзине')));
                        },
                        child: AnimatedSwitcher(
                            duration: const Duration(milliseconds: 180),
                            child: Text('Добавить комбо  ·  $sum ₽',
                                key: ValueKey(sum),
                                style: const TextStyle(
                                    fontSize: 17,
                                    fontWeight: FontWeight.w700))))),
              ]))),
    );
  }
}

Future<CartItem?> _choose(BuildContext context, List<CatalogItem> products,
    {required String title,
    CartItem? current,
    int percent = 0,
    bool details = false,
    bool gift = false}) {
  CatalogItem? focus = details ? current?.product : null;
  ProductVariant? variant = current?.variant;
  return showModalBottomSheet<CartItem>(
      context: context,
      useSafeArea: true,
      isScrollControlled: true,
      showDragHandle: true,
      backgroundColor: Colors.white,
      builder: (sheet) => StatefulBuilder(builder: (context, update) {
            final p = focus;
            CartItem entry(CatalogItem product, ProductVariant? v) => CartItem(
                product: product,
                variant: v,
                comboPercent: percent,
                gift: gift);
            String delta(CartItem item) {
              if (gift) return 'В подарок';
              final d = item.unitPrice - (current?.unitPrice ?? 0);
              return d == 0
                  ? 'Без доплаты'
                  : '${d > 0 ? "+" : "−"}${d.abs()} ₽';
            }

            return SafeArea(
                child: SingleChildScrollView(
                    padding: const EdgeInsets.fromLTRB(18, 0, 18, 22),
                    child: Column(
                        mainAxisSize: MainAxisSize.min,
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          Row(children: [
                            if (p != null)
                              BackButton(
                                  onPressed: () => update(() => focus = null)),
                            Expanded(
                                child: Text(title,
                                    style: const TextStyle(
                                        fontWeight: FontWeight.w800,
                                        fontSize: 22,
                                        color: _ink))),
                            const CloseButton(),
                          ]),
                          if (p == null)
                            for (final product in products)
                              Builder(builder: (_) {
                                final chosen =
                                    current?.product.id == product.id;
                                final item = entry(
                                    product,
                                    chosen
                                        ? current?.variant
                                        : product.variants.firstOrNull);
                                return Padding(
                                    padding: const EdgeInsets.only(top: 10),
                                    child: Material(
                                        color: chosen
                                            ? _ice
                                            : const Color(0xfff6f7fa),
                                        borderRadius: BorderRadius.circular(18),
                                        child: InkWell(
                                          borderRadius:
                                              BorderRadius.circular(18),
                                          onTap: () => update(() {
                                            focus = product;
                                            variant = item.variant;
                                          }),
                                          child: Padding(
                                              padding: const EdgeInsets.all(12),
                                              child: Row(children: [
                                                _photo(product, 78),
                                                const SizedBox(width: 12),
                                                Expanded(
                                                    child: Column(
                                                        crossAxisAlignment:
                                                            CrossAxisAlignment
                                                                .start,
                                                        children: [
                                                      Text(product.title,
                                                          style:
                                                              const TextStyle(
                                                                  fontWeight:
                                                                      FontWeight
                                                                          .w700,
                                                                  color: _ink,
                                                                  fontSize:
                                                                      16)),
                                                      const SizedBox(height: 5),
                                                      Text(
                                                          chosen
                                                              ? 'Выбрано'
                                                              : delta(item),
                                                          style: const TextStyle(
                                                              color: Color(
                                                                  0xff28589a))),
                                                    ])),
                                                Icon(
                                                    chosen
                                                        ? Icons.check_circle
                                                        : Icons.chevron_right,
                                                    color: _ink),
                                              ])),
                                        )));
                              })
                          else ...[
                            Center(
                                child: _photo(
                                    p,
                                    MediaQuery.sizeOf(context)
                                            .shortestSide
                                            .clamp(200, 460) *
                                        .58)),
                            Text(p.title,
                                textAlign: TextAlign.center,
                                style: const TextStyle(
                                    fontSize: 23,
                                    fontWeight: FontWeight.w800,
                                    color: _ink)),
                            if (entry(p, variant).displayWeight.isNotEmpty)
                              Text(entry(p, variant).displayWeight,
                                  textAlign: TextAlign.center),
                            Padding(
                                padding:
                                    const EdgeInsets.symmetric(vertical: 14),
                                child: Text(
                                    [p.description, p.composition ?? '']
                                        .where((s) => s.trim().isNotEmpty)
                                        .toSet()
                                        .join('\n'),
                                    style: const TextStyle(height: 1.4),
                                    textAlign: TextAlign.center)),
                            if (p.variants.isNotEmpty)
                              Wrap(
                                  alignment: WrapAlignment.center,
                                  spacing: 6,
                                  children: [
                                    for (final v in p.variants)
                                      ChoiceChip(
                                          label: Text(v.title),
                                          selected: variant == v,
                                          onSelected: (_) =>
                                              update(() => variant = v))
                                  ]),
                            const SizedBox(height: 14),
                            FilledButton(
                                style: FilledButton.styleFrom(
                                    backgroundColor: _ink,
                                    minimumSize: const Size(0, 52)),
                                onPressed: () =>
                                    Navigator.pop(sheet, entry(p, variant)),
                                child: Text(gift
                                    ? 'Выбрать в подарок · 0 ₽'
                                    : 'В комбо · ${delta(entry(p, variant))}')),
                          ],
                        ])));
          }));
}

class PizzaGiftCard extends StatelessWidget {
  final List<CatalogItem> gifts;
  const PizzaGiftCard(this.gifts, {super.key});
  @override
  Widget build(BuildContext context) {
    final cart = context.watch<CartService>();
    if (cart.largePizzas == 0 || gifts.isEmpty) return const SizedBox.shrink();
    final active = cart.largePizzas >= 2;
    final gift = cart.items.where((i) => i.gift).firstOrNull;
    return Container(
        margin: const EdgeInsets.only(top: 14),
        decoration: _hero,
        padding: const EdgeInsets.all(16),
        child:
            Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Row(children: [
            Expanded(
                child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                  const Text('ПИЦЦА В ПОДАРОК',
                      style: TextStyle(
                          color: _mint,
                          fontSize: 12,
                          fontWeight: FontWeight.w800,
                          letterSpacing: 1)),
                  const SizedBox(height: 6),
                  Text(
                      gift?.displayTitle ??
                          (active
                              ? 'Выберите маленькую пиццу'
                              : 'Ещё одна большая — и маленькая в подарок'),
                      style: const TextStyle(
                          color: Colors.white,
                          fontSize: 18,
                          fontWeight: FontWeight.w700)),
                  const SizedBox(height: 8),
                  Text(
                      gift != null
                          ? '0 ₽  ·  Экономия ${gift.regularPrice} ₽'
                          : active
                              ? 'Две большие уже в корзине'
                              : '1 из 2 больших пицц',
                      style: const TextStyle(color: _mint)),
                ])),
            _photo(gift?.product ?? gifts.first, 90),
          ]),
          const SizedBox(height: 12),
          if (active)
            FilledButton(
                style: FilledButton.styleFrom(
                    backgroundColor: _mint, foregroundColor: _ink),
                onPressed: () async {
                  final picked = await _choose(context, gifts,
                      current: gift, gift: true, title: 'Пицца в подарок');
                  if (context.mounted && picked != null)
                    cart.chooseGift(picked);
                },
                child:
                    Text(gift == null ? 'Выбрать подарок' : 'Заменить подарок'))
          else
            const LinearProgressIndicator(
                value: .5, color: _mint, backgroundColor: Colors.white24),
        ]));
  }
}

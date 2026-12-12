import 'dart:async';

import 'package:delycafe/models/catalog_item.dart';
import 'package:delycafe/models/menu_offers.dart';
import 'package:delycafe/screens/combo_screen.dart';
import 'package:delycafe/services/cart_service.dart';
import 'package:delycafe/services/catalog_repository.dart';
import 'package:delycafe/services/catalog_sync_service.dart';
import 'package:delycafe/ui/tokens/app_colors.dart';
import 'package:delycafe/utils/haptic_feedback.dart';
import 'package:delycafe/widgets/catalog/catalog_card.dart';
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

class CatalogSection extends StatefulWidget {
  final Widget? banner;
  final GlobalKey? cartIconKey;

  const CatalogSection({
    super.key,
    this.banner,
    this.cartIconKey,
  });

  @override
  State<CatalogSection> createState() => _CatalogSectionState();
}

class _CatalogSectionState extends State<CatalogSection> {
  final CatalogRepository _catalogRepository = CatalogRepository();
  final ScrollController _scrollController = ScrollController();
  final ScrollController _categoriesScrollController = ScrollController();
  final CategoryEncoderHaptics _categoryEncoderHaptics =
      CategoryEncoderHaptics();

  List<CatalogItem>? _catalog;
  List<String>? _categories;
  String? _loadError;
  bool _isLoading = true;

  String? _selectedCategory;
  MenuOffers _offers = const MenuOffers();

  Future<void> _refreshOffers() async {
    final result = await MenuOffers.load();
    if (mounted) setState(() => _offers = result);
  }

  @override
  void initState() {
    super.initState();
    _loadCatalog();
  }

  @override
  void dispose() {
    _scrollController.dispose();
    _categoriesScrollController.dispose();
    super.dispose();
  }

  Future<void> _loadCatalog() async {
    try {
      final cached = _catalogRepository.readCached();

      if (cached != null) {
        setState(() {
          _catalog = cached.products;
          _categories = cached.categoryTitles;
          _isLoading = false;
          _loadError = null;
        });
        unawaited(_silentRefreshFromServer());
        return;
      }
    } catch (error) {
      debugPrint('Ошибка чтения кэша каталога: $error');
    }

    setState(() {
      _isLoading = true;
      _loadError = null;
    });

    await _refreshFromServer();
  }

  Future<void> _silentRefreshFromServer() async {
    unawaited(_refreshOffers());
    try {
      await CatalogSyncService.instance.refresh();

      final snapshot = _catalogRepository.readCached();

      if (!mounted || snapshot == null) return;

      setState(() {
        _catalog = snapshot.products;
        _categories = snapshot.categoryTitles;
        _isLoading = false;
        _loadError = null;
      });
    } catch (_) {
      // Оставляем уже показанный кэш.
    }
  }

  Future<void> _refreshFromServer() async {
    unawaited(_refreshOffers());
    try {
      await CatalogSyncService.instance.refresh(force: true);

      final snapshot = _catalogRepository.readCached();

      if (!mounted) return;

      if (snapshot == null) {
        _setLoadFailureIfNeeded(
          'Не удалось загрузить каталог. Проверьте подключение и попробуйте снова.',
        );
        return;
      }

      setState(() {
        _catalog = snapshot.products;
        _categories = snapshot.categoryTitles;
        _isLoading = false;
        _loadError = null;
      });
    } catch (error) {
      if (!mounted) return;

      _setLoadFailureIfNeeded(error.toString());
    }
  }

  void _setLoadFailureIfNeeded(String message) {
    if (_catalog != null) {
      return;
    }

    setState(() {
      _loadError = message;
      _isLoading = false;
    });
  }

  String _getCurrentCategory(List<String> categories) {
    if (_selectedCategory != null && categories.contains(_selectedCategory)) {
      return _selectedCategory!;
    }

    if (categories.isEmpty) {
      return '';
    }

    return categories.first;
  }

  int _getProductPriority(CatalogItem item) {
    if (item.isNew && item.isHit) {
      return 0;
    }
    if (item.isNew) {
      return 1;
    }

    if (item.isHit) {
      return 2;
    }
    return 3;
  }

  int _compareCatalogItems(CatalogItem a, CatalogItem b) {
    final priorityCompare = _getProductPriority(a).compareTo(
      _getProductPriority(b),
    );
    if (priorityCompare != 0) {
      return priorityCompare;
    }
    final sortCompare = a.sortOrder.compareTo(b.sortOrder);
    if (sortCompare != 0) {
      return sortCompare;
    }
    return a.title.compareTo(b.title);
  }

  List<CatalogItem> _getFilteredItems(
    List<CatalogItem> catalog,
    String currentCategory,
  ) {
    final items =
        catalog.where((item) => item.category == currentCategory).toList();

    items.sort(_compareCatalogItems);

    return items;
  }

  void _selectCategory(String category) {
    if (category == 'Комбо' && _offers.hasCombo) {
      unawaited(openComboMenu(context, _offers));
      return;
    }
    if (_selectedCategory == category) return;

    setState(() {
      _selectedCategory = category;
    });
  }

  void _handleAddToCart(
    CatalogItem item, {
    ProductVariant? variant,
  }) {
    context.read<CartService>().addToCart(
          item,
          variant: variant,
        );
  }

  @override
  Widget build(BuildContext context) {
    if (_isLoading && _catalog == null) {
      return const _CatalogLoadingView();
    }

    if (_loadError != null && _catalog == null) {
      return _CatalogErrorView(
        error: _loadError!,
        onRetry: _loadCatalog,
      );
    }

    final catalog = _catalog ?? [];
    final categories = _categories ?? [];

    if (categories.isEmpty) {
      return const _EmptyCatalogView();
    }

    final currentCategory = _getCurrentCategory(categories);
    final items = _getFilteredItems(catalog, currentCategory);

    return RefreshIndicator(
      onRefresh: _refreshFromServer,
      child: CustomScrollView(
        controller: _scrollController,
        physics: const AlwaysScrollableScrollPhysics(
          parent: ClampingScrollPhysics(),
        ),
        slivers: [
          if (widget.banner != null)
            SliverToBoxAdapter(
              child: RepaintBoundary(
                child: SizedBox(
                  width: double.infinity,
                  child: widget.banner!,
                ),
              ),
            ),
          SliverPersistentHeader(
            pinned: true,
            delegate: _CatalogHeaderDelegate(
              categories: [
                if (_offers.hasCombo) 'Комбо',
                ...categories.where((c) => !_offers.hasCombo || c != 'Комбо'),
              ],
              selectedCategory: currentCategory,
              onCategorySelected: _selectCategory,
              scrollController: _categoriesScrollController,
              encoderHaptics: _categoryEncoderHaptics,
            ),
          ),
          if (items.isEmpty)
            const SliverFillRemaining(
              hasScrollBody: false,
              child: Center(
                child: Text(
                  'В этой категории пока нет товаров',
                  style: TextStyle(
                    fontSize: 16,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
            )
          else
            Builder(
              builder: (context) {
                final screenWidth = MediaQuery.sizeOf(context).width;
                final aspectRatio = screenWidth < 400 ? 0.56 : 0.63;
                final horizontalPad = screenWidth < 400 ? 12.0 : 16.0;
                final spacing = screenWidth < 400 ? 10.0 : 12.0;

                return SliverPadding(
                  padding: EdgeInsets.fromLTRB(
                    horizontalPad,
                    16,
                    horizontalPad,
                    120,
                  ),
                  sliver: SliverLayoutBuilder(builder: (context, constraints) {
                    final cardWidth =
                        (constraints.crossAxisExtent - spacing) / 2;
                    final requiredHeight = CatalogCard.gridHeight(
                      cardWidth,
                      MediaQuery.textScalerOf(context),
                    );
                    final originalHeight = cardWidth / aspectRatio;
                    return SliverGrid(
                      key: ValueKey(currentCategory),
                      delegate: SliverChildBuilderDelegate(
                        (context, index) {
                          final item = items[index];

                          return CatalogCard(
                            key: ValueKey(item.id),
                            item: item,
                            onAddToCart: ({variant}) {
                              _handleAddToCart(
                                item,
                                variant: variant,
                              );
                            },
                          );
                        },
                        childCount: items.length,
                      ),
                      gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
                        crossAxisCount: 2,
                        crossAxisSpacing: spacing,
                        mainAxisSpacing: spacing,
                        mainAxisExtent: requiredHeight > originalHeight
                            ? requiredHeight
                            : originalHeight,
                      ),
                    );
                  }),
                );
              },
            ),
        ],
      ),
    );
  }
}

class _CatalogHeaderDelegate extends SliverPersistentHeaderDelegate {
  final List<String> categories;
  final String selectedCategory;
  final ValueChanged<String> onCategorySelected;
  final ScrollController scrollController;
  final CategoryEncoderHaptics encoderHaptics;

  _CatalogHeaderDelegate({
    required this.categories,
    required this.selectedCategory,
    required this.onCategorySelected,
    required this.scrollController,
    required this.encoderHaptics,
  });

  @override
  double get minExtent => 116;

  @override
  double get maxExtent => 116;

  @override
  Widget build(
    BuildContext context,
    double shrinkOffset,
    bool overlapsContent,
  ) {
    return Container(
      color: const Color(0xFFFEF7FF),
      padding: const EdgeInsets.fromLTRB(16, 8, 16, 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text(
            'Меню',
            style: TextStyle(
              fontSize: 24,
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 12),
          NotificationListener<ScrollNotification>(
            onNotification: encoderHaptics.handle,
            child: SingleChildScrollView(
              controller: scrollController,
              scrollDirection: Axis.horizontal,
              child: Row(
                children: categories.map((category) {
                  final selected = category == selectedCategory;
                  final combo = category == 'Комбо';

                  return Padding(
                    padding: const EdgeInsets.only(right: 8),
                    child: GestureDetector(
                      onTap: () {
                        AppHaptics.selection();
                        onCategorySelected(category);
                      },
                      child: AnimatedContainer(
                        duration: const Duration(milliseconds: 180),
                        padding: const EdgeInsets.symmetric(
                          horizontal: 14,
                          vertical: 10,
                        ),
                        decoration: BoxDecoration(
                          color: combo
                              ? const Color(0xffbdf4de)
                              : selected
                                  ? AppColors.header
                                  : Colors.white.withValues(alpha: 0.9),
                          borderRadius: BorderRadius.circular(16),
                          border: Border.all(
                            color: selected
                                ? AppColors.header
                                : Colors.black.withValues(alpha: 0.08),
                          ),
                        ),
                        child: Row(mainAxisSize: MainAxisSize.min, children: [
                          if (combo) ...[
                            const Icon(Icons.restaurant_menu_rounded,
                                size: 18, color: AppColors.header),
                            const SizedBox(width: 5),
                          ],
                          Text(category,
                              style: TextStyle(
                                color: combo
                                    ? AppColors.header
                                    : selected
                                        ? Colors.white
                                        : Colors.black87,
                                fontWeight:
                                    combo ? FontWeight.w800 : FontWeight.w600,
                              )),
                        ]),
                      ),
                    ),
                  );
                }).toList(),
              ),
            ),
          ),
        ],
      ),
    );
  }

  @override
  bool shouldRebuild(covariant _CatalogHeaderDelegate oldDelegate) {
    return oldDelegate.categories != categories ||
        oldDelegate.selectedCategory != selectedCategory;
  }
}

class _CatalogLoadingView extends StatelessWidget {
  const _CatalogLoadingView();

  @override
  Widget build(BuildContext context) {
    return const Center(
      child: CircularProgressIndicator(
        color: AppColors.header,
      ),
    );
  }
}

class _CatalogErrorView extends StatelessWidget {
  final String error;
  final Future<void> Function() onRetry;

  const _CatalogErrorView({
    required this.error,
    required this.onRetry,
  });

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(
              Icons.wifi_off_rounded,
              size: 52,
              color: AppColors.header,
            ),
            const SizedBox(height: 14),
            const Text(
              'Не удалось загрузить каталог',
              textAlign: TextAlign.center,
              style: TextStyle(
                fontSize: 19,
                fontWeight: FontWeight.w800,
              ),
            ),
            const SizedBox(height: 8),
            Text(
              error,
              textAlign: TextAlign.center,
              style: TextStyle(
                fontSize: 13,
                height: 1.35,
                color: Colors.black.withValues(alpha: 0.55),
              ),
            ),
            const SizedBox(height: 18),
            SizedBox(
              height: 46,
              child: ElevatedButton(
                onPressed: onRetry,
                style: ElevatedButton.styleFrom(
                  backgroundColor: AppColors.header,
                  foregroundColor: Colors.white,
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(14),
                  ),
                ),
                child: const Text(
                  'Повторить',
                  style: TextStyle(
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _EmptyCatalogView extends StatelessWidget {
  const _EmptyCatalogView();

  @override
  Widget build(BuildContext context) {
    return const Center(
      child: Text(
        'Каталог пуст',
        style: TextStyle(
          fontSize: 16,
          fontWeight: FontWeight.w600,
        ),
      ),
    );
  }
}

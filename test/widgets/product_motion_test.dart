import 'dart:convert';

import 'package:delycafe/models/catalog_item.dart';
import 'package:delycafe/models/product_motion.dart';
import 'package:delycafe/widgets/catalog/product_motion_image.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

const config = {
  'base': '/media/base.png',
  'piece': 'https://example.org/piece.png',
  'size': 44,
  'x': 59,
  'y': 47,
  'dx': 7,
  'dy': 5,
  'haptic': false,
};

MemoryImage pixel() => MemoryImage(base64Decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='));

class _MissingLayer extends ImageProvider<Object> {
  @override
  Future<Object> obtainKey(ImageConfiguration configuration) =>
      Future.error(StateError('Missing layer'));
}

void main() {
  test('catalog cache preserves motion and ignores invalid or old data', () {
    final item = CatalogItem.fromJson({'motion': config});
    expect(CatalogItem.fromJson(item.toJson()).motion?.toJson(), config);
    expect(CatalogItem.fromJson({}).motion, isNull);
    for (final change in [
      {'size': 0},
      {'base': 'file:///local.png'},
      {'piece': ''},
      {'dx': 0, 'dy': 0},
      {'y': -4},
      {'dy': 31},
    ]) {
      expect(ProductMotion.parse({...config, ...change}), isNull);
    }
    expect(ProductMotion.parse({...config, 'dx': -10})?.dx, -10);
  });

  testWidgets('a failed layer leaves only the original cover', (tester) async {
    final base = pixel();
    await precacheTestImage(base);
    await tester.pumpWidget(Directionality(
      textDirection: TextDirection.ltr,
      child: ProductMotionLayers(
        motion: ProductMotion.parse(config)!,
        base: base,
        piece: _MissingLayer(),
        fallback: const Text('cover'),
      ),
    ));
    await tester.pumpAndSettle();
    expect(find.text('cover'), findsOneWidget);
    expect(find.byType(Image), findsNothing);
    expect(find.byType(GestureDetector), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets('reduced motion skips both downloads', (tester) async {
    await tester.pumpWidget(Directionality(
      textDirection: TextDirection.ltr,
      child: MediaQuery(
        data: const MediaQueryData(disableAnimations: true),
        child: ProductMotionImage(
          motion: ProductMotion.parse(config)!,
          fallback: const Text('cover'),
        ),
      ),
    ));
    expect(find.text('cover'), findsOneWidget);
    expect(find.byType(ProductMotionLayers), findsNothing);
  });

  testWidgets(
      'long press moves only the slice and returns on release or cancellation',
      (tester) async {
    final base = pixel(), piece = pixel();
    await precacheTestImage(base);
    await precacheTestImage(piece);
    await tester.pumpWidget(Directionality(
      textDirection: TextDirection.ltr,
      child: Center(
          child: SizedBox(
        width: 308,
        height: 340,
        child: ProductMotionLayers(
          motion: ProductMotion.parse(config)!,
          base: base,
          piece: piece,
          fallback: const Text('cover'),
        ),
      )),
    ));
    await tester.pumpAndSettle();
    final frame = tester.getRect(find.byType(ProductMotionLayers));
    final start = tester.getRect(find.image(piece));
    final origin = tester.getRect(find.image(base));
    for (final cancel in [false, true]) {
      final press = await tester.startGesture(frame.center);
      await tester.pump(const Duration(milliseconds: 300));
      expect(tester.getRect(find.image(piece)), start);
      await tester.pump(const Duration(milliseconds: 250));
      await tester.pumpAndSettle();
      final end = tester.getRect(find.image(piece).last);
      expect(end.left - start.left, closeTo(19.6, 0.01));
      expect(end.top - start.top, closeTo(14, 0.01));
      expect(end.right, lessThanOrEqualTo(frame.right + 0.01));
      expect(tester.getRect(find.image(base)), origin);
      if (cancel) {
        await press.cancel();
      } else {
        await press.up();
      }
      await tester.pumpAndSettle();
      expect(tester.getRect(find.image(piece)), start);
    }
  });

  testWidgets('normal swipes can still scroll and switch gallery photos',
      (tester) async {
    final image = pixel();
    await precacheTestImage(image);
    final scroll = ScrollController();
    addTearDown(scroll.dispose);
    await tester.pumpWidget(Directionality(
      textDirection: TextDirection.ltr,
      child: ListView(controller: scroll, children: [
        SizedBox(
            height: 340,
            child: PageView(children: [
              ProductMotionLayers(
                motion: ProductMotion.parse(config)!,
                base: image,
                piece: image,
                fallback: const Text('cover'),
              ),
              const Text('photo 2'),
            ])),
        const SizedBox(height: 900),
      ]),
    ));
    await tester.pumpAndSettle();
    final hero = find.byType(ProductMotionLayers);
    await tester.drag(hero, const Offset(0, -90));
    await tester.pumpAndSettle();
    expect(scroll.offset, greaterThan(0));
    await tester.drag(hero, const Offset(-550, 0));
    await tester.pumpAndSettle();
    expect(find.text('photo 2'), findsOneWidget);
    expect(hero, findsNothing);
  });
}

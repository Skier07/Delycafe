import 'package:delycafe/widgets/birthday_picker.dart';
import 'package:flutter/cupertino.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  testWidgets('Narrow screen, large font and leap day after month change',
      (tester) async {
    tester.view.physicalSize = const Size(320, 620);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    String? saved;
    await tester.pumpWidget(MaterialApp(
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(context)
            .copyWith(textScaler: const TextScaler.linear(1.6)),
        child: child!,
      ),
      home: Scaffold(
          body: Builder(
              builder: (context) => TextButton(
                    onPressed: () async {
                      saved = await showModalBottomSheet<String>(
                        context: context,
                        isScrollControlled: true,
                        builder: (_) => const BirthdayPicker(initial: '01-31'),
                      );
                    },
                    child: const Text('Выбрать'),
                  ))),
    ));
    await tester.tap(find.text('Выбрать'));
    await tester.pumpAndSettle();
    expect(find.byType(CupertinoPicker), findsNWidgets(2));
    tester
        .widget<CupertinoPicker>(find.byType(CupertinoPicker).last)
        .scrollController!
        .jumpToItem(1);
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.text('Сохранить'));
    await tester.tap(find.text('Сохранить'));
    await tester.pumpAndSettle();
    expect(saved, '02-29');
    expect(birthdayLabel(saved!), '29 февраля');
    expect(tester.takeException(), isNull);
  });
}

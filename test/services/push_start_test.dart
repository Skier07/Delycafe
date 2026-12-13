import 'dart:async';

import 'package:delycafe/services/push_service.dart';
import 'package:firebase_core_platform_interface/test.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  testWidgets('iOS permission works while the launch message is pending',
      (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    setupFirebaseCoreMocks();
    SharedPreferences.setMockInitialValues({});
    const channel = MethodChannel('plugins.flutter.io/firebase_messaging');
    final launch = Completer<Object?>();
    final permission = Completer<Object?>();
    final calls = <String>[];
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel,
        (call) async {
      calls.add(call.method);
      if (call.method == 'Messaging#getInitialMessage') return launch.future;
      if (call.method == 'Messaging#requestPermission') {
        return permission.future;
      }
      return null;
    });
    final service = PushService.instance;
    String? opened;
    service.onOpen = (id) => opened = id;
    addTearDown(() => service.onOpen = null);
    final attempt =
        expectLater(service.setEnabled(true), throwsA(isA<TimeoutException>()));
    await tester.pump();
    expect(
        calls,
        containsAllInOrder([
          'Messaging#getInitialMessage',
          'Messaging#requestPermission',
        ]));
    await tester.pump(const Duration(minutes: 1));
    await attempt;
    expect(calls, isNot(contains('Messaging#setAutoInitEnabled')));
    permission.complete(null);
    launch.complete({
      'data': {'delivery_id': 'late'}
    });
    await tester.pump();
    expect(opened, 'late');
  });
}

import 'dart:async';
import 'package:delycafe/models/content_post.dart';
import 'dart:convert';

import 'package:delycafe/config/api_config.dart';
import 'package:delycafe/services/api_auth_storage.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:uuid/uuid.dart';

class PushPreferences {
  final PromotionPercents promotions;
  final String? birthday;
  final bool enabled;
  final bool consent;

  PushPreferences(Map<String, dynamic> data)
      : promotions = PromotionPercents.fromJson(data['promotions']),
        birthday = data['birthday'] as String?,
        enabled = data['enabled'] == true,
        consent = data['consent'] == true;
}

class PushUnavailable implements Exception {
  final String message;
  const PushUnavailable(this.message);
}

class PushService {
  PushService._();
  static final instance = PushService._();
  static const _channel = MethodChannel('delycafe/push');
  static const _deviceKey = 'push.installation';
  static const _providerKey = 'push.provider';
  static const _timeout = Duration(seconds: 10);
  Future<void>? _ready;
  bool _firebase = false;
  bool _rustore = false;
  bool _refreshing = false;
  int _session = 0;
  bool get _android =>
      !kIsWeb && defaultTargetPlatform == TargetPlatform.android;
  bool get _apple => !kIsWeb && defaultTargetPlatform == TargetPlatform.iOS;

  void Function(String)? onOpen;
  void Function(String, String)? onForeground;

  Future<void> start() => _ready ??= _initialize().whenComplete(() {
        if (!_firebase && !_rustore) _ready = null;
      });

  Future<void> _initialize() async {
    if (!_android && !_apple) return;
    if (_android) {
      try {
        _rustore = await _channel.invokeMethod<bool>('hasRuStore') == true;
        if (_rustore) {
          _channel.setMethodCallHandler((call) async {
            if (call.method == 'opened') _open(call.arguments);
          });
          _open(await _channel.invokeMethod<String>('initial'));
        }
        if (await _channel.invokeMethod<bool>('hasFirebase') != true) return;
      } catch (_) {
        return;
      }
    }
    try {
      await Firebase.initializeApp().timeout(_timeout);
      _firebase = true;
      FirebaseMessaging.onMessageOpenedApp
          .listen((m) => _open(m.data['delivery_id']));
      FirebaseMessaging.onMessage.listen((m) {
        final id = m.data['delivery_id'];
        final text = m.notification?.body;
        if (text != null && id is String) onForeground?.call(id, text);
      });
      FirebaseMessaging.instance.onTokenRefresh.listen((_) {
        unawaited(refresh());
      }, onError: (Object _) {});
      // Launch notification delivery can lag behind UIScene initialization.
      unawaited(_readLaunchNotification());
    } catch (_) {
      // A missing Firebase project must not block profile or catalog access.
    }
  }

  Future<void> _readLaunchNotification() async {
    try {
      final initial = await FirebaseMessaging.instance.getInitialMessage();
      _open(initial?.data['delivery_id']);
    } catch (_) {
      // Opening a notification is independent of permission and registration.
    }
  }

  void _open(Object? id) {
    if (id is String && id.isNotEmpty) onOpen?.call(id);
  }

  Future<Map<String, dynamic>> _post(
      String path, Map<String, dynamic> body) async {
    final auth = ApiAuthStorage.instance;
    if (!auth.hasCustomerSession) {
      throw const PushUnavailable('Войдите в аккаунт.');
    }
    final headers =
        await auth.authorizedHeaders(jsonContentType: true).timeout(_timeout);
    final response = await http
        .post(ApiConfig.uri('/api/push/$path/'),
            headers: headers, body: jsonEncode(body))
        .timeout(_timeout);
    if (response.statusCode == 403 && body['action'] == 'refresh') {
      return {'enabled': false, 'consent': false};
    }
    if (response.statusCode != 200) {
      throw const PushUnavailable(
          'Не удалось обновить настройки. Попробуйте ещё раз.');
    }
    return jsonDecode(utf8.decode(response.bodyBytes)) as Map<String, dynamic>;
  }

  Future<String?> openedProduct(String id) async {
    final data = await _post('opened', {'id': id});
    return data['product']?.toString();
  }

  Future<PushPreferences> preferences(
      [Map<String, dynamic> fields = const {}]) async {
    final prefs = await SharedPreferences.getInstance();
    var key = prefs.getString(_deviceKey);
    if (key == null) {
      key = const Uuid().v4();
      await prefs.setString(_deviceKey, key);
    }
    final result = await _post('preferences', {'installation': key, ...fields});
    return PushPreferences(result);
  }

  Future<bool> _permission(bool ask) async {
    if (_android) {
      return await _channel
              .invokeMethod<bool>(ask ? 'request' : 'authorized') ==
          true;
    }
    if (!_firebase) return false;
    final messaging = FirebaseMessaging.instance;
    final settings = ask
        ? await messaging
            .requestPermission()
            .timeout(const Duration(minutes: 1))
        : await messaging.getNotificationSettings().timeout(_timeout);
    return settings.authorizationStatus == AuthorizationStatus.authorized ||
        settings.authorizationStatus == AuthorizationStatus.provisional;
  }

  Future<void> _registerApple(FirebaseMessaging messaging) async {
    // Info.plist disables auto-init until consent and system permission.
    if (!messaging.isAutoInitEnabled) {
      await messaging.setAutoInitEnabled(true).timeout(_timeout);
    }
    final clock = Stopwatch()..start();
    while (clock.elapsed < _timeout) {
      final token = await messaging
          .getAPNSToken()
          .timeout(_timeout - clock.elapsed, onTimeout: () => null);
      if (token != null && token.isNotEmpty) return;
      await Future<void>.delayed(const Duration(milliseconds: 350));
    }
    throw const PushUnavailable(
        'iPhone не получил токен Apple. Проверьте подключение и повторите попытку.');
  }

  Future<String?> _firebaseToken() async {
    if (!_firebase) return null;
    try {
      final messaging = FirebaseMessaging.instance;
      if (_apple) await _registerApple(messaging);
      return await messaging.getToken().timeout(_timeout);
    } on PushUnavailable {
      rethrow;
    } on TimeoutException {
      if (_apple) rethrow;
      return null;
    } catch (_) {
      return null;
    }
  }

  Future<void> _stopAppleRegistration() async {
    if (!_apple || !_firebase) return;
    try {
      await FirebaseMessaging.instance
          .setAutoInitEnabled(false)
          .timeout(_timeout);
    } catch (_) {
      // Local cleanup must not prevent sign-out.
    }
  }

  Future<PushPreferences> setEnabled(bool value, {bool renew = false}) async {
    final session = _session;
    final prefs = await SharedPreferences.getInstance();
    if (!value) {
      final settings = await preferences({'action': 'disable'});
      await prefs.remove(_providerKey);
      await _stopAppleRegistration();
      return settings;
    }
    await start().timeout(_timeout);
    if (!_firebase && !_rustore) {
      throw const PushUnavailable('Уведомления пока недоступны в этой версии.');
    }
    if (!await _permission(!renew)) {
      if (renew) return setEnabled(false);
      throw const PushUnavailable(
          'Разрешите уведомления для Деликафе в настройках телефона.');
    }
    if (session != _session) throw const PushUnavailable('Войдите в аккаунт.');
    var provider = 'fcm';
    var token = await _firebaseToken();
    if ((token == null || token.isEmpty) && _rustore) {
      provider = 'rustore';
      token = await _channel.invokeMethod<String>('ruToken').timeout(_timeout);
    }
    if (token == null || token.isEmpty || session != _session) {
      throw const PushUnavailable(
          'Не удалось подключить уведомления. Повторите позже.');
    }
    final result = await preferences({
      'action': renew ? 'refresh' : 'enable',
      'provider': provider,
      'token': token,
    });
    if (session == _session && result.enabled) {
      await prefs.setString(_providerKey, provider);
    } else {
      await prefs.remove(_providerKey);
      await _stopAppleRegistration();
    }
    return result;
  }

  Future<void> refresh() async {
    if (_refreshing || !ApiAuthStorage.instance.hasCustomerSession) return;
    _refreshing = true;
    try {
      final prefs = await SharedPreferences.getInstance();
      if (prefs.containsKey(_providerKey)) {
        await setEnabled(true, renew: true);
      }
    } catch (_) {
      // The next foreground event will retry without prompting.
    } finally {
      _refreshing = false;
    }
  }

  Future<void> logout() async {
    _session++;
    try {
      final prefs = await SharedPreferences.getInstance();
      final provider = prefs.getString(_providerKey);
      await _stopAppleRegistration();
      if (provider == null) return;
      await prefs.remove(_providerKey);
      try {
        await preferences({'action': 'disable'})
            .timeout(const Duration(seconds: 3));
      } finally {
        if (_firebase && provider == 'fcm') {
          await FirebaseMessaging.instance.deleteToken().timeout(_timeout);
        } else if (_rustore && provider == 'rustore') {
          await _channel.invokeMethod<void>('deleteRuToken').timeout(_timeout);
        }
      }
    } catch (_) {
      // Signing out must also work offline.
    }
  }
}

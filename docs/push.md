# Уведомления Деликафе

В репозитории есть код клиента, API, команда и пять выключенных шаблонов. Установка миграций сама по себе никому ничего не отправит. В первую очередь разверните API, затем выпустите клиент. Текущий идентификатор Android остаётся `com.example.delycafe`. Для другого идентификатора нужна отдельная регистрация Android-приложения в том же проекте Firebase.

## 1. Сервер

Обновите `backend/push/` целиком, `backend/config/{settings,urls,admin_site}.py`, `backend/legal/{services,views}.py` и `backend/requirements.txt`. Рабочий файл `.env` сохраните на сервере.

Из каталога backend в активированном окружении выполните

```bash
python -m pip install -r requirements.txt
python manage.py migrate --plan
python manage.py migrate
python manage.py check
python manage.py send_push
```

Команда без `--apply` только подсчитывает аудиторию включённых сценариев. Если всё выключено, вывод пустой.

В Firebase включите Cloud Messaging API и выдайте сервисному аккаунту разрешение на отправку в нужном проекте. Сохраните его JSON вне сайта и Git, с доступом на чтение только для пользователя службы. В RuStore Консоли откройте приложение → Push-уведомления → Проекты. Укажите в серверном `.env` только используемые каналы.

```dotenv
PUSH_FCM_CREDENTIALS=/var/www/delycafe_backend/secrets/firebase.json
PUSH_RUSTORE_PROJECT=
PUSH_RUSTORE_TOKEN=
```

Здесь `PUSH_RUSTORE_TOKEN` — сервисный токен. Не включайте его и закрытые ключи в приложение. После настройки перезапустите `sudo systemctl restart delycafe_backend`.

## 2. Телефоны

В проекте Runner ссылка на `ios/Runner/GoogleService-Info.plist` уже добавлена в Copy Bundle Resources. Повторно добавлять её в Xcode не нужно. До отправки изменений в GitHub задайте в Xcode Cloud → Edit Workflow → Environment → Environment Variables секретную переменную `FIREBASE_IOS_PLIST_BASE64`. Для копирования значения из корня проекта используйте PowerShell.

```powershell
[Convert]::ToBase64String([IO.File]::ReadAllBytes((Resolve-Path 'ios/Runner/GoogleService-Info.plist').Path)) | Set-Clipboard
```

Скрипт `ci_post_clone.sh` восстановит файл и проверит проект и Bundle ID до установки зависимостей.

- В одном проекте Firebase зарегистрируйте оба пакета Android. Файлы `google-services.json` храните в папках соответствующих вариантов вне Git. Отладка без файла возможна без FCM, для релиза файл обязателен.
- RuStore (`com.example.delycafe`) использует `android/app/src/rustore/google-services.json`, существующую подпись из `android/key.properties` и `rustorePushProject=ИДЕНТИФИКАТОР_ПРОЕКТА` из пользовательского `GRADLE_USER_HOME/gradle.properties`. Если FCM не дал токен, приложение пробует RuStore. Соберите APK командой `flutter build apk --release --flavor rustore`.
- Google Play (`com.ver.delycafe`) использует `android/app/src/googleplay/google-services.json` и только FCM. Свойство RuStore можно оставить. Для ключа загрузки используйте `~/.android/delycafe-googleplay/key.properties` по образцу `android/key.properties.example`. Относительный путь storeFile отсчитывается от папки с настройками. Храните защищённую резервную копию ключа и паролей. Соберите AAB командой `flutter build appbundle --release --flavor googleplay`.
- Для iPhone зарегистрируйте существующий Bundle ID в Firebase, сохраните скачанный файл в `ios/Runner/GoogleService-Info.plist`. В Apple Developer включите Push Notifications для этого App ID, обновите профиль подписи и загрузите ключ APNs в настройки Cloud Messaging проекта Firebase. В Xcode проверьте Push Notifications и Background Modes → Remote notifications. В архиве для публикации проверьте production entitlement. Для картинок системного уведомления iOS дополнительно потребуется Notification Service Extension. Текущий клиент рассчитан на текстовые уведомления iOS.
- После настройки выполните `flutter pub get`. До публикации проверьте разрешения и открытие уведомления на реальных телефонах, включая закрытое приложение. Системное разрешение запрашивается после включения переключателя в профиле. Дату можно указать или удалить независимо от подписки. При первом подключении нужны обязательные согласия и согласие на рекламные сообщения.

## 3. Контрольный запуск и расписание

1. Оставьте cron выключенным. На своём тестовом телефоне откройте «Мой профиль», укажите день рождения и включите уведомления. Отзыв общего согласия в «Политике» отменяет подписки на всех телефонах. Переключатель профиля относится к текущему телефону.
2. Сохраните выключенную рассылку. Откройте её в админке, нажмите «Отправить тест», выберите свой аккаунт по ID и последним цифрам телефона и подтвердите отправку. Используется сохранённая версия. Тест можно повторять независимо от расписания. Для бонусов подставляется пример 10 без изменения баланса.
3. Проверьте уведомление на телефоне и переход к выбранному товару. Тесты сохраняются с отдельными идентификаторами для переходов и исключены из статистики. Для обычных рассылок «Принято сервисом» означает успешный ответ провайдера, «Открыто» означает, что приложение передало на сервер событие нажатия.
4. Включите только нужные сценарии. Добавьте следующую строку в crontab пользователя delycafe, сохранив существующие задачи.

```cron
*/5 * * * * cd /var/www/delycafe_backend/Delycafe/backend && /usr/bin/flock -n /var/www/delycafe_backend/push.lock /var/www/delycafe_backend/venv/bin/python manage.py send_push --apply >> /var/www/delycafe_backend/push.log 2>&1
```

## Отбор получателей

- Напоминание отправляется в день, когда прошло ровно указанное число календарных дней после последнего оплаченного, не отменённого заказа. Срок отсчитывается заново с каждой покупкой. Сценарий 30 дней можно включить отдельно от 14 и 60.
- Поздравление отправляется один раз за календарный год. Для 29 февраля в обычный год используется 28 февраля. В базе хранится только месяц и день.
- Бонусное сообщение учитывает фактическое положительное начисление за последний час после подключения устройства. Оно не меняет баланс. В тексте можно использовать `{amount}`.
- Время задаётся по Екатеринбургу. Разовая рассылка действует до конца выбранного дня. Для повторной акции создайте новую запись.
- Отправка идёт на последнее активное подписанное устройство клиента. Уникальность события в БД защищает от дублей. Если запрос завершился с неизвестным результатом, автоповтора нет. Ошибки учитываются в статистике, настройки сервисов проверяйте до запуска. Время вызова и ошибки команды смотрите в журнале cron и `push.log`.

Справка по [Flutter и Firebase](https://firebase.google.com/docs/cloud-messaging/flutter/get-started), [отправке через FCM](https://firebase.google.com/docs/cloud-messaging/send/v1-api) и [RuStore Push](https://www.rustore.ru/help/sdk/push-notifications/send-push-notifications).

part of 'profile_screen.dart';

class _ProfileNotifications extends StatefulWidget {
  const _ProfileNotifications({super.key});

  @override
  State<_ProfileNotifications> createState() => _ProfileNotificationsState();
}

class _ProfileNotificationsState extends State<_ProfileNotifications> {
  final _service = PushService.instance;
  PushPreferences? _settings;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    unawaited(_update(() => _service.preferences()));
  }

  Future<void> _update(Future<PushPreferences> Function() task) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      final result = await task();
      if (mounted) setState(() => _settings = result);
    } catch (e) {
      if (!mounted || _settings == null) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(e is PushUnavailable
            ? e.message
            : 'Не удалось сохранить. Проверьте соединение.'),
      ));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _pick() async {
    final date = await showModalBottomSheet<String>(
      context: context,
      useSafeArea: true,
      isScrollControlled: true,
      showDragHandle: true,
      backgroundColor: Colors.white,
      builder: (_) => BirthdayPicker(initial: _settings?.birthday),
    );
    if (!mounted || date == null) return;
    await _update(
        () => _service.preferences({'birthday': date.isEmpty ? null : date}));
  }

  Future<void> _toggle(bool enabled) async {
    if (enabled && _settings?.consent != true) {
      final proceed = await showDialog<bool>(
        context: context,
        builder: (context) => AlertDialog(
          title: const Text('Уведомления от Деликафе'),
          content: const Text(
              'Для поздравлений и предложений отметьте согласие на рекламные и информационные сообщения. Затем сохраните выбор.'),
          actions: [
            TextButton(
                onPressed: () => Navigator.pop(context),
                child: const Text('Отмена')),
            TextButton(
                onPressed: () => Navigator.pop(context, true),
                child: const Text('К согласиям')),
          ],
        ),
      );
      if (!mounted || proceed != true) return;
      await Navigator.push(context,
          MaterialPageRoute(builder: (_) => const LegalPolicyScreen()));
      if (!mounted) return;
      await _update(() => _service.preferences());
      if (!mounted || _settings?.consent != true) return;
    }
    await _update(() => _service.setEnabled(enabled));
  }

  @override
  Widget build(BuildContext context) {
    final settings = _settings;
    final date = settings?.birthday;
    return Padding(
      padding: const EdgeInsets.only(top: 12),
      child: _InfoCard(
        title: 'День рождения',
        icon: CupertinoIcons.gift,
        child: settings == null
            ? _busy
                ? const LinearProgressIndicator()
                : TextButton(
                    onPressed: () => _update(() => _service.preferences()),
                    child: const Text('Повторить загрузку'))
            : Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                InkWell(
                  onTap: _busy ? null : _pick,
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(minHeight: 44),
                    child: Row(children: [
                      Expanded(
                          child: Text(
                              date == null
                                  ? 'Выбрать дату'
                                  : birthdayLabel(date),
                              style: _valueStyle.copyWith(
                                  color: AppColors.header))),
                      const Icon(CupertinoIcons.chevron_right,
                          size: 18, color: AppColors.header),
                    ]),
                  ),
                ),
                const Divider(height: 18),
                Row(children: [
                  const Expanded(
                      child: Text('Уведомления', style: _valueStyle)),
                  CupertinoSwitch(
                    activeTrackColor: AppColors.header,
                    value: settings.enabled,
                    onChanged: _busy ? null : _toggle,
                  ),
                ]),
                const Text('Поздравления, акции и бонусы на этом телефоне.',
                    style: _subtleStyle),
                if (_busy) const LinearProgressIndicator(),
              ]),
      ),
    );
  }
}

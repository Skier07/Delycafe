import 'package:delycafe/ui/tokens/app_colors.dart';
import 'package:flutter/cupertino.dart';
import 'package:flutter/material.dart';

const _months = [
  'января',
  'февраля',
  'марта',
  'апреля',
  'мая',
  'июня',
  'июля',
  'августа',
  'сентября',
  'октября',
  'ноября',
  'декабря',
];

String birthdayLabel(String monthDay) {
  final date = DateTime.parse('2000-$monthDay');
  return '${date.day} ${_months[date.month - 1]}';
}

class BirthdayPicker extends StatefulWidget {
  final String? initial;
  const BirthdayPicker({super.key, this.initial});

  @override
  State<BirthdayPicker> createState() => _BirthdayPickerState();
}

class _BirthdayPickerState extends State<BirthdayPicker> {
  late int day;
  late int month;
  late final FixedExtentScrollController days;
  late final FixedExtentScrollController months;

  int get count => DateTime(2000, month + 1, 0).day;

  @override
  void initState() {
    super.initState();
    final initial = widget.initial == null
        ? DateTime.now()
        : DateTime.parse('2000-${widget.initial}');
    day = initial.day;
    month = initial.month;
    days = FixedExtentScrollController(initialItem: day - 1);
    months = FixedExtentScrollController(initialItem: month - 1);
  }

  @override
  void dispose() {
    days.dispose();
    months.dispose();
    super.dispose();
  }

  void _monthChanged(int index) {
    setState(() {
      month = index + 1;
      if (day > count) {
        day = count;
        days.jumpToItem(day - 1);
      }
    });
  }

  void _save() {
    final selectedMonth = months.selectedItem + 1;
    final limit = DateTime(2000, selectedMonth + 1, 0).day;
    final selectedDay = (days.selectedItem + 1).clamp(1, limit);
    Navigator.pop(context,
        "${selectedMonth.toString().padLeft(2, '0')}-${selectedDay.toString().padLeft(2, '0')}");
  }

  @override
  Widget build(BuildContext context) {
    return SafeArea(
      child: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(16, 8, 16, 16),
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          const Text('День рождения',
              style: TextStyle(
                  fontWeight: FontWeight.w700,
                  fontSize: 21,
                  color: AppColors.header)),
          const SizedBox(height: 6),
          const Text('Для поздравления нужны только день и месяц.',
              textAlign: TextAlign.center),
          SizedBox(
            height: 216,
            child: MediaQuery.withClampedTextScaling(
              maxScaleFactor: 1.4,
              child: Row(children: [
                Expanded(
                    child: CupertinoPicker(
                  scrollController: days,
                  itemExtent: 44,
                  onSelectedItemChanged: (i) => day = i + 1,
                  children: List.generate(
                      count, (i) => Center(child: Text('${i + 1}'))),
                )),
                Expanded(
                    flex: 2,
                    child: CupertinoPicker(
                      scrollController: months,
                      itemExtent: 44,
                      onSelectedItemChanged: _monthChanged,
                      children: [
                        for (final name in _months)
                          Center(child: FittedBox(child: Text(name))),
                      ],
                    )),
              ]),
            ),
          ),
          SizedBox(
            width: double.infinity,
            child: FilledButton(
              style: FilledButton.styleFrom(
                  backgroundColor: AppColors.header,
                  minimumSize: const Size(0, 50)),
              onPressed: _save,
              child: const Text('Сохранить'),
            ),
          ),
          Wrap(alignment: WrapAlignment.center, children: [
            TextButton(
                onPressed: () => Navigator.pop(context),
                child: const Text('Отмена')),
            if (widget.initial != null)
              TextButton(
                  onPressed: () => Navigator.pop(context, ''),
                  child: const Text('Убрать дату',
                      style: TextStyle(color: Colors.red))),
          ]),
        ]),
      ),
    );
  }
}

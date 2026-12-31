import 'dart:async';

import 'package:delycafe/ui/components/glass/shader_glass_container.dart';
import 'package:delycafe/utils/delivery_schedule.dart';
import 'package:flutter/material.dart';

/// The portal follows its checkout route, even when the form is scrolled.
class OrderingClosedBanner extends StatefulWidget {
  const OrderingClosedBanner({super.key});

  @override
  State<OrderingClosedBanner> createState() => OrderingClosedBannerState();
}

class OrderingClosedBannerState extends State<OrderingClosedBanner>
    with SingleTickerProviderStateMixin {
  final _portal = OverlayPortalController();
  late final AnimationController _animation;
  late final _offset = Tween<Offset>(
    begin: const Offset(0, -1.15),
    end: Offset.zero,
  ).chain(CurveTween(curve: Curves.easeOutCubic)).animate(_animation);
  Timer? _timer;
  String _message = '';

  bool get visible =>
      _portal.isShowing && _animation.status != AnimationStatus.reverse;

  @override
  void initState() {
    super.initState();
    _animation = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 430),
      reverseDuration: const Duration(milliseconds: 230),
    )..addStatusListener((status) {
        if (status == AnimationStatus.dismissed) _portal.hide();
      });
  }

  void show({String? reopening}) {
    if (ModalRoute.isCurrentOf(context) == false) return;
    _timer?.cancel();
    setState(() {
      _message = reopening ??
          'Ждём вас ${DeliverySchedule.formatNextOpening(DeliverySchedule.now)}!';
    });
    _portal.show();
    if (MediaQuery.disableAnimationsOf(context)) {
      _animation.value = 1;
    } else {
      _animation.forward();
    }
    if (!MediaQuery.accessibleNavigationOf(context)) {
      _timer = Timer(const Duration(seconds: 6), hide);
    }
  }

  void hide() {
    _timer?.cancel();
    if (!_portal.isShowing) return;
    if (MediaQuery.disableAnimationsOf(context)) {
      _portal.hide();
    } else {
      _animation.reverse();
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    _animation.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => OverlayPortal(
        controller: _portal,
        overlayChildBuilder: (context) => Align(
          alignment: Alignment.topCenter,
          child: SlideTransition(
            position: _offset,
            child: Padding(
              padding: EdgeInsets.fromLTRB(
                14,
                MediaQueryData.fromView(View.of(context)).viewPadding.top + 10,
                14,
                0,
              ),
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 460),
                child: Semantics(
                  liveRegion: true,
                  button: true,
                  onDismiss: hide,
                  hint: 'Нажмите, чтобы закрыть уведомление',
                  child: GestureDetector(
                    onVerticalDragEnd: (details) {
                      if ((details.primaryVelocity ?? 0) < 0) hide();
                    },
                    child: _GlassNotice(
                      message: _message,
                      onClose: hide,
                      animation: _animation,
                    ),
                  ),
                ),
              ),
            ),
          ),
        ),
        child: const SizedBox.shrink(),
      );
}

class _GlassNotice extends StatelessWidget {
  const _GlassNotice({
    required this.message,
    required this.onClose,
    required this.animation,
  });
  final String message;
  final VoidCallback onClose;
  final Animation<double> animation;

  @override
  Widget build(BuildContext context) {
    final highContrast = MediaQuery.highContrastOf(context);
    return ShaderGlassContainer(
      onPressed: onClose,
      padding: EdgeInsets.zero,
      tint: const Color(0xFFCAE6FF),
      borderRadius: 27,
      liquidThickness: 28,
      liquidRefractiveIndex: 1.38,
      liquidBlur: 3.5,
      blur: 4.5,
      child: CustomPaint(
        painter: _NoticeGlass(animation, highContrast),
        child: Padding(
          padding: const EdgeInsets.fromLTRB(14, 15, 14, 15),
          child: AnimatedSize(
            alignment: Alignment.topCenter,
            duration: MediaQuery.disableAnimationsOf(context)
                ? Duration.zero
                : const Duration(milliseconds: 220),
            curve: Curves.easeOutCubic,
            child: Row(children: [
              const DecoratedBox(
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  gradient: LinearGradient(
                    begin: Alignment.topLeft,
                    end: Alignment.bottomRight,
                    colors: [Color(0xFFFFE5A0), Color(0xFFFFAF50)],
                  ),
                ),
                child: SizedBox.square(
                  dimension: 42,
                  child: Icon(Icons.schedule_rounded,
                      size: 26, color: Color(0xFF152852)),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                  child: SingleChildScrollView(
                key: ValueKey(message),
                primary: false,
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text('Приём заказов закрыт',
                        style: TextStyle(
                          color: Color(0xFF0C204D),
                          fontWeight: FontWeight.w700,
                          fontSize: 17,
                          height: 1.2,
                          letterSpacing: -0.3,
                        )),
                    const SizedBox(height: 4),
                    Text(message,
                        style: const TextStyle(
                          color: Color(0xFF172F54),
                          fontSize: 14,
                          height: 1.3,
                          fontWeight: FontWeight.w500,
                        )),
                  ],
                ),
              )),
              const SizedBox(width: 8),
              const CircleAvatar(
                radius: 13,
                backgroundColor: Color(0x70FFFFFF),
                child: Icon(Icons.close_rounded,
                    color: Color(0xFF263F62), size: 17),
              ),
            ]),
          ),
        ),
      ),
    );
  }
}

/// Keep the rim clear so the refracted background remains visible. All
/// reflections are painted inside the lens, behind the text and icons.
class _NoticeGlass extends CustomPainter {
  _NoticeGlass(this.animation, this.highContrast) : super(repaint: animation);

  final Animation<double> animation;
  final bool highContrast;

  @override
  void paint(Canvas canvas, Size size) {
    final bounds = Offset.zero & size;
    final lens = RRect.fromRectAndRadius(bounds, const Radius.circular(26));
    if (highContrast) {
      canvas.drawRRect(lens, Paint()..color = Colors.white);
      return;
    }

    canvas.save();
    canvas.clipRRect(lens);
    final paint = Paint();
    canvas.drawRRect(lens, Paint()..color = const Color(0x29DEEEFF));
    // A soft inner wash protects contrast on the dark checkout header.
    canvas.drawRRect(
      lens.deflate(6),
      paint
        ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 5)
        ..shader = const LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [Color(0xB8FFFFFF), Color(0x9DEBFAFF), Color(0x84B9D7FD)],
        ).createShader(bounds),
    );
    paint.maskFilter = null;
    final glint = animation.value * 2.3 - 1.55;
    canvas.drawRRect(
      lens,
      paint
        ..shader = LinearGradient(
          begin: Alignment(glint - .32, -.55),
          end: Alignment(glint + .29, .55),
          colors: const [
            Color(0x00FFFFFF),
            Color(0x3FFFFFFF),
            Color(0x0FFFFFFF),
            Color(0x00FFFFFF),
          ],
          stops: const [0, .45, .49, 1],
        ).createShader(bounds),
    );
    const rim = LinearGradient(
      begin: Alignment.topLeft,
      end: Alignment.bottomRight,
      colors: [
        Color(0xFFFFFFFF),
        Color(0x47FFFFFF),
        Color(0x221E599E),
        Color(0x90D5F6FF),
        Color(0xFFFFFFFF),
      ],
      stops: [0, .31, .56, .84, 1],
    );
    paint.shader = rim.createShader(bounds);
    canvas.drawDRRect(lens, lens.deflate(1.5), paint);
    canvas.drawDRRect(lens.deflate(1.5), lens.deflate(5),
        paint..maskFilter = const MaskFilter.blur(BlurStyle.normal, 2.5));
    canvas.restore();
  }

  @override
  bool shouldRepaint(_NoticeGlass oldDelegate) =>
      oldDelegate.animation != animation ||
      oldDelegate.highContrast != highContrast;
}

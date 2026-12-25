import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:cached_network_image/cached_network_image.dart';
import 'package:delycafe/config/api_config.dart';
import 'package:delycafe/models/product_motion.dart';
import 'package:delycafe/utils/haptic_feedback.dart';
import 'package:flutter/widgets.dart';

class ProductMotionImage extends StatelessWidget {
  const ProductMotionImage({
    super.key,
    required this.motion,
    required this.fallback,
  });

  final ProductMotion motion;
  final Widget fallback;

  @override
  Widget build(BuildContext context) {
    if (MediaQuery.disableAnimationsOf(context)) return fallback;
    final base =
        CachedNetworkImageProvider(ApiConfig.normalizeMediaUrl(motion.base));
    final piece =
        CachedNetworkImageProvider(ApiConfig.normalizeMediaUrl(motion.piece));
    return ProductMotionLayers(
      key: ValueKey((base, piece)),
      motion: motion,
      base: base,
      piece: piece,
      fallback: fallback,
    );
  }
}

class ProductMotionLayers extends StatefulWidget {
  const ProductMotionLayers({
    super.key,
    required this.motion,
    required this.base,
    required this.piece,
    required this.fallback,
  });

  final ProductMotion motion;
  final ImageProvider base, piece;
  final Widget fallback;

  @override
  State<ProductMotionLayers> createState() => _ProductMotionLayersState();
}

class _ProductMotionLayersState extends State<ProductMotionLayers>
    with SingleTickerProviderStateMixin {
  late final _slide = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 260),
    reverseDuration: const Duration(milliseconds: 320),
  );
  late final _progress = CurvedAnimation(
    parent: _slide,
    curve: Curves.easeOutCubic,
    reverseCurve: Curves.easeInBack,
  );
  late final Future<bool> _ready = _load();

  Future<bool> _load() async {
    var ok = true;
    await Future.wait([
      for (final layer in [widget.base, widget.piece])
        precacheImage(layer, context, onError: (error, stack) => ok = false),
    ]);
    return ok;
  }

  @override
  void dispose() {
    _progress.dispose();
    _slide.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<bool>(
      future: _ready,
      builder: (context, snapshot) {
        if (snapshot.data != true) return widget.fallback;
        return Listener(
          onPointerCancel: (_) => _slide.reverse(),
          child: GestureDetector(
            behavior: HitTestBehavior.opaque,
            onLongPressStart: (_) {
              if (widget.motion.haptic) AppHaptics.selection();
              _slide.forward();
            },
            onLongPressEnd: (_) => _slide.reverse(),
            onLongPressCancel: () => _slide.reverse(),
            child: LayoutBuilder(builder: _scene),
          ),
        );
      },
    );
  }

  Widget _scene(BuildContext context, BoxConstraints constraints) {
    final m = widget.motion;
    // Reserve room for both positions so the base never shifts or is cropped.
    final left = math.min(0, m.x + m.dx);
    final top = math.min(0, m.y + m.dy);
    final width = math.max(100, m.x + m.size + math.max(0, m.dx)) - left;
    final height = math.max(100, m.y + m.size + math.max(0, m.dy)) - top;
    final unit =
        math.min(constraints.maxWidth / width, constraints.maxHeight / height);
    final ox = (constraints.maxWidth - width * unit) / 2 - left * unit;
    final oy = (constraints.maxHeight - height * unit) / 2 - top * unit;
    return Stack(
      fit: StackFit.expand,
      children: [
        Positioned(
          left: ox,
          top: oy,
          width: 100 * unit,
          height: 100 * unit,
          child: Image(image: widget.base, excludeFromSemantics: true),
        ),
        Positioned(
          left: ox + m.x * unit,
          top: oy + m.y * unit,
          width: m.size * unit,
          height: m.size * unit,
          child: AnimatedBuilder(
            animation: _progress,
            child: Image(image: widget.piece, excludeFromSemantics: true),
            builder: (context, child) {
              final t = _progress.value;
              return Transform.translate(
                offset: Offset(m.dx * unit * t, m.dy * unit * t),
                child: Stack(
                    fit: StackFit.expand,
                    clipBehavior: Clip.none,
                    children: [
                      if (t > 0)
                        Transform.translate(
                          offset: Offset(0, 4 * t),
                          child: ImageFiltered(
                            imageFilter:
                                ui.ImageFilter.blur(sigmaX: 3, sigmaY: 3),
                            child: Image(
                              image: widget.piece,
                              color: const Color(0xFF241002)
                                  .withValues(alpha: 0.16 * t),
                              colorBlendMode: BlendMode.srcIn,
                              excludeFromSemantics: true,
                            ),
                          ),
                        ),
                      child!,
                    ]),
              );
            },
          ),
        ),
      ],
    );
  }
}

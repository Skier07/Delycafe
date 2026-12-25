class ProductMotion {
  const ProductMotion({
    required this.base,
    required this.piece,
    required this.x,
    required this.y,
    required this.size,
    required this.dx,
    required this.dy,
    required this.haptic,
  });

  final String base, piece;
  // All distances use the square base image as their reference.
  final int x, y, size, dx, dy;
  final bool haptic;

  static ProductMotion? parse(Object? value) {
    if (value is! Map) return null;
    bool validUrl(Object? raw) {
      if (raw is! String || raw.trim().isEmpty) return false;
      final uri = Uri.tryParse(raw);
      return uri != null &&
          ((raw.startsWith('/') && !uri.hasAuthority) ||
              (uri.host.isNotEmpty && ['http', 'https'].contains(uri.scheme)));
    }

    bool inRange(String field, int min, int max) {
      final number = value[field];
      return number is int && number >= min && number <= max;
    }

    if (!validUrl(value['base']) ||
        !validUrl(value['piece']) ||
        !inRange('x', 0, 100) ||
        !inRange('y', 0, 100) ||
        !inRange('size', 1, 100) ||
        !inRange('dx', -30, 30) ||
        !inRange('dy', -30, 30) ||
        (value['dx'] == 0 && value['dy'] == 0)) {
      return null;
    }
    return ProductMotion(
      base: value['base'],
      piece: value['piece'],
      x: value['x'],
      y: value['y'],
      size: value['size'],
      dx: value['dx'],
      dy: value['dy'],
      haptic: value['haptic'] == true,
    );
  }

  Map<String, dynamic> toJson() => {
        'base': base,
        'piece': piece,
        'x': x,
        'y': y,
        'size': size,
        'dx': dx,
        'dy': dy,
        'haptic': haptic,
      };
}

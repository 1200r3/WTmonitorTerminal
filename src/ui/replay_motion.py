from __future__ import annotations

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF, QTransform


# Match the thin line over the dim map without blending thousands of overlapping
# segments on every wheel step. The stationary layer uses full antialiasing.
_LINE_COLOR = QColor(151, 167, 182)
_RED_COLOR = QColor(255, 64, 61)  # #ff403d
_BLUE_COLOR = QColor(56, 150, 255)  # #3896ff


class MotionGeometry:
    """缩放/平移过程中用于临时预览的批量几何。

    构造时把所有归一化坐标（0..1）放大到 1024 基准的地图坐标，
    之后每帧只设置一次世界变换并批量绘制，不做逐坐标的 Python 变换。
    """

    MAP_SCALE = 1024.0
    CACHE_SIZE = 2048
    DENSE = 800
    _RED_DIAMETER = 7.0
    _BLUE_SIZE = 6.0

    def __init__(self, points, pairs):
        scale = self.MAP_SCALE
        self._lines: list[QLineF] = []
        red_points: list[QPointF] = []
        blue_points: list[QPointF] = []

        if pairs:
            # pairs 存在时只显示每对的两端及其连线：
            # (kx, ky) 为红圆端点，(vx, vy) 为蓝方端点。
            for kx, ky, vx, vy in pairs:
                k_point = QPointF(kx * scale, ky * scale)
                v_point = QPointF(vx * scale, vy * scale)
                self._lines.append(QLineF(k_point, v_point))
                red_points.append(k_point)
                blue_points.append(v_point)
        else:
            for point_type, x, y in (points or ()):
                point = QPointF(x * scale, y * scale)
                if point_type == 0:
                    red_points.append(point)
                else:
                    blue_points.append(point)

        self._red_points = QPolygonF(red_points)
        self._blue_points = QPolygonF(blue_points)
        self._line_image = None
        if len(self._lines) >= self.DENSE:
            # Cache only the lines in map space. Keep endpoints at screen size.
            side = self.CACHE_SIZE
            image = QImage(side, side, QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            with QPainter(image) as p:
                p.scale(side / scale, side / scale)
                p.setPen(QPen(_LINE_COLOR, 0))
                p.drawLines(self._lines)
            self._line_image = image

    def draw(self, painter: QPainter, transform: QTransform, width: int, height: int) -> None:
        if width <= 0 or height <= 0:
            return
        if (
            not self._lines
            and self._red_points.isEmpty()
            and self._blue_points.isEmpty()
        ):
            return

        device = painter.device()
        dpr = float(device.devicePixelRatioF()) if device is not None else 1.0
        if dpr <= 0.0:
            dpr = 1.0

        painter.save()
        try:
            painter.setRenderHint(QPainter.Antialiasing, False)

            # 地图坐标（1024 基准）-> 底图像素坐标 -> 当前视口逻辑坐标
            map_transform = QTransform.fromScale(
                width / self.MAP_SCALE,
                height / self.MAP_SCALE,
            )
            painter.setWorldTransform(map_transform * transform)

            span = max(width * abs(transform.m11()), height * abs(transform.m22())) * dpr
            # At deep zoom switch back to vectors to avoid enlarging raster pixels.
            if self._line_image is not None and span <= 3.5 * self.CACHE_SIZE:
                painter.setRenderHint(QPainter.SmoothPixmapTransform, False)
                painter.drawImage(QRectF(0, 0, self.MAP_SCALE, self.MAP_SCALE), self._line_image)
            elif self._lines:
                line_pen = QPen(_LINE_COLOR)
                line_pen.setCosmetic(True)
                line_pen.setWidth(0)  # one physical pixel during navigation
                line_pen.setCapStyle(Qt.SquareCap)
                line_pen.setJoinStyle(Qt.MiterJoin)
                painter.setPen(line_pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawLines(self._lines)

            if not self._red_points.isEmpty():
                red_pen = QPen(_RED_COLOR)
                red_pen.setCosmetic(True)
                red_pen.setWidthF(self._RED_DIAMETER * dpr)
                red_pen.setCapStyle(Qt.RoundCap)
                red_pen.setJoinStyle(Qt.RoundJoin)
                painter.setPen(red_pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawPoints(self._red_points)

            if not self._blue_points.isEmpty():
                blue_pen = QPen(_BLUE_COLOR)
                blue_pen.setCosmetic(True)
                blue_pen.setWidthF(self._BLUE_SIZE * dpr)
                blue_pen.setCapStyle(Qt.SquareCap)
                blue_pen.setJoinStyle(Qt.MiterJoin)
                painter.setPen(blue_pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawPoints(self._blue_points)
        finally:
            painter.restore()

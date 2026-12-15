"""Shared drawing for tactical areas on the map and in share previews."""
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPainterPath, QPen, QTransform
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem

from ..i18n import tr
from ..store.areas import AREA_TYPES
from ..store.models import MARKER_TYPES

_SPAWN_TILE = 16
# Qt flattens curves during boolean operations. Work at higher resolution.
_UNION_SCALE = 32.0


@lru_cache(maxsize=4)
def _spawn_texture(pixel_size):
    tile = float(_SPAWN_TILE)
    image = QImage(pixel_size, pixel_size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(237, 75, 27, 26))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.scale(pixel_size / tile, pixel_size / tile)
    pen = QPen(QColor(237, 75, 27, 88), 2.75)
    pen.setCapStyle(Qt.PenCapStyle.FlatCap)
    painter.setPen(pen)
    for offset in (-tile, 0.0, tile):
        painter.drawLine(QPointF(offset - tile, -tile), QPointF(offset + 2 * tile, 2 * tile))
    painter.end()
    return image


def area_path(shape, geometry, width, height):
    path = QPainterPath()
    if shape == "circle":
        x, y, radius = geometry
        radius *= min(width, height)
        path.addEllipse(QPointF(x * width, y * height), radius, radius)
    elif shape == "ellipse":
        x, y, ux, uy, vx, vy = geometry
        path.addEllipse(QPointF(), 1, 1)
        return QTransform(ux * width, uy * height, vx * width, vy * height,
                          x * width, y * height).map(path)
    elif geometry:
        x, y = geometry[0]
        path.moveTo(x * width, y * height)
        for x, y in geometry[1:]:
            path.lineTo(x * width, y * height)
        if len(geometry) >= 3:
            path.closeSubpath()
    return path


def _union_outline(areas, width, height):
    scale = QTransform.fromScale(_UNION_SCALE, _UNION_SCALE)
    inverse = QTransform.fromScale(1.0 / _UNION_SCALE, 1.0 / _UNION_SCALE)
    combined = QPainterPath()
    for area in areas:
        path = scale.map(area_path(area.shape, area.geometry, width, height))
        combined = path if combined.isEmpty() else combined.united(path)
    return inverse.map(combined)


def spawn_area_items(areas, width, height, clip_bounds=None):
    """Build automatic spawn-zone items, merging zones that share a team."""
    groups = {}
    for i, area in enumerate(areas):
        # layout_areas encodes the mission team in each public area ID.
        team = next((key for key in ("public-1-", "public-2-") if area.id.startswith(key)), i)
        groups.setdefault(team, []).append(area)
    return [AreaItem(group[0], width, height, clip_bounds=clip_bounds,
                     spawn_detection=True, areas=group)
            for group in groups.values()]


class AreaItem(QGraphicsPathItem):
    def __init__(self, area, width, height, *, selectable=False, clip_bounds=None,
                 spawn_detection=False, areas=None):
        super().__init__()
        self.area = area
        self._areas = tuple(areas) if areas else (area,)
        self._clip_bounds = clip_bounds
        self._spawn_detection = spawn_detection
        self.setZValue(1)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, selectable)
        self.setToolTip(tr(AREA_TYPES[area.type]))
        self.layout_on_map(width, height)

    def layout_on_map(self, width, height):
        left, top, right, bottom = self._clip_bounds or (0, 0, 1, 1)
        self._map_rect = QRectF(left * width, top * height, (right - left) * width, (bottom - top) * height)
        if len(self._areas) > 1:
            self._outline = _union_outline(self._areas, width, height)
        else:
            self._outline = area_path(self.area.shape, self.area.geometry, width, height)
        map_path = QPainterPath()
        map_path.addRect(self._map_rect)
        self.setPath(self._outline.intersected(map_path))

    def paint(self, painter, option, widget=None):
        self.paint_area(painter)

    def boundary_near(self, rect):
        return (self._map_rect.intersects(rect) and self._outline.controlPointRect().intersects(rect)
                and self._outline.intersects(rect) and not self._outline.contains(rect))

    def paint_area(self, painter, *, boundary_only=False):
        painter.save()
        painter.setClipRect(self._map_rect, Qt.ClipOperation.IntersectClip)
        if self._spawn_detection:
            pen = QPen(QColor(237, 75, 27, 182), 1.5, Qt.PenStyle.SolidLine)
            pen.setCosmetic(True)
            if boundary_only:
                brush = Qt.BrushStyle.NoBrush
            else:
                dpr = painter.device().devicePixelRatioF()
                pixel_size = max(1, round(_SPAWN_TILE * max(1.0, dpr)))
                brush = QBrush(_spawn_texture(pixel_size))
                # Cancel scale and rotation only. The brush must pan with the map.
                world = painter.worldTransform()
                linear = QTransform(world.m11(), world.m12(), world.m21(), world.m22(), 0, 0)
                inverse, ok = linear.inverted()
                if ok:
                    scale = _SPAWN_TILE / pixel_size
                    brush.setTransform(QTransform.fromScale(scale, scale) * inverse)
        else:
            pen, brush = area_style(self.area.type, highlighted=self.isSelected())
            if boundary_only:
                brush = Qt.BrushStyle.NoBrush
        painter.setPen(pen)
        painter.setBrush(brush)
        painter.drawPath(self._outline)
        painter.restore()


class AreaBoundaryOverlay(QGraphicsItem):
    """Redraw only the boundary strokes within the player's immediate screen area."""

    def __init__(self):
        super().__init__()
        self._rect = QRectF()
        self._areas = ()
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.hide()

    def show_boundaries(self, rect, areas):
        areas = tuple(areas)
        if not areas:
            self.hide()
            self._areas = ()
            return
        if rect == self._rect and areas == self._areas:
            return
        if rect != self._rect:
            self.prepareGeometryChange()
            self._rect = rect
        self._areas = areas
        self.show()
        self.update()

    def boundingRect(self):
        return self._rect

    def shape(self):
        return QPainterPath()  # 装饰图层不拦截标注的点击、拖动或右键菜单。

    def paint(self, painter, option, widget=None):
        painter.save()
        painter.setClipRect(self._rect, Qt.ClipOperation.IntersectClip)
        for area in self._areas:
            area.paint_area(painter, boundary_only=True)
        painter.restore()


def area_style(kind, *, highlighted=False):
    color = QColor(MARKER_TYPES[kind][1])
    pen = QPen(color, 3 if highlighted else 2,
               Qt.PenStyle.DashLine if kind == "rally" else Qt.PenStyle.SolidLine)
    pen.setCosmetic(True)
    color.setAlpha(66 if highlighted else 36)
    return pen, QBrush(color)

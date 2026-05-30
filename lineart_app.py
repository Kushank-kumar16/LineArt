"""Interactive curve-stitching / string-art editor.

Run with:
    python lineart_app.py

The app lets you draw connected straight segments, subdivides every segment,
and stitches matching subdivision points between neighboring segments to create
parabolic-envelope string art illusions.
"""

from __future__ import annotations

import json
import math
import struct
import sys
import traceback
from dataclasses import dataclass, field
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFileDialog,
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsLineItem,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QToolBar,
    QVBoxLayout,
    QWidget,
)


HANDLE_RADIUS = 7.0
HANDLE_HOVER_RADIUS = 11.0
MID_RADIUS = 6.0
MID_HOVER_RADIUS = 10.0
DEFAULT_EXPORT_SCALE = 12
DEFAULT_EXPORT_DPI = 1200


@dataclass
class StitchSegment:
    """Editable straight or cubic Bézier baseline used to regenerate stitch art."""

    start: QPointF
    end: QPointF
    color: QColor = field(default_factory=lambda: QColor("#202020"))
    weight: float = 1.4
    break_before: bool = False
    kind: str = "line"
    ctrl1: QPointF | None = None
    ctrl2: QPointF | None = None

    def __post_init__(self) -> None:
        self.ensure_controls()

    def ensure_controls(self) -> None:
        if self.ctrl1 is None:
            self.ctrl1 = interpolate_points(self.start, self.end, 1 / 3)
        if self.ctrl2 is None:
            self.ctrl2 = interpolate_points(self.start, self.end, 2 / 3)

    def midpoint(self) -> QPointF:
        if self.kind == "bezier":
            return self.point_at(0.5)
        return QPointF((self.start.x() + self.end.x()) / 2, (self.start.y() + self.end.y()) / 2)

    def point_at(self, t: float) -> QPointF:
        if self.kind != "bezier":
            return QPointF(
                self.start.x() + (self.end.x() - self.start.x()) * t,
                self.start.y() + (self.end.y() - self.start.y()) * t,
            )
        self.ensure_controls()
        u = 1 - t
        return QPointF(
            u**3 * self.start.x() + 3 * u**2 * t * self.ctrl1.x() + 3 * u * t**2 * self.ctrl2.x() + t**3 * self.end.x(),
            u**3 * self.start.y() + 3 * u**2 * t * self.ctrl1.y() + 3 * u * t**2 * self.ctrl2.y() + t**3 * self.end.y(),
        )

    def tangent_at(self, t: float) -> QPointF:
        if self.kind != "bezier":
            vector = self.end - self.start
        else:
            self.ensure_controls()
            u = 1 - t
            vector = QPointF(
                3 * u**2 * (self.ctrl1.x() - self.start.x())
                + 6 * u * t * (self.ctrl2.x() - self.ctrl1.x())
                + 3 * t**2 * (self.end.x() - self.ctrl2.x()),
                3 * u**2 * (self.ctrl1.y() - self.start.y())
                + 6 * u * t * (self.ctrl2.y() - self.ctrl1.y())
                + 3 * t**2 * (self.end.y() - self.ctrl2.y()),
            )
        length = math.hypot(vector.x(), vector.y()) or 1
        return QPointF(vector.x() / length, vector.y() / length)

    def normal_at(self, t: float) -> QPointF:
        tangent = self.tangent_at(t)
        return QPointF(-tangent.y(), tangent.x())

    def division_points(self, divisions: int) -> list[QPointF]:
        if divisions <= 0:
            return [QPointF(self.start), QPointF(self.end)]
        if self.kind != "bezier":
            return [self.point_at(index / divisions) for index in range(divisions + 1)]
        samples = self._arc_length_samples()
        total_length = samples[-1][1]
        if total_length <= 0:
            return [QPointF(self.start) for _ in range(divisions + 1)]
        points: list[QPointF] = []
        cursor = 1
        for index in range(divisions + 1):
            target = total_length * index / divisions
            while cursor < len(samples) - 1 and samples[cursor][1] < target:
                cursor += 1
            previous_point, previous_distance, previous_t = samples[cursor - 1]
            next_point, next_distance, next_t = samples[cursor]
            span = next_distance - previous_distance
            local = 0 if span <= 0 else (target - previous_distance) / span
            t = previous_t + (next_t - previous_t) * local
            points.append(self.point_at(t))
        return points

    def _arc_length_samples(self, sample_count: int = 500) -> list[tuple[QPointF, float, float]]:
        points: list[tuple[QPointF, float, float]] = []
        total = 0.0
        previous = self.point_at(0)
        points.append((previous, total, 0.0))
        for index in range(1, sample_count + 1):
            t = index / sample_count
            current = self.point_at(t)
            total += distance(previous, current)
            points.append((current, total, t))
            previous = current
        return points

    def translate(self, delta: QPointF) -> None:
        self.start += delta
        self.end += delta
        self.ensure_controls()
        self.ctrl1 += delta
        self.ctrl2 += delta

    def rotate(self, angle_delta: float, pivot: QPointF) -> None:
        self.start = rotate_point(self.start, pivot, angle_delta)
        self.end = rotate_point(self.end, pivot, angle_delta)
        self.ensure_controls()
        self.ctrl1 = rotate_point(self.ctrl1, pivot, angle_delta)
        self.ctrl2 = rotate_point(self.ctrl2, pivot, angle_delta)

    def to_bezier(self) -> None:
        self.kind = "bezier"
        self.ctrl1 = interpolate_points(self.start, self.end, 1 / 3) + QPointF(0, -90)
        self.ctrl2 = interpolate_points(self.start, self.end, 2 / 3) + QPointF(0, 90)

    def curve_handle_position(self) -> QPointF:
        normal = self.normal_at(0.5)
        return self.point_at(0.5) + QPointF(normal.x() * 45, normal.y() * 45)

    def bend_through(self, target_midpoint: QPointF) -> None:
        """Turn the baseline into a cubic curve passing through target_midpoint at t=.5."""

        self.kind = "bezier"
        shared_control = QPointF(
            (4 * target_midpoint.x()) / 3 - (self.start.x() + self.end.x()) / 6,
            (4 * target_midpoint.y()) / 3 - (self.start.y() + self.end.y()) / 6,
        )
        self.ctrl1 = shared_control
        self.ctrl2 = shared_control

    def path(self) -> QPainterPath:
        path = QPainterPath(self.start)
        if self.kind == "bezier":
            self.ensure_controls()
            path.cubicTo(self.ctrl1, self.ctrl2, self.end)
        else:
            path.lineTo(self.end)
        return path


class HandleItem(QGraphicsEllipseItem):
    """Endpoint or transform handle with hover enlargement and drag behavior."""

    def __init__(self, canvas: "StitchCanvas", segment_index: int, role: str, color: QColor):
        super().__init__()
        self.canvas = canvas
        self.segment_index = segment_index
        self.role = role
        self.base_color = color
        self.setAcceptHoverEvents(True)
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsScenePositionChanges, True)
        self._drag_start_scene: QPointF | None = None
        self._drag_start_angle = 0.0
        self._last_angle = 0.0
        self._moved = False
        self._set_radius(HANDLE_RADIUS if role != "mid" else MID_RADIUS)
        self.setBrush(color)
        self.setPen(QPen(Qt.GlobalColor.white, 1.5))
        self.setZValue(100)

    def _set_radius(self, radius: float) -> None:
        self.setRect(-radius, -radius, radius * 2, radius * 2)

    def hoverEnterEvent(self, event):  # noqa: N802 - Qt method name
        self._set_radius(HANDLE_HOVER_RADIUS if self.role != "mid" else MID_HOVER_RADIUS)
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):  # noqa: N802 - Qt method name
        self._set_radius(HANDLE_RADIUS if self.role != "mid" else MID_RADIUS)
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event):  # noqa: N802 - Qt method name
        self._drag_start_scene = event.scenePos()
        self._moved = False
        self.canvas.selected_index = self.segment_index
        if self.role == "mid":
            pivot = self.canvas.segments[self.segment_index].midpoint()
            self._drag_start_angle = angle_between(pivot, event.scenePos())
            self._last_angle = self._drag_start_angle
        self._set_radius(HANDLE_HOVER_RADIUS if self.role != "mid" else MID_HOVER_RADIUS)
        event.accept()

    def mouseMoveEvent(self, event):  # noqa: N802 - Qt method name
        if self.segment_index >= len(self.canvas.segments):
            return
        segment = self.canvas.segments[self.segment_index]
        if self._drag_start_scene is not None and distance(self._drag_start_scene, event.scenePos()) > 2:
            self._moved = True
        proposed = event.scenePos()
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier and self.role in {"start", "end"}:
            anchor = segment.end if self.role == "start" else segment.start
            proposed = lock_to_45_degrees(anchor, proposed)
        if self.role == "start":
            segment.start = proposed
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self.canvas.auto_smooth_at(self.segment_index, "start")
        elif self.role == "end":
            segment.end = proposed
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self.canvas.auto_smooth_at(self.segment_index, "end")
        elif self.role == "ctrl1":
            segment.ensure_controls()
            segment.ctrl1 = proposed
            if event.modifiers() & Qt.KeyboardModifier.AltModifier:
                segment.ctrl2 = segment.end + (segment.start - proposed)
        elif self.role == "ctrl2":
            segment.ensure_controls()
            segment.ctrl2 = proposed
            if event.modifiers() & Qt.KeyboardModifier.AltModifier:
                segment.ctrl1 = segment.start + (segment.end - proposed)
        elif self.role == "curve":
            normal = segment.normal_at(0.5)
            target_midpoint = proposed - QPointF(normal.x() * 45, normal.y() * 45)
            segment.bend_through(target_midpoint)
        elif self.role == "mid" and (self.canvas.transform_mode or "move") == "move" and self._drag_start_scene is not None:
            delta = event.scenePos() - self._drag_start_scene
            segment.translate(delta)
            self._drag_start_scene = event.scenePos()
        elif self.role == "mid" and self.canvas.transform_mode == "rotate":
            pivot = segment.midpoint()
            current_angle = angle_between(pivot, event.scenePos())
            segment.rotate(current_angle - self._last_angle, pivot)
            self._last_angle = current_angle
        self.canvas.refresh_geometry_only()
        event.accept()

    def mouseReleaseEvent(self, event):  # noqa: N802 - Qt method name
        self._set_radius(HANDLE_RADIUS if self.role != "mid" else MID_RADIUS)
        if self.role == "mid" and not self._moved:
            self._show_transform_menu(event.screenPos())
        self.canvas.refresh()
        event.accept()

    def _show_transform_menu(self, screen_position) -> None:
        menu = QMenu()
        move_action = menu.addAction("Move line")
        rotate_action = menu.addAction("Rotate line")
        chosen = menu.exec(screen_position)
        if chosen == rotate_action:
            self.canvas.transform_mode = "rotate"
            self.canvas.statusChanged.emit("Rotate mode selected. Drag the blue handle around the line center.")
        elif chosen == move_action:
            self.canvas.transform_mode = "move"
            self.canvas.statusChanged.emit("Move mode selected. Drag the blue handle to move the whole line.")


class StitchCanvas(QGraphicsView):
    """Graphics view that owns editable segments and generated stitch geometry."""

    statusChanged = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.scene = QGraphicsScene(self)
        self.setScene(self.scene)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.BoundingRectViewportUpdate)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.segments: list[StitchSegment] = []
        self.divisions = 15
        self.line_color = QColor("#111111")
        self.line_weight = 1.4
        self.stitch_opacity = 190
        self.selected_index: int | None = None
        self.transform_mode: str | None = "move"
        self.background_item: QGraphicsPixmapItem | None = None
        self.show_grid = True
        self.snap_to_grid = False
        self.grid_size = 25
        self.construction_mode = True
        self.mapping_mode = "Forward"
        self.mapping_offset = 0
        self.multi_stitch_families = False
        self.curvature_coloring = False
        self.mirror_count = 1
        self.relaxation_strength = 0.0
        self.node_graph_mode = False
        self._drawing = False
        self._draft_start: QPointF | None = None
        self._draft_item: QGraphicsLineItem | None = None
        self._pan_start = QPointF()
        self._panning = False
        self._space_pressed = False
        self._refresh_pending = False
        self.setSceneRect(-2000, -2000, 4000, 4000)
        self.reset_to_starter_line()

    def add_background(self, path: str) -> None:
        pixmap = QPixmap(path)
        if pixmap.isNull():
            raise ValueError("The selected image could not be loaded.")
        if self.background_item:
            self.scene.removeItem(self.background_item)
        self.background_item = QGraphicsPixmapItem(pixmap)
        self.background_item.setOpacity(0.45)
        self.background_item.setZValue(-200)
        self.scene.addItem(self.background_item)
        self.fitInView(self.background_item, Qt.AspectRatioMode.KeepAspectRatio)
        self.refresh()

    def select_segment(self, index: int) -> None:
        self.selected_index = index
        self.request_refresh()

    def reset_to_starter_line(self) -> None:
        """Create a visible editable line so the canvas never starts empty."""

        self.segments = [
            StitchSegment(
                QPointF(-180, 0),
                QPointF(180, 0),
                QColor(self.line_color),
                self.line_weight,
            )
        ]
        self.selected_index = 0
        self.transform_mode = "move"
        self._drawing = False
        self._draft_start = None
        self._draft_item = None
        self.refresh()
        self.statusChanged.emit("Starter line ready. Drag the red/green handles or click Next connected line.")

    def start_new_connected_segment(self) -> None:
        if not self.segments:
            self.reset_to_starter_line()
            return
        last = self.segments[-1]
        direction = last.end - last.start
        if manhattan_length(direction) < 1:
            direction = QPointF(160, 0)
        new_end = last.end + direction
        self.segments.append(StitchSegment(QPointF(last.end), new_end, QColor(self.line_color), self.line_weight))
        self.selected_index = len(self.segments) - 1
        self.refresh()
        self.statusChanged.emit("New connected segment added. Drag the green handle to shape it.")

    def clear_art(self) -> None:
        self.reset_to_starter_line()

    def set_divisions(self, value: int) -> None:
        self.divisions = max(1, value)
        self.refresh()

    def set_line_weight(self, value: int) -> None:
        self.line_weight = value / 10
        for segment in self.segments:
            segment.weight = self.line_weight
        self.refresh()

    def set_line_color(self, color: QColor) -> None:
        if not color.isValid():
            return
        self.line_color = color
        for segment in self.segments:
            segment.color = QColor(color)
        self.refresh()

    def convert_selected_to_bezier(self) -> None:
        if self.selected_index is None or self.selected_index >= len(self.segments):
            return
        self.segments[self.selected_index].to_bezier()
        self.refresh()
        self.statusChanged.emit("Selected baseline is now a cubic Bézier with purple/orange control handles.")

    def create_text_baselines(self, text: str) -> None:
        """Convert typed text into outline baselines while keeping characters/contours separate."""

        text = text.strip()
        if not text:
            self.statusChanged.emit("Type a letter or word first.")
            return
        font = QFont("Arial", 260)
        font.setBold(True)
        path = QPainterPath()
        path.addText(0, 0, font, text[:12])
        bounds = path.boundingRect()
        if bounds.isEmpty():
            self.statusChanged.emit("Could not create baselines from that text.")
            return
        center_offset = QPointF(-bounds.center().x(), -bounds.center().y())
        polygons = path.toSubpathPolygons()
        segments: list[StitchSegment] = []
        min_step = 10.0
        for polygon in polygons:
            if len(polygon) < 2:
                continue
            simplified: list[QPointF] = []
            last: QPointF | None = None
            for raw_point in polygon:
                point = QPointF(raw_point) + center_offset
                if last is None or distance(last, point) >= min_step:
                    simplified.append(point)
                    last = point
            if len(simplified) > 2 and distance(simplified[0], simplified[-1]) > min_step:
                simplified.append(simplified[0])
            chain: list[StitchSegment] = []
            for start, end in zip(simplified, simplified[1:]):
                if distance(start, end) > 1:
                    chain.append(StitchSegment(QPointF(start), QPointF(end), QColor(self.line_color), self.line_weight))
            if not chain:
                continue
            chain[0].break_before = bool(segments)
            segments.extend(chain)
        if not segments:
            self.statusChanged.emit("No usable text outline segments were generated.")
            return
        self.segments = segments
        self.selected_index = 0
        self.transform_mode = "move"
        self.refresh()
        self.fitInView(self.scene.itemsBoundingRect().adjusted(-80, -80, 80, 80), Qt.AspectRatioMode.KeepAspectRatio)
        self.statusChanged.emit(f"Created {len(segments)} separated outline baselines from text: {text[:12]}")

    def auto_smooth_at(self, index: int, endpoint: str) -> None:
        if index < 0 or index >= len(self.segments):
            return
        segment = self.segments[index]
        segment.ensure_controls()
        if endpoint == "start" and index > 0:
            previous = self.segments[index - 1]
            previous.ensure_controls()
            tangent = previous.end - previous.ctrl2
            segment.ctrl1 = segment.start + tangent
        elif endpoint == "end" and index + 1 < len(self.segments):
            next_segment = self.segments[index + 1]
            next_segment.ensure_controls()
            tangent = segment.end - segment.ctrl2
            next_segment.ctrl1 = next_segment.start + tangent

    def request_refresh(self) -> None:
        """Coalesce redraws so active mouse events do not delete their own handles."""

        if self._refresh_pending:
            return
        self._refresh_pending = True
        QTimer.singleShot(0, self._perform_queued_refresh)

    def _perform_queued_refresh(self) -> None:
        self._refresh_pending = False
        self.refresh()

    def refresh(self) -> None:
        self._remove_generated_items(keep_handles=False)
        self._draw_stitches()
        self._draw_segments_and_handles(draw_handles=True)
        self.viewport().update()

    def refresh_geometry_only(self) -> None:
        """Redraw guides/stitches during a drag without deleting active handles."""

        self._remove_generated_items(keep_handles=True)
        self._draw_stitches()
        self._draw_segments_and_handles(draw_handles=False)
        self._sync_handle_positions()
        self.viewport().update()

    def _remove_generated_items(self, keep_handles: bool) -> None:
        for item in list(self.scene.items()):
            if item is self.background_item:
                continue
            if keep_handles and isinstance(item, HandleItem):
                continue
            self.scene.removeItem(item)

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:  # noqa: N802 - Qt method name
        super().drawBackground(painter, rect)
        if not self.show_grid:
            return
        painter.save()
        painter.setPen(QPen(QColor(230, 230, 230, 90), 0))
        left = math.floor(rect.left() / self.grid_size) * self.grid_size
        top = math.floor(rect.top() / self.grid_size) * self.grid_size
        x = left
        while x <= rect.right():
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            x += self.grid_size
        y = top
        while y <= rect.bottom():
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            y += self.grid_size
        painter.restore()

    def _draw_stitches(self) -> None:
        if len(self.segments) < 2:
            return
        pairs = [(index, index + 1) for index in range(len(self.segments) - 1) if not self.segments[index + 1].break_before]
        if self.node_graph_mode and len(self.segments) > 2:
            pairs.append((0, len(self.segments) - 1))
        for first_index, second_index in pairs:
            self._draw_stitch_family(self.segments[first_index], self.segments[second_index], 0, 1.0)
            if self.multi_stitch_families:
                self._draw_stitch_family(self.segments[first_index], self.segments[second_index], self.divisions // 3, 0.45)
                self._draw_stitch_family(self.segments[first_index], self.segments[second_index], -self.divisions // 3, 0.45)

    def _draw_stitch_family(self, previous: StitchSegment, current: StitchSegment, offset: int, opacity_scale: float) -> None:
        a_points = previous.division_points(self.divisions)
        b_points = current.division_points(self.divisions)
        for index, point in enumerate(a_points):
            mapped = self._mapped_index(index, len(b_points), offset + self.mapping_offset)
            target = b_points[mapped]
            if self.relaxation_strength:
                target = QPointF(
                    target.x(),
                    target.y() + math.sin(index / max(1, self.divisions) * math.tau) * self.relaxation_strength,
                )
            color = QColor(current.color)
            color.setAlpha(max(1, min(255, int(self.stitch_opacity * opacity_scale))))
            if self.curvature_coloring:
                hue = int((angle_between(point, target) / math.tau * 360 + 360) % 360)
                color = QColor.fromHsv(hue, 210, 230, color.alpha())
            pen = QPen(color, current.weight)
            self._add_mirrored_stitch(point, target, pen)

    def _mapped_index(self, index: int, count: int, offset: int) -> int:
        last = count - 1
        if self.mapping_mode == "Reverse":
            mapped = last - index
        elif self.mapping_mode == "Spiral offset":
            mapped = index + offset
        elif self.mapping_mode == "Wave":
            mapped = index + round(math.sin(index / max(1, last) * math.tau) * max(1, last // 6)) + offset
        else:
            mapped = index + offset
        return max(0, min(last, mapped)) if self.mapping_mode != "Spiral offset" else mapped % count

    def _add_mirrored_stitch(self, start: QPointF, end: QPointF, pen: QPen) -> None:
        count = max(1, self.mirror_count)
        for clone in range(count):
            angle = math.tau * clone / count
            rotated_start = rotate_point(start, QPointF(0, 0), angle)
            rotated_end = rotate_point(end, QPointF(0, 0), angle)
            item = self.scene.addLine(rotated_start.x(), rotated_start.y(), rotated_end.x(), rotated_end.y(), pen)
            item.setZValue(10)

    def _draw_segments_and_handles(self, draw_handles: bool) -> None:
        for index, segment in enumerate(self.segments):
            is_selected = index == self.selected_index
            guide_pen = QPen(QColor("#555555") if is_selected else QColor(80, 80, 80, 130), 2 if is_selected else 1)
            guide_pen.setStyle(Qt.PenStyle.DashLine)
            self.scene.addPath(segment.path(), guide_pen).setZValue(40)
            if self.construction_mode and segment.kind == "bezier":
                segment.ensure_controls()
                control_pen = QPen(QColor(120, 90, 180, 140), 1, Qt.PenStyle.DotLine)
                self.scene.addLine(segment.start.x(), segment.start.y(), segment.ctrl1.x(), segment.ctrl1.y(), control_pen).setZValue(38)
                self.scene.addLine(segment.end.x(), segment.end.y(), segment.ctrl2.x(), segment.ctrl2.y(), control_pen).setZValue(38)
                self._draw_curve_vectors(segment)
            if len(self.segments) == 1 or is_selected or index == len(self.segments) - 1:
                self._draw_notches(segment, show_labels=True)
            if draw_handles:
                self._add_handle(index, "start", QColor("#e53935"), segment.start)
                self._add_handle(index, "end", QColor("#43a047"), segment.end)
                self._add_handle(index, "mid", QColor("#1e88e5"), segment.midpoint())
                self._add_handle(index, "curve", QColor("#fdd835"), segment.curve_handle_position())
                if self.construction_mode and segment.kind == "bezier":
                    segment.ensure_controls()
                    self._add_handle(index, "ctrl1", QColor("#8e24aa"), segment.ctrl1)
                    self._add_handle(index, "ctrl2", QColor("#fb8c00"), segment.ctrl2)

    def _draw_curve_vectors(self, segment: StitchSegment) -> None:
        for t in (0.25, 0.5, 0.75):
            point = segment.point_at(t)
            tangent = segment.tangent_at(t)
            normal = segment.normal_at(t)
            tangent_end = point + QPointF(tangent.x() * 24, tangent.y() * 24)
            normal_end = point + QPointF(normal.x() * 18, normal.y() * 18)
            self.scene.addLine(point.x(), point.y(), tangent_end.x(), tangent_end.y(), QPen(QColor(30, 144, 255, 130), 1)).setZValue(39)
            self.scene.addLine(point.x(), point.y(), normal_end.x(), normal_end.y(), QPen(QColor(255, 64, 129, 120), 1)).setZValue(39)

    def _sync_handle_positions(self) -> None:
        for item in self.scene.items():
            if not isinstance(item, HandleItem) or item.segment_index >= len(self.segments):
                continue
            segment = self.segments[item.segment_index]
            if item.role == "start":
                item.setPos(segment.start)
            elif item.role == "end":
                item.setPos(segment.end)
            elif item.role == "mid":
                item.setPos(segment.midpoint())
            elif item.role == "curve":
                item.setPos(segment.curve_handle_position())
            elif item.role == "ctrl1":
                segment.ensure_controls()
                item.setPos(segment.ctrl1)
            elif item.role == "ctrl2":
                segment.ensure_controls()
                item.setPos(segment.ctrl2)

    def _draw_notches(self, segment: StitchSegment, show_labels: bool) -> None:
        points = segment.division_points(self.divisions)
        for number, point in enumerate(points, start=1):
            notch = self.scene.addEllipse(point.x() - 2.2, point.y() - 2.2, 4.4, 4.4)
            notch.setBrush(QColor(110, 110, 110, 105))
            notch.setPen(QPen(Qt.PenStyle.NoPen))
            notch.setZValue(50)
            if show_labels and number in {1, len(points)}:
                label = QGraphicsSimpleTextItem(str(number))
                label.setBrush(QColor(75, 75, 75, 170))
                label.setPos(point + QPointF(5, 5))
                label.setZValue(51)
                self.scene.addItem(label)

    def _add_handle(self, index: int, role: str, color: QColor, position: QPointF) -> None:
        handle = HandleItem(self, index, role, color)
        handle.setPos(position)
        self.scene.addItem(handle)

    def mousePressEvent(self, event):  # noqa: N802 - Qt method name
        self.setFocus()
        if event.button() == Qt.MouseButton.MiddleButton or (event.button() == Qt.MouseButton.LeftButton and self._space_pressed):
            self._panning = True
            self._pan_start = event.pos()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        item = self.itemAt(event.pos())
        if not isinstance(item, HandleItem) and event.button() == Qt.MouseButton.LeftButton:
            self._drawing = True
            self._draft_start = self._snap(self.mapToScene(event.pos()))
            self._draft_item = self.scene.addLine(
                self._draft_start.x(), self._draft_start.y(), self._draft_start.x(), self._draft_start.y(),
                QPen(QColor(40, 40, 40, 150), 1.5, Qt.PenStyle.DashLine),
            )
            self._draft_item.setZValue(70)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802 - Qt method name
        if self._panning:
            delta = event.pos() - self._pan_start
            self._pan_start = event.pos()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            event.accept()
            return
        if self._drawing and self._draft_item and self._draft_start is not None:
            end = self._snap(self.mapToScene(event.pos()))
            self._draft_item.setLine(self._draft_start.x(), self._draft_start.y(), end.x(), end.y())
            event.accept()
            return
        position = self.mapToScene(event.pos())
        self.statusChanged.emit(f"x={position.x():.0f}, y={position.y():.0f}")
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802 - Qt method name
        if self._drawing and self._draft_start is not None:
            end = self._snap(self.mapToScene(event.pos()))
            if self._draft_item:
                self.scene.removeItem(self._draft_item)
            self._draft_item = None
            self._drawing = False
            if distance(self._draft_start, end) > 8:
                self.segments.append(StitchSegment(QPointF(self._draft_start), QPointF(end), QColor(self.line_color), self.line_weight))
                self.selected_index = len(self.segments) - 1
            self.refresh()
            event.accept()
            return
        if self._panning:
            self._panning = False
            self.unsetCursor()
            event.accept()
            return
        self.unsetCursor()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):  # noqa: N802 - Qt method name
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_pressed = True
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):  # noqa: N802 - Qt method name
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_pressed = False
            if not self._panning:
                self.unsetCursor()
            event.accept()
            return
        super().keyReleaseEvent(event)

    def wheelEvent(self, event):  # noqa: N802 - Qt method name
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        self.scale(factor, factor)

    def _snap(self, point: QPointF) -> QPointF:
        if not self.snap_to_grid:
            return point
        return QPointF(round(point.x() / self.grid_size) * self.grid_size, round(point.y() / self.grid_size) * self.grid_size)

    def collect_line_art_strokes(self) -> list[tuple[QPointF, QPointF, QColor, float]]:
        """Return only the final stitch strokes: no grid, handles, guides, or background."""

        strokes: list[tuple[QPointF, QPointF, QColor, float]] = []
        if len(self.segments) >= 2:
            pairs = [(index, index + 1) for index in range(len(self.segments) - 1) if not self.segments[index + 1].break_before]
            if self.node_graph_mode and len(self.segments) > 2:
                pairs.append((0, len(self.segments) - 1))
            for first_index, second_index in pairs:
                strokes.extend(self._collect_stitch_family(self.segments[first_index], self.segments[second_index], 0, 1.0))
                if self.multi_stitch_families:
                    strokes.extend(
                        self._collect_stitch_family(
                            self.segments[first_index], self.segments[second_index], self.divisions // 3, 0.45
                        )
                    )
                    strokes.extend(
                        self._collect_stitch_family(
                            self.segments[first_index], self.segments[second_index], -self.divisions // 3, 0.45
                        )
                    )
        if not strokes:
            for segment in self.segments:
                points = segment.division_points(max(12, self.divisions))
                for start, end in zip(points, points[1:]):
                    strokes.append((start, end, QColor(segment.color), segment.weight))
        return strokes

    def _collect_stitch_family(
        self, previous: StitchSegment, current: StitchSegment, offset: int, opacity_scale: float
    ) -> list[tuple[QPointF, QPointF, QColor, float]]:
        strokes: list[tuple[QPointF, QPointF, QColor, float]] = []
        a_points = previous.division_points(self.divisions)
        b_points = current.division_points(self.divisions)
        for index, point in enumerate(a_points):
            mapped = self._mapped_index(index, len(b_points), offset + self.mapping_offset)
            target = b_points[mapped]
            if self.relaxation_strength:
                target = QPointF(
                    target.x(),
                    target.y() + math.sin(index / max(1, self.divisions) * math.tau) * self.relaxation_strength,
                )
            color = QColor(current.color)
            color.setAlpha(max(1, min(255, int(self.stitch_opacity * opacity_scale))))
            if self.curvature_coloring:
                hue = int((angle_between(point, target) / math.tau * 360 + 360) % 360)
                color = QColor.fromHsv(hue, 210, 230, color.alpha())
            count = max(1, self.mirror_count)
            for clone in range(count):
                angle = math.tau * clone / count
                strokes.append(
                    (
                        rotate_point(point, QPointF(0, 0), angle),
                        rotate_point(target, QPointF(0, 0), angle),
                        QColor(color),
                        current.weight,
                    )
                )
        return strokes

    def line_art_bounds(self, strokes: list[tuple[QPointF, QPointF, QColor, float]]) -> QRectF:
        if not strokes:
            return QRectF(-100, -100, 200, 200)
        min_x = min(min(start.x(), end.x()) - weight for start, end, _color, weight in strokes)
        min_y = min(min(start.y(), end.y()) - weight for start, end, _color, weight in strokes)
        max_x = max(max(start.x(), end.x()) + weight for start, end, _color, weight in strokes)
        max_y = max(max(start.y(), end.y()) + weight for start, end, _color, weight in strokes)
        return QRectF(QPointF(min_x, min_y), QPointF(max_x, max_y)).adjusted(-30, -30, 30, 30)

    def render_to_image(self, include_guides: bool = False, include_background: bool = False, scale: int = DEFAULT_EXPORT_SCALE, dpi: int = DEFAULT_EXPORT_DPI) -> QImage:
        if include_guides or include_background:
            return self._render_scene_to_image(include_guides=include_guides, include_background=include_background, scale=scale, dpi=dpi)
        strokes = self.collect_line_art_strokes()
        rect = self.line_art_bounds(strokes)
        scale = max(1, scale)
        image = QImage(
            max(1, math.ceil(rect.width() * scale)),
            max(1, math.ceil(rect.height() * scale)),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.scale(scale, scale)
        painter.translate(-rect.left(), -rect.top())
        for start, end, color, weight in strokes:
            pen = QPen(color, weight, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawLine(start, end)
        painter.end()
        return finalized_export_image(image, dpi)

    def _render_scene_to_image(self, include_guides: bool, include_background: bool, scale: int, dpi: int) -> QImage:
        guide_states = {item: item.isVisible() for item in self.scene.items()}
        if not include_guides:
            for item in self.scene.items():
                if item.zValue() >= 38:
                    item.setVisible(False)
        if not include_background and self.background_item is not None:
            self.background_item.setVisible(False)
        rect = self.scene.itemsBoundingRect().adjusted(-40, -40, 40, 40)
        scale = max(1, scale)
        image = QImage(max(1, math.ceil(rect.width() * scale)), max(1, math.ceil(rect.height() * scale)), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.scene.render(painter, QRectF(image.rect()), rect)
        painter.end()
        for item, state in guide_states.items():
            item.setVisible(state)
        return finalized_export_image(image, dpi)


class MainWindow(QMainWindow):
    """Main application window and controls."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("LineArt Curve Stitch Studio")
        self.resize(1280, 840)
        self.canvas = StitchCanvas()
        self.status_label = QLabel("Starter line ready. Drag the handles or click Next connected line.")
        self.canvas.statusChanged.connect(self.status_label.setText)
        self.setCentralWidget(self._build_layout())
        self._build_toolbar()

    def _build_layout(self) -> QWidget:
        root = QWidget()
        layout = QHBoxLayout(root)
        layout.addWidget(self.canvas, stretch=1)
        side = QVBoxLayout()
        side.addWidget(QLabel("Divisions"))
        self.division_slider = QSlider(Qt.Orientation.Horizontal)
        self.division_slider.setRange(2, 160)
        self.division_slider.setValue(self.canvas.divisions)
        self.division_spin = QSpinBox()
        self.division_spin.setRange(2, 160)
        self.division_spin.setValue(self.canvas.divisions)
        self.division_slider.valueChanged.connect(self.division_spin.setValue)
        self.division_spin.valueChanged.connect(self.division_slider.setValue)
        self.division_slider.valueChanged.connect(self.canvas.set_divisions)
        side.addWidget(self.division_slider)
        side.addWidget(self.division_spin)
        side.addWidget(QLabel("Line weight"))
        self.weight_slider = QSlider(Qt.Orientation.Horizontal)
        self.weight_slider.setRange(2, 80)
        self.weight_slider.setValue(14)
        self.weight_slider.valueChanged.connect(self.canvas.set_line_weight)
        side.addWidget(self.weight_slider)
        color_button = QPushButton("Pick line color")
        color_button.clicked.connect(self.pick_color)
        side.addWidget(color_button)
        move_mode_button = QPushButton("Blue handle: Move mode")
        move_mode_button.clicked.connect(self.set_move_mode)
        side.addWidget(move_mode_button)
        rotate_mode_button = QPushButton("Blue handle: Rotate mode")
        rotate_mode_button.clicked.connect(self.set_rotate_mode)
        side.addWidget(rotate_mode_button)
        bezier_button = QPushButton("Convert selected to Bézier")
        bezier_button.clicked.connect(self.canvas.convert_selected_to_bezier)
        side.addWidget(bezier_button)
        side.addWidget(QLabel("Alphabet / text baseline"))
        self.text_input = QLineEdit()
        self.text_input.setPlaceholderText("Type A, B, C... or a word")
        side.addWidget(self.text_input)
        text_button = QPushButton("Make text baseline")
        text_button.clicked.connect(self.make_text_baseline)
        side.addWidget(text_button)
        side.addWidget(QLabel("Mapping"))
        self.mapping_combo = QComboBox()
        self.mapping_combo.addItems(["Forward", "Reverse", "Spiral offset", "Wave"])
        self.mapping_combo.currentTextChanged.connect(self.set_mapping_mode)
        side.addWidget(self.mapping_combo)
        side.addWidget(QLabel("Mapping offset"))
        self.offset_slider = QSlider(Qt.Orientation.Horizontal)
        self.offset_slider.setRange(-80, 80)
        self.offset_slider.valueChanged.connect(self.set_mapping_offset)
        side.addWidget(self.offset_slider)
        self.construction_toggle = QCheckBox("Construction mode: handles/tangents/normals")
        self.construction_toggle.setChecked(True)
        self.construction_toggle.toggled.connect(self.set_construction_mode)
        side.addWidget(self.construction_toggle)
        self.multi_toggle = QCheckBox("Multi-stitch families")
        self.multi_toggle.toggled.connect(self.set_multi_stitch)
        side.addWidget(self.multi_toggle)
        self.color_toggle = QCheckBox("Curvature/angle-aware coloring")
        self.color_toggle.toggled.connect(self.set_curvature_coloring)
        side.addWidget(self.color_toggle)
        self.node_toggle = QCheckBox("Node graph extra connection")
        self.node_toggle.toggled.connect(self.set_node_graph_mode)
        side.addWidget(self.node_toggle)
        side.addWidget(QLabel("Radial mirror clones"))
        self.mirror_slider = QSlider(Qt.Orientation.Horizontal)
        self.mirror_slider.setRange(1, 12)
        self.mirror_slider.setValue(1)
        self.mirror_slider.valueChanged.connect(self.set_mirror_count)
        side.addWidget(self.mirror_slider)
        side.addWidget(QLabel("Line relaxation"))
        self.relax_slider = QSlider(Qt.Orientation.Horizontal)
        self.relax_slider.setRange(0, 60)
        self.relax_slider.valueChanged.connect(self.set_relaxation)
        side.addWidget(self.relax_slider)
        side.addWidget(QLabel("Export scale multiplier"))
        self.export_scale_spin = QSpinBox()
        self.export_scale_spin.setRange(1, 32)
        self.export_scale_spin.setValue(DEFAULT_EXPORT_SCALE)
        side.addWidget(self.export_scale_spin)
        side.addWidget(QLabel("Export DPI"))
        self.export_dpi_spin = QSpinBox()
        self.export_dpi_spin.setRange(72, 2400)
        self.export_dpi_spin.setSingleStep(100)
        self.export_dpi_spin.setValue(DEFAULT_EXPORT_DPI)
        side.addWidget(self.export_dpi_spin)
        next_button = QPushButton("Next connected line")
        next_button.clicked.connect(self.canvas.start_new_connected_segment)
        side.addWidget(next_button)
        bg_button = QPushButton("Upload background image")
        bg_button.clicked.connect(self.load_background)
        side.addWidget(bg_button)
        export_png = QPushButton("Export high-quality PNG")
        export_png.clicked.connect(self.export_png)
        side.addWidget(export_png)
        export_psd = QPushButton("Export transparent PSD")
        export_psd.clicked.connect(self.export_psd)
        side.addWidget(export_psd)
        export_svg = QPushButton("Export SVG")
        export_svg.clicked.connect(self.export_svg)
        side.addWidget(export_svg)
        export_json = QPushButton("Export JSON project")
        export_json.clicked.connect(self.export_json)
        side.addWidget(export_json)
        clear_button = QPushButton("Clear art")
        clear_button.clicked.connect(self.canvas.clear_art)
        side.addWidget(clear_button)
        side.addStretch(1)
        side.addWidget(QLabel("Tips: a starter line is already on the canvas. Wheel zooms; middle mouse or hold Space then drag pans. Blue handle opens move/rotate."))
        side.addWidget(self.status_label)
        layout.addLayout(side)
        return root

    def _build_toolbar(self) -> None:
        toolbar = QToolBar("Quick tools")
        self.addToolBar(toolbar)
        grid_action = QAction("Grid", self, checkable=True, checked=True)
        grid_action.triggered.connect(self.toggle_grid)
        toolbar.addAction(grid_action)
        snap_action = QAction("Snap", self, checkable=True)
        snap_action.triggered.connect(self.toggle_snap)
        toolbar.addAction(snap_action)
        toolbar.addAction("Fit art", self.fit_art)

    def pick_color(self) -> None:
        color = QColorDialog.getColor(self.canvas.line_color, self, "Choose stitch color")
        self.canvas.set_line_color(color)

    def set_move_mode(self) -> None:
        self.canvas.transform_mode = "move"
        self.status_label.setText("Move mode selected. Drag the blue handle to move the whole line.")

    def set_rotate_mode(self) -> None:
        self.canvas.transform_mode = "rotate"
        self.status_label.setText("Rotate mode selected. Drag the blue handle around the line center.")

    def make_text_baseline(self) -> None:
        self.canvas.create_text_baselines(self.text_input.text())

    def export_scale(self) -> int:
        return self.export_scale_spin.value()

    def export_dpi(self) -> int:
        return self.export_dpi_spin.value()

    def set_mapping_mode(self, mode: str) -> None:
        self.canvas.mapping_mode = mode
        self.canvas.refresh()

    def set_mapping_offset(self, value: int) -> None:
        self.canvas.mapping_offset = value
        self.canvas.refresh()

    def set_construction_mode(self, checked: bool) -> None:
        self.canvas.construction_mode = checked
        self.canvas.refresh()

    def set_multi_stitch(self, checked: bool) -> None:
        self.canvas.multi_stitch_families = checked
        self.canvas.refresh()

    def set_curvature_coloring(self, checked: bool) -> None:
        self.canvas.curvature_coloring = checked
        self.canvas.refresh()

    def set_node_graph_mode(self, checked: bool) -> None:
        self.canvas.node_graph_mode = checked
        self.canvas.refresh()

    def set_mirror_count(self, value: int) -> None:
        self.canvas.mirror_count = value
        self.canvas.refresh()

    def set_relaxation(self, value: int) -> None:
        self.canvas.relaxation_strength = value / 3
        self.canvas.refresh()

    def load_background(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose background image", "", "Images (*.png *.jpg *.jpeg *.bmp *.webp)")
        if not path:
            return
        self.canvas.add_background(path)

    def export_png(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export PNG", "lineart.png", "PNG Image (*.png)")
        if not path:
            return
        image = self.canvas.render_to_image(include_guides=False, include_background=False, scale=self.export_scale(), dpi=self.export_dpi())
        if not image.save(path, "PNG"):
            QMessageBox.critical(self, "Export failed", "Could not save PNG.")

    def export_psd(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export transparent PSD", "lineart-lines.psd", "Photoshop Document (*.psd)")
        if not path:
            return
        image = self.canvas.render_to_image(include_guides=False, include_background=False, scale=self.export_scale(), dpi=self.export_dpi())
        write_flat_psd(Path(path), image)
        QMessageBox.information(self, "PSD exported", "A transparent line-only RGBA PSD was exported successfully.")

    def export_svg(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export SVG", "lineart.svg", "SVG Vector (*.svg)")
        if not path:
            return
        Path(path).write_text(build_svg(self.canvas), encoding="utf-8")

    def export_json(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export JSON project", "lineart-project.json", "JSON Project (*.json)")
        if not path:
            return
        Path(path).write_text(json.dumps(build_project_data(self.canvas), indent=2), encoding="utf-8")

    def toggle_grid(self, checked: bool) -> None:
        self.canvas.show_grid = checked
        self.canvas.viewport().update()

    def toggle_snap(self, checked: bool) -> None:
        self.canvas.snap_to_grid = checked

    def fit_art(self) -> None:
        rect = self.canvas.scene.itemsBoundingRect().adjusted(-80, -80, 80, 80)
        if rect.isValid():
            self.canvas.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)


def interpolate_points(start: QPointF, end: QPointF, t: float) -> QPointF:
    return QPointF(start.x() + (end.x() - start.x()) * t, start.y() + (end.y() - start.y()) * t)


def rotate_point(point: QPointF, pivot: QPointF, angle_delta: float) -> QPointF:
    translated_x = point.x() - pivot.x()
    translated_y = point.y() - pivot.y()
    cos_a = math.cos(angle_delta)
    sin_a = math.sin(angle_delta)
    return QPointF(
        pivot.x() + translated_x * cos_a - translated_y * sin_a,
        pivot.y() + translated_x * sin_a + translated_y * cos_a,
    )


def angle_between(center: QPointF, point: QPointF) -> float:
    return math.atan2(point.y() - center.y(), point.x() - center.x())


def distance(a: QPointF, b: QPointF) -> float:
    return math.hypot(a.x() - b.x(), a.y() - b.y())


def manhattan_length(point: QPointF) -> float:
    return abs(point.x()) + abs(point.y())


def point_to_data(point: QPointF) -> dict[str, float]:
    return {"x": round(point.x(), 3), "y": round(point.y(), 3)}


def build_project_data(canvas: StitchCanvas) -> dict:
    return {
        "version": 1,
        "divisions": canvas.divisions,
        "mapping_mode": canvas.mapping_mode,
        "mapping_offset": canvas.mapping_offset,
        "mirror_count": canvas.mirror_count,
        "multi_stitch_families": canvas.multi_stitch_families,
        "curvature_coloring": canvas.curvature_coloring,
        "relaxation_strength": canvas.relaxation_strength,
        "segments": [
            {
                "kind": segment.kind,
                "break_before": segment.break_before,
                "start": point_to_data(segment.start),
                "end": point_to_data(segment.end),
                "ctrl1": point_to_data(segment.ctrl1) if segment.ctrl1 else None,
                "ctrl2": point_to_data(segment.ctrl2) if segment.ctrl2 else None,
                "color": segment.color.name(QColor.NameFormat.HexArgb),
                "weight": segment.weight,
            }
            for segment in canvas.segments
        ],
    }


def build_svg(canvas: StitchCanvas) -> str:
    rect = canvas.scene.itemsBoundingRect().adjusted(-40, -40, 40, 40)
    min_x, min_y = rect.left(), rect.top()
    lines: list[str] = []
    for index, (previous, current) in enumerate(zip(canvas.segments, canvas.segments[1:])):
        if canvas.segments[index + 1].break_before:
            continue
        a_points = previous.division_points(canvas.divisions)
        b_points = current.division_points(canvas.divisions)
        color = current.color.name(QColor.NameFormat.HexRgb)
        for index, point in enumerate(a_points):
            mapped = canvas._mapped_index(index, len(b_points), canvas.mapping_offset)
            target = b_points[mapped]
            lines.append(
                f'<line x1="{point.x()-min_x:.3f}" y1="{point.y()-min_y:.3f}" '
                f'x2="{target.x()-min_x:.3f}" y2="{target.y()-min_y:.3f}" '
                f'stroke="{color}" stroke-width="{current.weight:.3f}" stroke-linecap="round" />'
            )
    metadata = json.dumps(build_project_data(canvas)).replace("&", "&amp;").replace("<", "&lt;")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{rect.width():.0f}" height="{rect.height():.0f}" '
        f'viewBox="0 0 {rect.width():.3f} {rect.height():.3f}">\n'
        f'<metadata>{metadata}</metadata>\n' + "\n".join(lines) + "\n</svg>\n"
    )


def lock_to_45_degrees(anchor: QPointF, point: QPointF) -> QPointF:
    vector = point - anchor
    length = math.hypot(vector.x(), vector.y())
    if length <= 0:
        return point
    angle = round(math.atan2(vector.y(), vector.x()) / (math.pi / 4)) * (math.pi / 4)
    return QPointF(anchor.x() + math.cos(angle) * length, anchor.y() + math.sin(angle) * length)


def finalized_export_image(image: QImage, dpi: int) -> QImage:
    """Return straight-alpha RGBA output with DPI metadata for clean app imports."""

    finished = image.convertToFormat(QImage.Format.Format_RGBA8888)
    apply_image_dpi(finished, dpi)
    return finished


def apply_image_dpi(image: QImage, dpi: int) -> None:
    dots_per_meter = max(1, round(dpi / 0.0254))
    image.setDotsPerMeterX(dots_per_meter)
    image.setDotsPerMeterY(dots_per_meter)


def image_dpi(image: QImage) -> int:
    dots = image.dotsPerMeterX() or image.dotsPerMeterY()
    return max(72, round(dots * 0.0254)) if dots else 600


def pack_psd_resource(resource_id: int, name: str, data: bytes) -> bytes:
    raw_name = name.encode("ascii", "replace")[:255]
    pascal = bytes([len(raw_name)]) + raw_name
    if len(pascal) % 2:
        pascal += b"\0"
    payload = b"8BIM" + struct.pack(">H", resource_id) + pascal + struct.pack(">I", len(data)) + data
    if len(payload) % 2:
        payload += b"\0"
    return payload


def psd_resolution_resource(dpi: int) -> bytes:
    fixed_dpi = max(1, dpi) << 16
    data = struct.pack(">IHHIHH", fixed_dpi, 1, 1, fixed_dpi, 1, 1)
    return pack_psd_resource(1005, "", data)


def write_flat_psd(path: Path, image: QImage) -> None:
    """Write a dependency-free transparent PSD with the art on a real layer."""

    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    width = rgba.width()
    height = rgba.height()
    ptr = rgba.bits()
    ptr.setsize(rgba.sizeInBytes())
    data = bytes(ptr)
    red, green, blue, alpha = bytearray(), bytearray(), bytearray(), bytearray()
    for offset in range(0, len(data), 4):
        red.append(data[offset])
        green.append(data[offset + 1])
        blue.append(data[offset + 2])
        alpha.append(data[offset + 3])

    def pack_pascal_name(name: str) -> bytes:
        raw = name.encode("ascii", "replace")[:255]
        value = bytes([len(raw)]) + raw
        while len(value) % 4:
            value += b"\0"
        return value

    def channel_image(channel: bytes | bytearray) -> bytes:
        return struct.pack(">H", 0) + bytes(channel)

    layer_channels = [(0, red), (1, green), (2, blue), (-1, alpha)]
    layer_record = bytearray()
    layer_record += struct.pack(">iiii", 0, 0, height, width)
    layer_record += struct.pack(">H", len(layer_channels))
    for channel_id, channel_data in layer_channels:
        layer_record += struct.pack(">hI", channel_id, len(channel_data) + 2)
    layer_record += b"8BIM"
    layer_record += b"norm"
    layer_record += bytes([255, 0, 8, 0])
    extra = struct.pack(">I", 0) + struct.pack(">I", 0) + pack_pascal_name("LineArt lines")
    layer_record += struct.pack(">I", len(extra)) + extra

    layer_pixel_data = bytearray()
    for _channel_id, channel_data in layer_channels:
        layer_pixel_data += channel_image(channel_data)

    layer_info = struct.pack(">h", 1) + layer_record + layer_pixel_data
    if len(layer_info) % 2:
        layer_info += b"\0"
    layer_and_mask = struct.pack(">I", len(layer_info)) + layer_info + struct.pack(">I", 0)
    if len(layer_and_mask) % 2:
        layer_and_mask += b"\0"

    image_resources = psd_resolution_resource(image_dpi(image))

    with path.open("wb") as file:
        file.write(b"8BPS")
        file.write(struct.pack(">H", 1))
        file.write(b"\0" * 6)
        file.write(struct.pack(">HIIHH", 4, height, width, 8, 3))
        file.write(struct.pack(">I", 0))
        file.write(struct.pack(">I", len(image_resources)))
        file.write(image_resources)
        file.write(struct.pack(">I", len(layer_and_mask)))
        file.write(layer_and_mask)
        file.write(struct.pack(">H", 0))
        for channel_data in (red, green, blue, alpha):
            file.write(channel_data)


def show_unhandled_exception(exception_type, exception, tb) -> None:
    """Show unexpected GUI errors instead of silently closing the app."""

    details = "".join(traceback.format_exception(exception_type, exception, tb))
    print(details, file=sys.stderr)
    app = QApplication.instance()
    if app is not None:
        QMessageBox.critical(None, "LineArt error", f"An unexpected error occurred:\n\n{exception}")


def main() -> None:
    sys.excepthook = show_unhandled_exception
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

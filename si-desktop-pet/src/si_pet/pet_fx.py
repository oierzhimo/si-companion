"""Lightweight Endfield ink & sparkle micro-FX overlay rendered inside PetWindow.

Pure QPainter particles in Si's palette (celadon #8bd9b5, acid lime #a4d925,
industrial yellow #ffde00, ink charcoal #1e2328) with zero extra windows or lag.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import random
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF


@dataclass
class _Particle:
    kind: str       # 'diamond' | 'petal' | 'sleep_z' | 'alert'
    nx: float       # normalized [0..1] across widget width
    ny: float       # normalized [0..1] across widget height
    vx: float       # normalized units/sec
    vy: float       # normalized units/sec
    age: float
    life: float
    size: float     # base logical size at scale=1
    color: tuple[int, int, int]
    text: str = ''
    phase: float = 0.0


class PetFxEngine:
    """Bounded, allocation-light particle & thinking-indicator renderer."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self.particles: list[_Particle] = []
        self._sleep_acc = 0.0
        self._thinking = False
        self._think_phase = 0.0

    def emit_petals(self, count: int = 5) -> None:
        palette = (
            (255, 222, 0),   # Endfield industrial yellow
            (139, 217, 181), # Celadon jade
            (164, 217, 37),  # Acid lime
        )
        n = max(1, min(14, int(count)))
        for _ in range(n):
            kind = 'diamond' if self.rng.random() < 0.65 else 'petal'
            col = self.rng.choice(palette)
            self.particles.append(_Particle(
                kind=kind,
                nx=self.rng.uniform(0.30, 0.70),
                ny=self.rng.uniform(0.14, 0.34),
                vx=self.rng.uniform(-0.08, 0.08),
                vy=self.rng.uniform(-0.18, -0.09),
                age=0.0,
                life=self.rng.uniform(0.95, 1.55),
                size=self.rng.uniform(4.2, 7.0),
                color=col,
                phase=self.rng.uniform(0.0, math.tau),
            ))
        if len(self.particles) > 28:
            self.particles = self.particles[-28:]

    def emit_alert(self, symbol: str = '!') -> None:
        self.particles.append(_Particle(
            kind='alert',
            nx=0.66,
            ny=0.14,
            vx=0.02,
            vy=-0.05,
            age=0.0,
            life=0.85,
            size=14.0,
            color=(255, 222, 0),
            text=str(symbol or '!')[:2],
        ))
        if len(self.particles) > 28:
            self.particles = self.particles[-28:]

    def step(
        self,
        dt: float,
        *,
        sleeping: bool = False,
        thinking: bool = False,
        mood: float = 85.0,
    ) -> None:
        dt = max(0.0, min(0.2, float(dt)))
        self._thinking = bool(thinking)
        if self._thinking:
            self._think_phase = (self._think_phase + dt * 4.2) % math.tau

        if sleeping:
            self._sleep_acc += dt
            if self._sleep_acc >= 1.35:
                self._sleep_acc = 0.0
                big = self.rng.random() < 0.45
                self.particles.append(_Particle(
                    kind='sleep_z',
                    nx=self.rng.uniform(0.56, 0.68),
                    ny=self.rng.uniform(0.36, 0.46),
                    vx=0.035,
                    vy=-0.09,
                    age=0.0,
                    life=1.9,
                    size=11.5 if big else 8.5,
                    color=(158, 214, 194),
                    text='Z' if big else 'z',
                    phase=self.rng.uniform(0.0, math.tau),
                ))
        else:
            self._sleep_acc = 0.0

        alive: list[_Particle] = []
        for p in self.particles:
            p.age += dt
            if p.age >= p.life:
                continue
            sway = math.sin(p.age * 4.5 + p.phase) * 0.025 if p.kind in ('petal', 'sleep_z') else 0.0
            p.nx += (p.vx + sway) * dt
            p.ny += p.vy * dt
            alive.append(p)
        self.particles = alive[-28:]

    def has_active(self) -> bool:
        return bool(self.particles) or self._thinking

    def paint(self, painter: QPainter, width: int, height: int, scale: float) -> None:
        if not self.has_active() or width <= 0 or height <= 0:
            return
        s = max(0.6, float(scale))
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        for p in self.particles:
            t = max(0.0, min(1.0, p.age / max(0.01, p.life)))
            alpha = math.sin(t * math.pi) if t < 0.25 else max(0.0, 1.0 - (t - 0.25) / 0.75)
            a_int = max(0, min(255, round(alpha * 235)))
            if a_int <= 2:
                continue
            cx = p.nx * width
            cy = p.ny * height
            r, g, b = p.color

            if p.kind == 'diamond':
                rad = p.size * s * (0.75 + 0.35 * (1.0 - t))
                poly = QPolygonF([
                    QPointF(cx, cy - rad),
                    QPointF(cx + rad * 0.78, cy),
                    QPointF(cx, cy + rad),
                    QPointF(cx - rad * 0.78, cy),
                ])
                painter.setPen(QPen(QColor(24, 28, 32, round(a_int * 0.55)), max(0.8, 0.9 * s)))
                painter.setBrush(QColor(r, g, b, a_int))
                painter.drawPolygon(poly)
            elif p.kind == 'petal':
                rw = p.size * s * 1.15
                rh = p.size * s * 0.55
                painter.save()
                painter.translate(cx, cy)
                painter.rotate(math.degrees(p.phase) + p.age * 70.0)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(r, g, b, a_int))
                painter.drawEllipse(QRectF(-rw / 2.0, -rh / 2.0, rw, rh))
                painter.restore()
            elif p.kind == 'sleep_z':
                font = QFont('Segoe UI', max(7, round(p.size * s * 0.85)))
                font.setBold(True)
                painter.setFont(font)
                painter.setPen(QColor(24, 32, 30, round(a_int * 0.65)))
                painter.drawText(QPointF(cx + 1.0, cy + 1.0), p.text)
                painter.setPen(QColor(r, g, b, a_int))
                painter.drawText(QPointF(cx, cy), p.text)
            elif p.kind == 'alert':
                pop = 1.0 + 0.25 * math.sin(min(1.0, t * 3.0) * math.pi)
                font = QFont('Segoe UI', max(9, round(p.size * s * 0.9 * pop)))
                font.setBold(True)
                painter.setFont(font)
                painter.setPen(QColor(20, 22, 26, a_int))
                painter.drawText(QPointF(cx + 1.2, cy + 1.2), p.text)
                painter.setPen(QColor(r, g, b, a_int))
                painter.drawText(QPointF(cx, cy), p.text)

        if self._thinking:
            # Subtle Endfield 3-dot pulse pill above Si's head
            cx = width * 0.50
            cy = max(14.0 * s, height * 0.065)
            pill_w = 34.0 * s
            pill_h = 13.0 * s
            painter.setPen(QPen(QColor(255, 255, 255, 85), max(0.8, 0.8 * s)))
            painter.setBrush(QColor(28, 32, 37, 215))
            painter.drawRoundedRect(QRectF(cx - pill_w / 2.0, cy - pill_h / 2.0, pill_w, pill_h), pill_h / 2.0, pill_h / 2.0)
            for idx in range(3):
                dx = (idx - 1) * 8.5 * s
                wave = 0.5 + 0.5 * math.sin(self._think_phase - idx * 0.95)
                dot_r = (2.0 + 1.1 * wave) * s
                col = QColor(255, 222, 0, round(135 + 120 * wave)) if idx == 1 else QColor(164, 217, 37, round(120 + 135 * wave))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(col)
                painter.drawEllipse(QPointF(cx + dx, cy - wave * 1.4 * s), dot_r, dot_r)

        painter.restore()

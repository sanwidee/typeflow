"""Floating overlay window: ChatGPT-voice-mode style pill that shows state,
audio level, and brief 'Copied!' confirmation. All NSWindow operations must
run on the main thread."""

import math

import objc
from AppKit import (
    NSAttributedString,
    NSBackingStoreBuffered,
    NSBezierPath,
    NSColor,
    NSFont,
    NSFontAttributeName,
    NSForegroundColorAttributeName,
    NSPanel,
    NSScreen,
    NSStatusWindowLevel,
    NSView,
    NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorStationary,
    NSWindowStyleMaskBorderless,
    NSWindowStyleMaskNonactivatingPanel,
)
from Foundation import NSMakePoint, NSMakeRect, NSMakeSize

WIDTH = 340
HEIGHT = 60
CORNER_RADIUS = 30
BOTTOM_MARGIN = 80  # px above screen bottom
NUM_BARS = 5


def _color(r, g, b, a=1.0):
    return NSColor.colorWithCalibratedRed_green_blue_alpha_(r, g, b, a)


STATE_DOT_COLORS = {
    "recording":    _color(1.00, 0.30, 0.30),
    "transcribing": _color(1.00, 0.70, 0.20),
    "copied":       _color(0.30, 0.85, 0.45),
    "idle":         _color(0.60, 0.60, 0.60),
}


class OverlayView(NSView):
    def initWithFrame_(self, rect):
        self = objc.super(OverlayView, self).initWithFrame_(rect)
        if self is None:
            return None
        self._state = "idle"
        self._status_text = ""
        self._level = 0.0
        self._bars = [0.0] * NUM_BARS
        self._pulse = 0.0
        return self

    def update_(self, payload):
        # payload: dict with state, text, level, bars, pulse
        self._state = payload.get("state", "idle")
        self._status_text = payload.get("text", "")
        self._level = max(0.0, min(1.0, payload.get("level", 0.0)))
        self._bars = payload.get("bars", [0.0] * NUM_BARS)
        self._pulse = payload.get("pulse", 0.0)
        self.setNeedsDisplay_(True)

    def drawRect_(self, rect):
        bounds = self.bounds()

        # Translucent dark pill background.
        bg = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            bounds, CORNER_RADIUS, CORNER_RADIUS
        )
        NSColor.colorWithCalibratedWhite_alpha_(0.07, 0.86).setFill()
        bg.fill()
        # Subtle border.
        NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.08).setStroke()
        bg.setLineWidth_(1.0)
        bg.stroke()

        # Left: state dot. Size pulses with audio level + sine wave.
        dot_color = STATE_DOT_COLORS.get(self._state, NSColor.whiteColor())
        if self._state == "recording":
            base = 6.0
            audio_boost = self._level * 9.0
            wave = math.sin(self._pulse * 2 * math.pi) * 1.2
            radius = base + audio_boost + wave
        elif self._state == "transcribing":
            radius = 6.0 + abs(math.sin(self._pulse * 2 * math.pi)) * 4.0
        else:
            radius = 6.0
        cx, cy = 28.0, HEIGHT / 2.0
        dot_rect = NSMakeRect(cx - radius, cy - radius, radius * 2, radius * 2)
        dot = NSBezierPath.bezierPathWithOvalInRect_(dot_rect)
        dot_color.setFill()
        dot.fill()

        # Halo while recording.
        if self._state == "recording":
            halo_r = radius + 6 + self._level * 4
            halo_rect = NSMakeRect(cx - halo_r, cy - halo_r, halo_r * 2, halo_r * 2)
            halo = NSBezierPath.bezierPathWithOvalInRect_(halo_rect)
            dot_color.colorWithAlphaComponent_(0.18).setFill()
            halo.fill()

        # Middle: status text.
        font = NSFont.systemFontOfSize_(13.5)
        text_color = NSColor.colorWithCalibratedWhite_alpha_(0.97, 1.0)
        attrs = {NSFontAttributeName: font, NSForegroundColorAttributeName: text_color}
        astr = NSAttributedString.alloc().initWithString_attributes_(self._status_text or "", attrs)
        text_size = astr.size()
        text_y = (HEIGHT - text_size.height) / 2
        astr.drawAtPoint_(NSMakePoint(56, text_y))

        # Right: vertical level bars (recent audio history).
        bar_area_right = WIDTH - 22
        bar_w = 4.5
        bar_gap = 5.0
        for i, level in enumerate(self._bars):
            x = bar_area_right - (NUM_BARS - i) * (bar_w + bar_gap)
            h = 6.0 + max(0.0, min(1.0, level)) * 34.0
            y = (HEIGHT - h) / 2
            bar_rect = NSMakeRect(x, y, bar_w, h)
            bar_path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                bar_rect, bar_w / 2, bar_w / 2
            )
            # Higher floor + steeper scaling so even quiet input is unmistakable.
            alpha = 0.55 + min(0.45, level * 1.5)
            NSColor.colorWithCalibratedWhite_alpha_(1.0, alpha).setFill()
            bar_path.fill()


class Overlay:
    """Wrapper for the floating window. All methods must be called on the main thread."""

    def __init__(self):
        screen = NSScreen.mainScreen().frame()
        x = (screen.size.width - WIDTH) / 2.0
        y = BOTTOM_MARGIN
        rect = NSMakeRect(x, y, WIDTH, HEIGHT)

        style = NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel
        self.window = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, style, NSBackingStoreBuffered, False
        )
        self.window.setOpaque_(False)
        self.window.setBackgroundColor_(NSColor.clearColor())
        self.window.setLevel_(NSStatusWindowLevel)
        self.window.setIgnoresMouseEvents_(True)
        self.window.setHasShadow_(True)
        self.window.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorStationary
        )

        self.view = OverlayView.alloc().initWithFrame_(
            NSMakeRect(0, 0, WIDTH, HEIGHT)
        )
        self.window.setContentView_(self.view)
        self._visible = False

    def show(self):
        if not self._visible:
            self.window.orderFrontRegardless()
            self._visible = True

    def hide(self):
        if self._visible:
            self.window.orderOut_(None)
            self._visible = False

    def update(self, *, state, text, level, bars, pulse):
        self.view.update_(
            {"state": state, "text": text, "level": level, "bars": bars, "pulse": pulse}
        )

    @property
    def visible(self):
        return self._visible

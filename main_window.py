"""TypeFlow main app window — chromeless, ChatGPT-voice-mode style.

Layout (top to bottom):
    title bar (auto)
    [ centered, animated, clickable ORB ]
    status text
    hint text
    Last transcript box
    Settings row: [hotkey button] [language segmented]
"""

import math

import objc
from AppKit import (
    NSApplication,
    NSBackingStoreBuffered,
    NSBezierPath,
    NSButton,
    NSBezelStyleRounded,
    NSColor,
    NSCursor,
    NSFont,
    NSGradient,
    NSPopUpButton,
    NSScreen,
    NSScrollView,
    NSSegmentedControl,
    NSSegmentStyleRounded,
    NSTextAlignmentCenter,
    NSTextField,
    NSTextView,
    NSView,
    NSWindow,
    NSWindowStyleMaskClosable,
    NSWindowStyleMaskFullSizeContentView,
    NSWindowStyleMaskMiniaturizable,
    NSWindowStyleMaskTitled,
    NSWindowTitleHidden,
    NSTrackingArea,
    NSTrackingActiveInActiveApp,
    NSTrackingMouseEnteredAndExited,
)
from Foundation import NSMakePoint, NSMakeRect, NSObject

W, H = 480, 680
ORB_SIZE = 200
ORB_VIEW_PAD = 110  # halo breathing room around the orb

STATE_COLOR = {
    "idle":         (0.55, 0.38, 0.95),
    "recording":    (1.00, 0.30, 0.35),
    "transcribing": (1.00, 0.70, 0.20),
    "polishing":    (0.20, 0.75, 0.95),  # cyan
    "copied":       (0.30, 0.85, 0.50),
    "loading":      (0.60, 0.60, 0.70),
}


def _rgb(c, a=1.0):
    return NSColor.colorWithCalibratedRed_green_blue_alpha_(c[0], c[1], c[2], a)


# ---------------------------------------------------------------------------
# Custom views
# ---------------------------------------------------------------------------

class BackgroundView(NSView):
    def drawRect_(self, rect):
        path = NSBezierPath.bezierPathWithRect_(self.bounds())
        top = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.11, 0.08, 0.20, 1.0)
        bot = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.04, 0.03, 0.08, 1.0)
        NSGradient.alloc().initWithStartingColor_endingColor_(top, bot).drawInBezierPath_angle_(path, 270)


class OrbView(NSView):
    """Animated central orb. Clickable: invokes a Python callback on mouseDown."""

    def initWithFrame_clickHandler_(self, rect, click_handler):
        self = objc.super(OrbView, self).initWithFrame_(rect)
        if self is None:
            return None
        self._state = "idle"
        self._level = 0.0
        self._pulse = 0.0
        self._hover = False
        self._click_handler = click_handler  # zero-arg callable
        # Track hover so we can change the cursor to a pointing hand on the orb.
        opts = NSTrackingActiveInActiveApp | NSTrackingMouseEnteredAndExited
        ta = NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(), opts, self, None
        )
        self.addTrackingArea_(ta)
        return self

    def setState_level_pulse_(self, state, level, pulse):
        self._state = state
        self._level = max(0.0, min(1.0, level))
        self._pulse = pulse
        self.setNeedsDisplay_(True)

    def acceptsFirstMouse_(self, event):
        return True

    def mouseDown_(self, event):
        # Only fire if the click landed on the visible orb (not the halo padding).
        loc = self.convertPoint_fromView_(event.locationInWindow(), None)
        cx = self.bounds().size.width / 2.0
        cy = self.bounds().size.height / 2.0
        r = ORB_SIZE / 2.0
        if (loc.x - cx) ** 2 + (loc.y - cy) ** 2 <= r * r:
            if self._click_handler:
                try:
                    self._click_handler()
                except Exception:
                    pass

    def mouseEntered_(self, event):
        self._hover = True
        # Pointing hand cursor while over the orb.
        NSCursor.pointingHandCursor().set()

    def mouseExited_(self, event):
        self._hover = False
        NSCursor.arrowCursor().set()

    def drawRect_(self, rect):
        bounds = self.bounds()
        cx = bounds.size.width / 2.0
        cy = bounds.size.height / 2.0
        base = ORB_SIZE / 2.0 - 14

        color = STATE_COLOR.get(self._state, STATE_COLOR["idle"])

        if self._state == "recording":
            r = base + self._level * 22 + math.sin(self._pulse * 2 * math.pi) * 3.5
        elif self._state == "transcribing":
            r = base + abs(math.sin(self._pulse * 2 * math.pi)) * 10
        elif self._state == "polishing":
            r = base + abs(math.sin(self._pulse * 4 * math.pi)) * 8  # faster pulse
        elif self._state == "copied":
            r = base + 8 + math.sin(self._pulse * 2 * math.pi) * 2
        elif self._state == "loading":
            r = base + math.sin(self._pulse * 2 * math.pi) * 3  # gentle breathing while model loads
        else:
            # idle — static, no movement
            r = base

        # Smooth radial halo (single gradient — no banding, no clipping square).
        halo_reach = r + 70 + self._level * 30
        halo_rect = NSMakeRect(cx - halo_reach, cy - halo_reach, halo_reach * 2, halo_reach * 2)
        glow_inner = _rgb(color, 0.42 if self._state == "recording" else 0.30)
        glow_outer = _rgb(color, 0.0)
        NSGradient.alloc().initWithStartingColor_endingColor_(
            glow_inner, glow_outer
        ).drawInBezierPath_relativeCenterPosition_(
            NSBezierPath.bezierPathWithOvalInRect_(halo_rect),
            (0.0, 0.0),
        )

        # Main orb body.
        orb_rect = NSMakeRect(cx - r, cy - r, r * 2, r * 2)
        orb = NSBezierPath.bezierPathWithOvalInRect_(orb_rect)
        bright = NSColor.colorWithCalibratedRed_green_blue_alpha_(
            min(1.0, color[0] + 0.18),
            min(1.0, color[1] + 0.18),
            min(1.0, color[2] + 0.18),
            1.0,
        )
        deep = NSColor.colorWithCalibratedRed_green_blue_alpha_(
            color[0] * 0.55, color[1] * 0.55, color[2] * 0.65, 1.0,
        )
        NSGradient.alloc().initWithStartingColor_endingColor_(bright, deep).drawInBezierPath_angle_(orb, 90)

        # Subtle hover ring.
        if self._hover:
            ring_r = r + 4
            ring_rect = NSMakeRect(cx - ring_r, cy - ring_r, ring_r * 2, ring_r * 2)
            ring = NSBezierPath.bezierPathWithOvalInRect_(ring_rect)
            ring.setLineWidth_(2)
            _rgb(color, 0.55).setStroke()
            ring.stroke()

        # Top specular highlight.
        spec_w = r * 0.85
        spec_h = r * 0.55
        spec_rect = NSMakeRect(
            cx - spec_w / 2 - r * 0.12,
            cy + r * 0.18,
            spec_w,
            spec_h,
        )
        spec = NSBezierPath.bezierPathWithOvalInRect_(spec_rect)
        NSGradient.alloc().initWithStartingColor_endingColor_(
            NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.45),
            NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.0),
        ).drawInBezierPath_angle_(spec, 270)


# ---------------------------------------------------------------------------
# Window delegate
# ---------------------------------------------------------------------------

class _WindowDelegate(NSObject):
    def initWithHideCallback_(self, cb):
        self = objc.super(_WindowDelegate, self).init()
        if self is None:
            return None
        self._cb = cb
        return self

    def windowShouldClose_(self, sender):
        if self._cb:
            self._cb()
        return False


# ---------------------------------------------------------------------------
# AppKit target proxy: routes button/control actions into Python callbacks
# ---------------------------------------------------------------------------

class _ActionTarget(NSObject):
    """ObjC target object holding two AppKit IBActions that call into Python."""

    def initWithHandlers_(self, handlers):
        # handlers: {"hotkey": callable, "language": callable_takes_index}
        self = objc.super(_ActionTarget, self).init()
        if self is None:
            return None
        self._handlers = handlers
        return self

    def hotkeyClicked_(self, sender):
        cb = self._handlers.get("hotkey")
        if cb:
            try:
                cb()
            except Exception:
                pass

    def languageChanged_(self, sender):
        cb = self._handlers.get("language")
        if cb:
            try:
                cb(int(sender.selectedSegment()))
            except Exception:
                pass

    def toneChanged_(self, sender):
        cb = self._handlers.get("tone")
        if cb:
            try:
                key = str(sender.selectedItem().representedObject())
                cb(key)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# MainWindow
# ---------------------------------------------------------------------------

class MainWindow:
    def __init__(self, *, on_orb_click=None, on_language_change=None,
                 on_hotkey_capture=None, on_tone_change=None):
        """on_*: zero-or-one-arg callables provided by the app.

        - on_orb_click()                — invoked when the orb is clicked
        - on_language_change(idx)       — 0 for EN, 1 for ID
        - on_hotkey_capture()           — user wants to rebind the hotkey
        - on_tone_change(key)           — user picked a tone preset key
        """
        self._on_orb_click = on_orb_click

        screen = NSScreen.mainScreen().frame()
        x = (screen.size.width - W) / 2.0
        y = (screen.size.height - H) / 2.0 + 30
        rect = NSMakeRect(x, y, W, H)

        style = (
            NSWindowStyleMaskTitled
            | NSWindowStyleMaskClosable
            | NSWindowStyleMaskMiniaturizable
            | NSWindowStyleMaskFullSizeContentView
        )
        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, style, NSBackingStoreBuffered, False
        )
        # Chromeless: keep just the traffic-light buttons floating on the
        # dark gradient. No visible title bar, no title text, content extends
        # under where the title bar would have been.
        self.window.setTitle_("")
        self.window.setReleasedWhenClosed_(False)
        self.window.setTitlebarAppearsTransparent_(True)
        self.window.setTitleVisibility_(NSWindowTitleHidden)
        self.window.setMovableByWindowBackground_(True)

        bg = BackgroundView.alloc().initWithFrame_(NSMakeRect(0, 0, W, H))
        self.window.setContentView_(bg)
        self._bg = bg

        # ------------ Bottom: settings row + transcript ----------------------
        # AppKit coords are bottom-left origin. We build from the bottom up.
        bottom_pad = 24

        # Settings row: hotkey button (left), language segmented (right).
        settings_h = 32
        settings_y = bottom_pad
        # Reserve right side for the language toggle.
        seg_w = 130
        self.lang_seg = NSSegmentedControl.alloc().initWithFrame_(
            NSMakeRect(W - seg_w - 24, settings_y, seg_w, settings_h)
        )
        self.lang_seg.setSegmentCount_(2)
        self.lang_seg.setLabel_forSegment_("EN", 0)
        self.lang_seg.setLabel_forSegment_("ID", 1)
        self.lang_seg.setSegmentStyle_(NSSegmentStyleRounded)
        self.lang_seg.setSelectedSegment_(0)

        # Hotkey button on the left.
        self.hotkey_btn = NSButton.alloc().initWithFrame_(
            NSMakeRect(24, settings_y, W - seg_w - 24 - 24 - 16, settings_h)
        )
        self.hotkey_btn.setBezelStyle_(NSBezelStyleRounded)
        self.hotkey_btn.setTitle_("Hotkey: ⌘\\   (click to rebind)")

        # Tone popup, sits above the hotkey/language row.
        tone_row_y = settings_y + settings_h + 10
        tone_label = self._label(
            rect=NSMakeRect(24, tone_row_y + 6, 60, 22),
            text="Tone:", size=12, weight=0.0, white=0.7,
        )
        tone_label.setAlignment_(0)  # left align
        bg.addSubview_(tone_label)

        from postprocess import PRESETS  # local import to avoid cycle at module load
        self._tone_presets = [(k, label) for k, label, _ in PRESETS]

        self.tone_popup = NSPopUpButton.alloc().initWithFrame_pullsDown_(
            NSMakeRect(82, tone_row_y, W - 82 - 24, 28), False,
        )
        for key, label in self._tone_presets:
            self.tone_popup.addItemWithTitle_(label)
            item = self.tone_popup.lastItem()
            item.setRepresentedObject_(key)
        self.tone_popup.selectItemAtIndex_(0)
        bg.addSubview_(self.tone_popup)

        # Wire AppKit targets.
        self._targets = _ActionTarget.alloc().initWithHandlers_({
            "hotkey": on_hotkey_capture,
            "language": on_language_change,
            "tone": on_tone_change,
        })
        self.hotkey_btn.setTarget_(self._targets)
        self.hotkey_btn.setAction_("hotkeyClicked:")
        self.lang_seg.setTarget_(self._targets)
        self.lang_seg.setAction_("languageChanged:")
        self.tone_popup.setTarget_(self._targets)
        self.tone_popup.setAction_("toneChanged:")

        bg.addSubview_(self.hotkey_btn)
        bg.addSubview_(self.lang_seg)

        # Transcript above the tone row.
        transcript_h = 90
        transcript_y = tone_row_y + 28 + 18
        scroll = NSScrollView.alloc().initWithFrame_(
            NSMakeRect(24, transcript_y, W - 48, transcript_h)
        )
        scroll.setHasVerticalScroller_(True)
        scroll.setDrawsBackground_(False)
        scroll.setBorderType_(0)
        tv = NSTextView.alloc().initWithFrame_(
            NSMakeRect(0, 0, W - 48, transcript_h)
        )
        tv.setEditable_(False)
        tv.setRichText_(False)
        tv.setDrawsBackground_(True)
        tv.setBackgroundColor_(NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.06))
        tv.setTextColor_(NSColor.colorWithCalibratedWhite_alpha_(0.92, 1.0))
        tv.setFont_(NSFont.systemFontOfSize_(13))
        tv.setTextContainerInset_((10, 10))
        tv.setString_("Your last transcription will appear here.")
        scroll.setDocumentView_(tv)
        bg.addSubview_(scroll)
        self.transcript_view = tv

        # ------------ Middle: status + hint --------------------------------
        hint_h = 18
        hint_y = transcript_y + transcript_h + 18
        self.hint = self._label(
            rect=NSMakeRect(20, hint_y, W - 40, hint_h),
            text="Press ⌘\\ to record",
            size=12, weight=0.0, white=0.55,
        )
        bg.addSubview_(self.hint)

        status_h = 30
        status_y = hint_y + hint_h + 6
        self.status = self._label(
            rect=NSMakeRect(20, status_y, W - 40, status_h),
            text="Starting…",
            size=20, weight=0.3, white=1.0,
        )
        bg.addSubview_(self.status)

        # ------------ Top: orb centered in the remaining space ---------------
        orb_view_size = ORB_SIZE + ORB_VIEW_PAD * 2
        orb_area_bottom = status_y + status_h + 8
        orb_area_top = H - 18  # under the title bar
        orb_area_cy = (orb_area_bottom + orb_area_top) / 2.0
        orb_view_x = (W - orb_view_size) / 2.0
        orb_view_y = orb_area_cy - orb_view_size / 2.0

        self.orb = OrbView.alloc().initWithFrame_clickHandler_(
            NSMakeRect(orb_view_x, orb_view_y, orb_view_size, orb_view_size),
            self._handle_orb_click,
        )
        bg.addSubview_(self.orb)

        # ------------ Window delegate (close → hide) -------------------------
        self._delegate = _WindowDelegate.alloc().initWithHideCallback_(self.hide)
        self.window.setDelegate_(self._delegate)

        self._visible = False
        self._capturing_hotkey = False

    def _label(self, *, rect, text, size, weight, white):
        f = NSTextField.alloc().initWithFrame_(rect)
        f.setBezeled_(False)
        f.setDrawsBackground_(False)
        f.setEditable_(False)
        f.setSelectable_(False)
        f.setAlignment_(NSTextAlignmentCenter)
        f.setFont_(NSFont.systemFontOfSize_weight_(size, weight))
        f.setTextColor_(NSColor.colorWithCalibratedWhite_alpha_(white, 1.0))
        f.setStringValue_(text)
        return f

    def _handle_orb_click(self):
        cb = self._on_orb_click
        if cb is not None:
            cb()

    # ---------- show/hide ----------
    def show(self):
        self.window.makeKeyAndOrderFront_(None)
        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        self._visible = True

    def hide(self):
        self.window.orderOut_(None)
        self._visible = False

    @property
    def visible(self):
        return self._visible

    # ---------- updates from app.py timer ----------
    def update(self, *, state, status_text, hint_text, level, pulse, transcript,
               language_index, hotkey_label, capturing_hotkey, tone_key):
        self.orb.setState_level_pulse_(state, level, pulse)
        if self.status.stringValue() != status_text:
            self.status.setStringValue_(status_text)
        if self.hint.stringValue() != hint_text:
            self.hint.setStringValue_(hint_text)
        if transcript and self.transcript_view.string() != transcript:
            self.transcript_view.setString_(transcript)
        if self.lang_seg.selectedSegment() != language_index:
            self.lang_seg.setSelectedSegment_(language_index)
        if capturing_hotkey:
            new_btn_label = "Press a key combo…  (Esc to cancel)"
        else:
            new_btn_label = f"Hotkey: {hotkey_label}   (click to rebind)"
        if self.hotkey_btn.title() != new_btn_label:
            self.hotkey_btn.setTitle_(new_btn_label)
        # Sync tone popup if app-side state changed (e.g. from menu bar later).
        for idx, (key, _) in enumerate(self._tone_presets):
            if key == tone_key:
                if self.tone_popup.indexOfSelectedItem() != idx:
                    self.tone_popup.selectItemAtIndex_(idx)
                break
        self._capturing_hotkey = capturing_hotkey

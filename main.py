#!/usr/bin/env python3
"""Wordless Standoff: a robot vacuum and one stubborn sock, high noon.

Pure standard library. Renders a 1024x1024 PNG to /output/entry.png
(or to argv[1] when given, for local preview). No text anywhere.
Deterministic: fixed seed, no clocks, no network.
"""
import math
import os
import random
import struct
import sys
import zlib

OUT_W = 1024
SS = 2                      # supersampling factor (internal 2048x2048)
W = OUT_W * SS
H = OUT_W * SS

# ---------------------------------------------------------------- canvas ---
class Canvas:
    def __init__(self):
        self.buf = bytearray(W * H * 3)
        self.clip = None    # (x0, y0, x1, y1) in internal pixels

    def _blend(self, x, y, color, alpha):
        if x < 0 or y < 0 or x >= W or y >= H:
            return
        if self.clip is not None:
            cx0, cy0, cx1, cy1 = self.clip
            if x < cx0 or y < cy0 or x >= cx1 or y >= cy1:
                return
        i = (y * W + x) * 3
        if alpha >= 255:
            self.buf[i] = color[0]
            self.buf[i + 1] = color[1]
            self.buf[i + 2] = color[2]
        else:
            inv = 255 - alpha
            self.buf[i] = (color[0] * alpha + self.buf[i] * inv) // 255
            self.buf[i + 1] = (color[1] * alpha + self.buf[i + 1] * inv) // 255
            self.buf[i + 2] = (color[2] * alpha + self.buf[i + 2] * inv) // 255

    def _span(self, y, x0, x1, color, alpha):
        """Fill one horizontal run of internal pixels [x0, x1]."""
        if y < 0 or y >= H:
            return
        if self.clip is not None:
            cx0, cy0, cx1, cy1 = self.clip
            if y < cy0 or y >= cy1:
                return
            x0 = max(x0, cx0)
            x1 = min(x1, cx1 - 1)
        x0 = max(0, x0)
        x1 = min(W - 1, x1)
        if x1 < x0:
            return
        buf = self.buf
        start = (y * W + x0) * 3
        n = x1 - x0 + 1
        if alpha >= 255:
            buf[start:start + 3 * n] = bytes(color) * n
        else:
            inv = 255 - alpha
            r, g, b = color[0] * alpha, color[1] * alpha, color[2] * alpha
            for i in range(start, start + 3 * n, 3):
                buf[i] = (r + buf[i] * inv) // 255
                buf[i + 1] = (g + buf[i + 1] * inv) // 255
                buf[i + 2] = (b + buf[i + 2] * inv) // 255

    # -- filled axis-aligned rect (logical coords) --
    def rect(self, x, y, w, h, color, alpha=255):
        x0, y0 = int(x * SS), int(y * SS)
        x1, y1 = int((x + w) * SS), int((y + h) * SS)
        for yy in range(max(0, y0), min(H, y1)):
            self._span(yy, x0, x1 - 1, color, alpha)

    def vgrad(self, x, y, w, h, top, bottom):
        x0, y0 = int(x * SS), int(y * SS)
        x1, y1 = int((x + w) * SS), int((y + h) * SS)
        span = max(1, y1 - y0)
        for yy in range(max(0, y0), min(H, y1)):
            t = (yy - y0) / span
            c = tuple(int(top[k] + (bottom[k] - top[k]) * t) for k in range(3))
            row = bytes(c) * max(0, min(W, x1) - max(0, x0))
            start = (yy * W + max(0, x0)) * 3
            self.buf[start:start + len(row)] = row

    # -- filled ellipse, optionally rotated (degrees) --
    def ellipse(self, cx, cy, rx, ry, color, alpha=255, angle=0.0):
        cx, cy, rx, ry = cx * SS, cy * SS, rx * SS, ry * SS
        if angle == 0.0:
            for yy in range(int(cy - ry), int(cy + ry) + 1):
                t = (yy + 0.5 - cy) / ry
                if t * t >= 1.0:
                    continue
                dx = rx * math.sqrt(1.0 - t * t)
                self._span(yy, int(cx - dx), int(cx + dx), color, alpha)
            return
        rad = math.radians(angle)
        ca, sa = math.cos(rad), math.sin(rad)
        ext = math.sqrt((rx * ca) ** 2 + (ry * sa) ** 2) + 2
        exty = math.sqrt((rx * sa) ** 2 + (ry * ca) ** 2) + 2
        for yy in range(int(cy - exty), int(cy + exty) + 1):
            for xx in range(int(cx - ext), int(cx + ext) + 1):
                dx, dy = xx - cx, yy - cy
                u = dx * ca + dy * sa
                v = -dx * sa + dy * ca
                if (u / rx) ** 2 + (v / ry) ** 2 <= 1.0:
                    self._blend(xx, yy, color, alpha)

    def circle(self, cx, cy, r, color, alpha=255):
        self.ellipse(cx, cy, r, r, color, alpha)

    # -- filled polygon, scanline --
    def poly(self, pts, color, alpha=255):
        p = [(x * SS, y * SS) for x, y in pts]
        ys = [q[1] for q in p]
        y0, y1 = int(min(ys)), int(max(ys))
        n = len(p)
        for yy in range(max(0, y0), min(H, y1 + 1)):
            yc = yy + 0.5
            nodes = []
            for i in range(n):
                x1, yy1 = p[i]
                x2, yy2 = p[(i + 1) % n]
                if (yy1 <= yc < yy2) or (yy2 <= yc < yy1):
                    nodes.append(x1 + (yc - yy1) / (yy2 - yy1) * (x2 - x1))
            nodes.sort()
            for i in range(0, len(nodes) - 1, 2):
                self._span(yy, int(nodes[i]), int(nodes[i + 1]), color, alpha)

    # -- thick line with round caps --
    def line(self, x1, y1, x2, y2, width, color, alpha=255):
        length = math.hypot(x2 - x1, y2 - y1)
        steps = max(2, int(length * SS / max(1.0, width * SS * 0.35)))
        r = width / 2.0
        for i in range(steps + 1):
            t = i / steps
            self.circle(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, r, color, alpha)

    def polyline(self, pts, width, color, alpha=255, close=False):
        seq = list(pts) + ([pts[0]] if close else [])
        for i in range(len(seq) - 1):
            self.line(seq[i][0], seq[i][1], seq[i + 1][0], seq[i + 1][1],
                      width, color, alpha)

    def rrect(self, x, y, w, h, r, color, alpha=255):
        self.rect(x + r, y, w - 2 * r, h, color, alpha)
        self.rect(x, y + r, w, h - 2 * r, color, alpha)
        for cx, cy in ((x + r, y + r), (x + w - r, y + r),
                       (x + r, y + h - r), (x + w - r, y + h - r)):
            self.circle(cx, cy, r, color, alpha)

    def arc(self, cx, cy, rx, ry, a0, a1, width, color, alpha=255):
        steps = max(8, int(abs(a1 - a0) / 4))
        pts = []
        for i in range(steps + 1):
            a = math.radians(a0 + (a1 - a0) * i / steps)
            pts.append((cx + rx * math.cos(a), cy + ry * math.sin(a)))
        self.polyline(pts, width, color, alpha)

    def speckle(self, x, y, w, h, count, color, alpha, rmax, rng):
        for _ in range(count):
            self.circle(x + rng.random() * w, y + rng.random() * h,
                        0.8 + rng.random() * rmax, color, alpha)


def bez(p0, p1, p2, p3, steps=24):
    pts = []
    for i in range(steps + 1):
        t = i / steps
        u = 1 - t
        x = u**3 * p0[0] + 3 * u*u*t * p1[0] + 3 * u*t*t * p2[0] + t**3 * p3[0]
        y = u**3 * p0[1] + 3 * u*u*t * p1[1] + 3 * u*t*t * p2[1] + t**3 * p3[1]
        pts.append((x, y))
    return pts


def star(cx, cy, r_out, r_in, rot=-90.0):
    pts = []
    for i in range(10):
        a = math.radians(rot + i * 36)
        r = r_out if i % 2 == 0 else r_in
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


# ---------------------------------------------------------------- palette --
INK      = (58, 36, 24)      # dark brown outline
WALL_TOP = (250, 226, 178)
WALL_BOT = (238, 192, 132)
CREAM    = (255, 244, 214)
SAND     = (233, 196, 138)
TERRA    = (184, 92, 58)
TERRA_D  = (150, 66, 42)
RUST     = (166, 64, 44)
OCHRE    = (216, 154, 74)
BROWN    = (110, 72, 44)
BROWN_D  = (78, 48, 30)
TEAL     = (38, 128, 128)
TEAL_D   = (26, 92, 96)
RED      = (196, 52, 48)
GOLD     = (244, 190, 72)
GREY     = (148, 146, 150)
GREY_D   = (92, 90, 96)
WHITE    = (255, 252, 244)
DUST     = (222, 196, 158)
GREEN    = (74, 140, 82)
GREEN_D  = (50, 104, 60)
SKY      = (255, 224, 150)


def draw_background(cv, rng):
    # wall
    cv.vgrad(0, 0, 1024, 575, WALL_TOP, WALL_BOT)
    # faint wallpaper stripes
    for x in range(24, 1024, 64):
        cv.rect(x, 0, 14, 575, (246, 210, 156), 90)
    # baseboard
    cv.rect(0, 548, 1024, 30, BROWN, 255)
    cv.rect(0, 548, 1024, 6, BROWN_D, 255)

    # ---- window with blinds, upper left: noon sun blasting in ----
    wx, wy, ww, wh = 66, 58, 258, 330
    cv.rrect(wx - 12, wy - 12, ww + 24, wh + 24, 10, BROWN_D)
    cv.rect(wx, wy, ww, wh, SKY)
    cv.circle(wx + 196, wy + 74, 46, (255, 246, 196))          # sun disc
    cv.circle(wx + 196, wy + 74, 62, (255, 238, 170), 110)
    for i in range(9):                                          # blind slats
        y = wy + 12 + i * 37
        cv.poly([(wx, y), (wx + ww, y - 16), (wx + ww, y + 8), (wx, y + 24)],
                (252, 238, 206), 235)
        cv.line(wx, y + 24, wx + ww, y + 8, 3, (206, 168, 116))
    cv.rect(wx + ww / 2 - 6, wy, 12, wh, BROWN_D)               # mullion
    cv.line(wx + ww - 26, wy, wx + ww - 26, wy + 210, 4, BROWN_D)  # cord
    cv.circle(wx + ww - 26, wy + 222, 9, BROWN_D)

    # sun beams slanting down-right across the room
    for i, (bx, bw) in enumerate(((110, 84), (232, 64), (322, 46))):
        cv.poly([(bx, 388), (bx + bw, 388), (bx + bw + 520, 980),
                 (bx + 520, 980)], (255, 238, 182), 66 - i * 10)

    # ---- wall clock, hands straight up: high noon, no numerals ----
    cx, cy, r = 512, 148, 76
    cv.circle(cx + 6, cy + 8, r, INK, 70)
    cv.circle(cx, cy, r, BROWN_D)
    cv.circle(cx, cy, r - 11, CREAM)
    for k in range(12):
        a = math.radians(k * 30)
        x1, y1 = cx + (r - 24) * math.sin(a), cy - (r - 24) * math.cos(a)
        x2, y2 = cx + (r - 17) * math.sin(a), cy - (r - 17) * math.cos(a)
        cv.line(x1, y1, x2, y2, 6 if k % 3 == 0 else 3, BROWN_D)
    cv.line(cx, cy, cx, cy - r + 34, 11, INK)                   # hour hand up
    cv.line(cx, cy, cx + 3, cy - r + 22, 7, RED)                # minute hand up
    cv.circle(cx, cy, 10, RED)
    cv.circle(cx, cy, 4, CREAM)

    # ---- blank picture frame, upper right ----
    fx, fy, fw, fh = 700, 62, 152, 118
    cv.rrect(fx, fy, fw, fh, 6, BROWN_D)
    cv.rect(fx + 12, fy + 12, fw - 24, fh - 24, (244, 222, 184))
    cv.poly([(fx + 12, fy + fh - 12), (fx + fw * 0.45, fy + fh * 0.42),
             (fx + fw * 0.68, fy + fh * 0.66), (fx + fw - 12, fy + fh - 12)],
            (214, 164, 104))                                    # little hills
    cv.circle(fx + fw * 0.72, fy + fh * 0.34, 13, GOLD)

    # ---- wanted poster (silhouette only, no words): the sock is an outlaw ----
    px, py = 884, 52
    cv.poly([(px, py), (px + 104, py + 6), (px + 100, py + 140),
             (px + 4, py + 134)], (246, 228, 188))
    cv.polyline([(px, py), (px + 104, py + 6), (px + 100, py + 140),
                 (px + 4, py + 134)], 4, BROWN, close=True)
    cv.poly(star(px + 52, py + 24, 13, 5.5), RUST)
    mini = [(px + 48, py + 44), (px + 72, py + 44), (px + 72, py + 88),
            (px + 80, py + 100), (px + 76, py + 114), (px + 34, py + 114),
            (px + 22, py + 106), (px + 26, py + 96), (px + 40, py + 90),
            (px + 48, py + 84)]
    cv.poly(mini, BROWN_D)
    cv.rect(px + 46, py + 44, 28, 9, RED)                       # its red cuff
    for ly in (126, 134):
        cv.line(px + 24, py + ly, px + 80, py + ly, 4, BROWN, 160)

    # ---- sofa silhouette behind the duelists ----
    cv.rrect(300, 408, 424, 118, 34, TEAL_D)
    cv.rrect(300, 408, 424, 118, 34, TEAL, 60)
    cv.rrect(276, 452, 74, 128, 28, TEAL_D)                     # arms
    cv.rrect(674, 452, 74, 128, 28, TEAL_D)
    cv.rrect(330, 500, 176, 66, 20, (32, 108, 110))             # cushions
    cv.rrect(518, 500, 176, 66, 20, (32, 108, 110))
    cv.line(512, 420, 512, 520, 5, TEAL_D, 160)
    for bx in (392, 462, 562, 632):                             # buttons
        cv.circle(bx, 462, 6, TEAL_D)
    cv.rrect(356, 452, 84, 84, 16, OCHRE)                       # throw pillow
    cv.rrect(592, 452, 84, 84, 16, TERRA)
    cv.rect(316, 578, 18, 34, BROWN_D)                          # legs
    cv.rect(690, 578, 18, 34, BROWN_D)

def draw_props(cv):
    """Lamp and cactus, drawn after the rug so their bases sit on the floor."""
    # ---- floor lamp, right edge ----
    cv.line(952, 640, 952, 332, 10, BROWN_D)
    cv.ellipse(952, 648, 52, 13, BROWN_D)
    cv.poly([(906, 332), (998, 332), (976, 240), (928, 240)], (250, 214, 150))
    cv.polyline([(906, 332), (998, 332), (976, 240), (928, 240)], 5, BROWN_D,
                close=True)
    cv.ellipse(952, 332, 46, 10, (255, 240, 200))

    # ---- cactus in a pot, left edge: the desert prop ----
    cv.poly([(38, 560), (128, 560), (116, 650), (50, 650)], TERRA)
    cv.rrect(30, 540, 106, 34, 8, TERRA_D)
    cv.rrect(68, 380, 34, 168, 17, GREEN)                       # trunk
    cv.rrect(34, 428, 26, 74, 13, GREEN)                        # arms
    cv.rect(34, 478, 40, 24, GREEN)
    cv.rrect(110, 404, 26, 84, 13, GREEN)
    cv.rect(96, 464, 40, 24, GREEN)
    for sx in (78, 88, 98):
        cv.line(sx, 396, sx, 536, 3, GREEN_D, 150)
    for px, py in ((52, 452), (122, 430), (85, 470), (85, 410)):
        cv.circle(px, py, 4, CREAM)
    cv.circle(85, 372, 13, RED)                                 # flower
    cv.circle(85, 372, 6, GOLD)


def draw_rug(cv, rng):
    # wooden floor slivers at the edges
    cv.vgrad(0, 575, 1024, 449, (196, 138, 88), (158, 104, 62))
    for i in range(7):
        y = 600 + i * 62
        cv.line(0, y, 1024, y, 4, (140, 92, 54), 140)

    # the rug: a western main street in perspective
    rug = [(150, 575), (874, 575), (1010, 1024), (14, 1024)]
    cv.poly(rug, TERRA)
    inner = [(196, 600), (828, 600), (940, 1024), (84, 1024)]
    cv.poly(inner, (196, 108, 66))
    cv.polyline(rug, 7, TERRA_D, close=True)
    # border diamonds down both sides
    for i in range(6):
        t = i / 5.0
        y = 622 + t * 360
        lx = 196 - t * 96
        rx = 828 + t * 96
        s = 13 + t * 13
        for cx in (lx, rx):
            cv.poly([(cx, y - s), (cx + s * 0.62, y), (cx, y + s),
                     (cx - s * 0.62, y)], CREAM, 220)
            cv.circle(cx, y, s * 0.24, TEAL)
    # central dusty street strip
    cv.poly([(452, 575), (572, 575), (668, 1024), (356, 1024)], SAND)
    cv.poly([(452, 575), (572, 575), (668, 1024), (356, 1024)], DUST, 90)
    # street plank seams converging
    for i in range(6):
        t = i / 5.0
        y = 610 + t * 400
        half = 62 + t * 96
        cv.line(512 - half, y, 512 + half, y, 4, (196, 152, 100), 170)
    # rug weave speckle
    cv.speckle(60, 600, 900, 410, 900, TERRA_D, 70, 2.2, rng)
    cv.speckle(380, 590, 270, 420, 500, (206, 168, 112), 90, 2.0, rng)
    # fringe tassels along the near edge of the rug
    for fx in range(36, 1000, 34):
        cv.line(fx, 1008, fx - 5, 1024, 5, CREAM, 150)


def shadow(cv, cx, cy, rx, ry):
    for i in range(4, 0, -1):
        cv.ellipse(cx, cy, rx + i * 9, ry + i * 4, (96, 52, 34), 26)


def draw_robot(cv, rng):
    cx, cy = 292, 742
    # long noon shadow stretching right, toward the sock
    cv.poly([(cx - 120, cy + 96), (cx + 210, cy + 128), (cx + 300, cy + 168),
             (cx - 40, cy + 150)], (96, 52, 34), 60)
    shadow(cv, cx + 16, cy + 118, 196, 40)

    # dust kicked up behind (left): flat tan puffs, not bubbles
    for dx, dy, r, a in ((-188, 96, 40, 150), (-228, 74, 28, 115),
                         (-160, 120, 30, 170), (-248, 108, 20, 95),
                         (-196, 134, 24, 135)):
        cv.ellipse(cx + dx, cy + dy, r, r * 0.55, (206, 170, 126), a)
        cv.ellipse(cx + dx - 8, cy + dy - 7, r * 0.52, r * 0.3,
                   (226, 198, 158), a)

    # body: big round disc, dark outline then shell
    cv.ellipse(cx, cy + 6, 198, 132, INK)
    cv.ellipse(cx, cy, 192, 126, (214, 218, 224))
    cv.ellipse(cx, cy - 26, 178, 104, (238, 240, 242))          # top shell
    cv.ellipse(cx - 56, cy - 62, 96, 44, WHITE, 200, angle=-14)  # sheen
    # round top lid seam (upper arc only, subtle) and power button
    cv.arc(cx - 62, cy - 30, 106, 64, 168, 372, 5, (158, 164, 174))
    cv.arc(cx - 62, cy - 30, 106, 64, 24, 150, 4, (196, 202, 210))
    cv.circle(cx - 140, cy - 34, 16, (70, 70, 78))
    cv.circle(cx - 140, cy - 34, 10, TEAL)
    cv.arc(cx - 140, cy - 36, 5.5, 5.5, -60, 240, 3, WHITE)
    cv.line(cx - 140, cy - 44, cx - 140, cy - 37, 3, WHITE)
    # dustbin slot on the left flank
    cv.rrect(cx - 178, cy + 18, 66, 26, 12, (96, 100, 110))
    cv.line(cx - 166, cy + 31, cx - 124, cy + 31, 5, (150, 156, 166))
    # vent slits above the belt
    for i in range(3):
        cv.line(cx - 118 + i * 6, cy + 58 + i * 13, cx - 66 + i * 6,
                cy + 58 + i * 13, 6, (168, 174, 184))
    # front bumper band
    cv.arc(cx, cy + 4, 186, 120, 18, 162, 34, (58, 58, 66))
    cv.arc(cx, cy + 4, 186, 120, 18, 162, 10, (110, 110, 118))
    # sensor eyes strip on the front-right rim
    for i in range(4):
        a = math.radians(38 + i * 17)
        cv.circle(cx + 168 * math.cos(a), cy + 4 + 108 * math.sin(a), 8,
                  (52, 52, 60))
    # lidar turret peeking out behind the hat, like a lookout
    cv.ellipse(cx - 148, cy - 84, 36, 21, INK)
    cv.ellipse(cx - 148, cy - 88, 32, 18, (88, 88, 96))
    cv.ellipse(cx - 148, cy - 94, 22, 10, (128, 128, 138))
    cv.circle(cx - 136, cy - 90, 5.5, RED)

    # ---- cowboy hat, tilted, low over the eyes ----
    hx, hy = cx + 14, cy - 140
    cv.ellipse(hx + 6, hy + 16, 148, 36, INK, 60)               # hat shadow
    crown = (bez((hx - 76, hy + 6), (hx - 80, hy - 70), (hx - 36, hy - 94),
                 (hx + 2, hy - 87)) +
             bez((hx + 2, hy - 87), (hx + 44, hy - 96), (hx + 84, hy - 66),
                 (hx + 80, hy + 4)))
    cv.poly(crown, (150, 102, 58))
    cv.polyline(crown, 6, INK)
    cv.poly([(hx - 78, hy - 14), (hx + 82, hy - 18), (hx + 80, hy + 4),
             (hx - 76, hy + 6)], RUST)                          # hat band
    cv.ellipse(hx, hy + 10, 156, 38, (170, 118, 66))            # brim
    cv.ellipse(hx, hy + 6, 156, 38, (190, 136, 78))
    cv.arc(hx, hy + 8, 156, 38, 0, 360, 6, INK)
    cv.ellipse(hx + 86, hy - 2, 54, 23, (170, 118, 66), angle=-16)  # brim curl
    cv.poly(star(hx + 2, hy - 8, 17, 7), GOLD)                  # band star
    cv.polyline(star(hx + 2, hy - 8, 17, 7), 3, BROWN_D, close=True)

    # ---- face: angry eyes locked right, under the brim ----
    for ex in (cx + 62, cx + 128):
        cv.ellipse(ex, cy - 38, 30, 34, INK)
        cv.ellipse(ex, cy - 40, 26, 30, WHITE)
        cv.circle(ex + 13, cy - 36, 12, INK)                    # pupil hard right
        cv.circle(ex + 17, cy - 41, 4, WHITE)
    cv.line(cx + 30, cy - 88, cx + 88, cy - 66, 13, INK)        # brows slant down
    cv.line(cx + 162, cy - 88, cx + 104, cy - 66, 13, INK)
    # gritted grille mouth
    cv.rrect(cx + 58, cy + 22, 96, 34, 12, INK)
    cv.rrect(cx + 63, cy + 27, 86, 24, 9, WHITE)
    for gx in range(76, 150, 14):
        cv.line(cx + gx - 14, cy + 28, cx + gx - 14, cy + 50, 4, INK)
    cv.line(cx + 64, cy + 39, cx + 148, cy + 39, 4, INK)

    # ---- western belt with sheriff star across the belly ----
    cv.arc(cx, cy + 6, 172, 112, 34, 146, 34, BROWN)
    cv.arc(cx, cy + 6, 172, 112, 34, 146, 6, BROWN_D)
    for i in range(7):                                          # belt studs
        a = math.radians(48 + i * 14)
        cv.circle(cx + 172 * math.cos(a), cy + 6 + 112 * math.sin(a), 6, GOLD)
    bx, by = cx + 4, cy + 118
    cv.circle(bx, by, 30, GOLD)
    cv.circle(bx, by, 30, INK, 0)
    cv.arc(bx, by, 30, 30, 0, 360, 5, BROWN_D)
    cv.poly(star(bx, by, 21, 8.5), (255, 226, 140))
    cv.polyline(star(bx, by, 21, 8.5), 3, BROWN_D, close=True)

    # ---- holster on the right flank, brush-hand hovering over it ----
    hx2, hy2 = cx + 196, cy + 66
    cv.poly([(hx2 - 30, hy2 - 34), (hx2 + 26, hy2 - 40), (hx2 + 16, hy2 + 52),
             (hx2 - 16, hy2 + 58)], BROWN)                      # holster pouch
    cv.polyline([(hx2 - 30, hy2 - 34), (hx2 + 26, hy2 - 40), (hx2 + 16, hy2 + 52),
                 (hx2 - 16, hy2 + 58)], 6, INK, close=True)
    cv.line(hx2 - 28, hy2 - 18, hx2 + 24, hy2 - 24, 8, BROWN_D)
    cv.poly(star(hx2 - 2, hy2 + 18, 13, 5.5), GOLD)
    # the side brush as a gunslinger's hand: hub is the wrist, bristle
    # fingers point DOWN, hovering and twitching over the holster
    hubx, huby = hx2 - 2, hy2 - 92
    for ang, ln in ((128, 66), (102, 78), (76, 80), (48, 68)):
        a = math.radians(ang)
        tipx, tipy = hubx + ln * math.cos(a), huby + ln * math.sin(a)
        midx = hubx + ln * 0.55 * math.cos(a - 0.20)
        midy = huby + ln * 0.55 * math.sin(a - 0.20)
        cv.polyline(bez((hubx, huby), (midx, midy), (tipx, tipy), (tipx, tipy),
                        steps=12), 12, (196, 138, 44))
        cv.polyline(bez((hubx, huby), (midx, midy), (tipx, tipy), (tipx, tipy),
                        steps=12), 7, GOLD)
        cv.circle(tipx, tipy, 7, (255, 214, 110))
    cv.circle(hubx, huby, 18, INK)
    cv.circle(hubx, huby, 14, (88, 88, 96))
    cv.circle(hubx, huby, 6, GREY)
    # twitch ticks beside the fingers
    for tx, ty, ang in ((hubx - 70, huby + 30, 150), (hubx + 58, huby + 22, 30),
                        (hubx - 52, huby + 72, 165)):
        a = math.radians(ang)
        cv.line(tx, ty, tx + 24 * math.cos(a), ty + 24 * math.sin(a), 6, INK, 200)

    # wheel peeking out on the left, dust at its base
    cv.ellipse(cx - 138, cy + 118, 36, 23, INK)
    cv.ellipse(cx - 138, cy + 114, 28, 17, (52, 52, 60))
    cv.circle(cx - 138, cy + 114, 7, GREY)
    # sweat drop flying off the hat
    cv.poly(bez((cx + 196, cy - 150), (cx + 182, cy - 118), (cx + 186, cy - 104),
                (cx + 198, cy - 102)) +
            bez((cx + 198, cy - 102), (cx + 212, cy - 104), (cx + 214, cy - 122),
                (cx + 196, cy - 150)), (120, 200, 235))
    cv.circle(cx + 193, cy - 114, 4, WHITE)


def sock_outline():
    """Upright sock facing left: cuff top, leg, heel right, toe left."""
    pts = []
    pts += bez((668, 372), (664, 470), (666, 560), (672, 648))       # left leg
    pts += bez((672, 648), (640, 676), (596, 688), (566, 706))       # ankle to foot top
    pts += bez((566, 706), (528, 724), (516, 756), (532, 786))       # toe curve
    pts += bez((532, 786), (548, 814), (600, 822), (664, 822))       # sole
    pts += bez((664, 822), (742, 822), (792, 816), (800, 782))       # heel bottom
    pts += bez((800, 782), (806, 742), (788, 700), (786, 648))       # heel up
    pts += bez((786, 648), (784, 540), (784, 452), (786, 372))       # right leg
    return pts


def draw_sock(cv, rng):
    # long shadow toward the viewer-left
    cv.poly([(560, 824), (800, 824), (700, 916), (452, 900)], (96, 52, 34), 55)
    shadow(cv, 676, 838, 168, 34)

    body = sock_outline()
    # outline pass: same shape pushed out from its centroid
    cx0, cy0 = 690, 600
    big = [(cx0 + (x - cx0) * 1.045, cy0 + (y - cy0) * 1.03) for x, y in body]
    cv.poly(big, INK)
    cv.poly(body, (250, 246, 238))

    # stripes down the leg (bold, jumps out of the warm room); kept below
    # the face so the expression stays on plain knit
    stripe_cols = [TEAL, RED, GOLD, TEAL]
    for i, col in enumerate(stripe_cols):
        y = 528 + i * 38
        cv.rrect(672, y, 108, 23, 10, col)
    # heel patch
    cv.poly(bez((786, 648), (806, 700), (806, 760), (792, 800)) +
            bez((792, 800), (762, 776), (748, 716), (752, 664)), TEAL)
    # toe cap
    cv.poly(bez((566, 706), (528, 724), (516, 756), (532, 786)) +
            bez((532, 786), (544, 808), (576, 818), (606, 820)) +
            bez((606, 820), (592, 778), (584, 738), (566, 706)), RED)
    # foot stripes
    for i, col in enumerate((GOLD, TEAL)):
        x = 622 + i * 44
        cv.poly([(x, 700), (x + 24, 702), (x + 24, 820), (x, 820)], col)
    # redraw outline on top of stripes
    cv.polyline(body, 7, INK, close=True)
    # knit texture: short dashes on leg and foot
    for _ in range(130):
        x = 676 + rng.random() * 100
        y = 396 + rng.random() * 250
        cv.line(x, y, x + 7, y + 3, 2.5, (214, 204, 188), 130)
    for _ in range(70):
        x = 560 + rng.random() * 200
        y = 716 + rng.random() * 92
        cv.line(x, y, x + 7, y + 3, 2.5, (214, 204, 188), 110)

    # ---- rolled cuff like a hat brim ----
    cv.ellipse(727, 378, 86, 34, INK)
    cv.ellipse(727, 372, 82, 31, RED)
    cv.ellipse(727, 364, 74, 24, (214, 74, 66))
    cv.arc(727, 372, 82, 31, 8, 172, 6, INK)
    for x in range(668, 792, 18):                               # cuff ribs
        cv.line(x, 352, x - 4, 388, 4, (160, 38, 36), 170)
    # a sprig of lint stuck in the cuff, like a feather
    cv.polyline(bez((782, 352), (812, 316), (826, 288), (820, 258)), 6, GREY_D)
    for t in (0.25, 0.45, 0.65, 0.85):
        x = 782 + 44 * t
        y = 352 - 92 * t
        cv.line(x, y, x + 20, y - 12, 5, GREY)
        cv.line(x, y, x - 6, y - 18, 5, GREY)

    # ---- face on the upper leg: stubborn, staring left ----
    for ex in (700, 752):
        cv.ellipse(ex, 428, 24, 28, INK)
        cv.ellipse(ex, 426, 20, 24, WHITE)
        cv.circle(ex - 10, 430, 10, INK)                        # pupils hard left
        cv.circle(ex - 13, 425, 3.5, WHITE)
    cv.line(672, 386, 716, 404, 12, INK)                        # brows
    cv.line(782, 386, 738, 404, 12, INK)
    # gritted teeth, one gold tooth
    cv.rrect(688, 466, 82, 36, 11, INK)
    cv.rrect(694, 472, 70, 24, 8, WHITE)
    for gx in (711, 728, 745):
        cv.line(gx, 473, gx, 495, 3.5, INK)
    cv.rect(729, 473, 14, 22, GOLD)
    cv.line(695, 484, 763, 484, 3.5, INK)
    # cheek blush of effort
    cv.ellipse(676, 462, 15, 9, (244, 150, 130), 150)
    cv.ellipse(782, 462, 15, 9, (244, 150, 130), 150)

    # ---- arms: left hand hovering over a lint-ball holster, right akimbo ----
    # holster pouch on its left hip
    cv.poly([(648, 618), (700, 612), (694, 684), (652, 688)], BROWN)
    cv.polyline([(648, 618), (700, 612), (694, 684), (652, 688)], 6, INK,
                close=True)
    cv.circle(674, 612, 19, GREY)                               # lint ball grip
    cv.circle(666, 604, 12, (196, 194, 200))
    cv.circle(682, 606, 10, (176, 174, 182))
    cv.poly(star(673, 652, 12, 5), GOLD)
    # left arm reaching down, fingers twitching above the lint ball
    cv.polyline(bez((676, 540), (622, 566), (606, 600), (632, 626)), 15, INK)
    cv.polyline(bez((676, 540), (622, 566), (606, 600), (632, 626)), 9,
                (250, 246, 238))
    for ang in (-70, -35, 0, 35):                               # fingers
        a = math.radians(ang + 90)
        cv.line(632, 626, 632 + 30 * math.cos(a), 626 + 30 * math.sin(a), 8, INK)
    for tx, ty in ((588, 592), (604, 560)):                     # twitch ticks
        cv.line(tx, ty, tx - 22, ty - 14, 6, INK, 200)
    # right arm akimbo: elbow out, hand on hip
    cv.polyline([(782, 536), (848, 584), (796, 640)], 15, INK)
    cv.polyline([(782, 536), (848, 584), (796, 640)], 9, (250, 246, 238))
    cv.circle(792, 644, 15, INK)
    cv.circle(792, 644, 11, (250, 246, 238))

    # a cowboy spur on the heel, because the sock came dressed for this
    cv.line(796, 792, 826, 800, 8, BROWN_D)
    cv.poly(star(838, 802, 20, 8, rot=0), GOLD)
    cv.polyline(star(838, 802, 20, 8, rot=0), 3, BROWN_D, close=True)
    cv.circle(838, 802, 5, BROWN_D)

    # sweat drops
    for sx, sy in ((640, 420), (812, 402)):
        cv.poly(bez((sx, sy - 26), (sx - 13, sy + 2), (sx - 10, sy + 16),
                    (sx, sy + 18)) +
                bez((sx, sy + 18), (sx + 11, sy + 16), (sx + 13, sy),
                    (sx, sy - 26)), (120, 200, 235))
        cv.circle(sx - 4, sy + 6, 3.5, WHITE)


def draw_center(cv, rng):
    # eye-line tension: dashed sight line from the vacuum's eyes up to the
    # sock's, with a spark where the stares collide
    x1, y1, x2, y2 = 452, 692, 664, 440
    for i in range(7):
        t0 = 0.06 + i * 0.135
        t1 = t0 + 0.075
        if abs(t0 - 0.5) < 0.09:
            continue
        cv.line(x1 + (x2 - x1) * t0, y1 + (y2 - y1) * t0,
                x1 + (x2 - x1) * t1, y1 + (y2 - y1) * t1, 6, RED, 165)
    mx, my = (x1 + x2) / 2, (y1 + y2) / 2
    cv.poly(star(mx, my, 34, 10, rot=-90), GOLD)
    cv.poly(star(mx, my, 19, 6, rot=-90), (255, 240, 180))
    cv.polyline(star(mx, my, 34, 10, rot=-90), 3, BROWN_D, close=True)

    # dust-bunny tumbleweed rolling through the foreground street
    tx, ty, tr = 512, 908, 58
    shadow(cv, tx, ty + 58, 74, 16)
    for dx, dy, r in ((-44, 16, 32), (40, 22, 34), (-6, -30, 38), (-38, -16, 30),
                      (38, -14, 31), (4, 24, 36), (-14, -2, 42), (22, -2, 34),
                      (-52, -2, 24), (54, 4, 25)):
        cv.circle(tx + dx, ty + dy, r, (172, 166, 162), 235)
    for dx, dy, r in ((-34, 4, 24), (30, 10, 25), (-10, -22, 26), (10, 20, 24),
                      (-2, -4, 30)):
        cv.circle(tx + dx, ty + dy, r, (204, 198, 192), 235)
    # loose swirls of hair and lint, deliberately off-centre
    for ox, oy, rr, a0 in ((-16, -8, 34, 190), (18, 12, 26, 30), (-4, 16, 18, 150)):
        cv.arc(tx + ox, ty + oy, rr, rr * 0.9, a0, a0 + 215, 5, GREY_D, 185)
    for _ in range(40):                                         # stray hairs
        a = rng.random() * math.tau
        x1, y1 = tx + tr * math.cos(a), ty + tr * math.sin(a) * 0.92
        cv.line(x1, y1, x1 + 26 * math.cos(a + 0.6), y1 + 26 * math.sin(a + 0.6),
                3.5, GREY_D, 190)
    cv.circle(tx - 14, ty - 8, 6, INK)                          # tiny eyes, unbothered
    cv.circle(tx + 16, ty - 8, 6, INK)
    # rolling motion arcs behind it
    for i, rr in enumerate((84, 106)):
        cv.arc(tx - 26, ty, rr, rr * 0.8, 130, 215, 6, INK, 130 - i * 40)
    # dust puffs trailing
    for dx, dy, r, a in ((-118, 40, 26, 140), (-156, 22, 19, 110),
                         (118, 44, 24, 130), (152, 28, 16, 100)):
        cv.circle(tx + dx, ty + dy, r, DUST, a)

    # scattered lint and grit across the street
    cv.speckle(360, 640, 310, 330, 260, (170, 128, 84), 120, 2.4, rng)
    cv.speckle(360, 640, 310, 330, 120, GREY, 110, 2.0, rng)


def render():
    rng = random.Random(20261227)
    cv = Canvas()
    draw_background(cv, rng)
    draw_rug(cv, rng)
    draw_props(cv)
    draw_robot(cv, rng)
    draw_sock(cv, rng)
    draw_center(cv, rng)      # tumbleweed rolls through the foreground
    # warm vignette
    for i in range(26):
        a = int(3 + i * 2.2)
        cv.rect(0, i * 3, 1024, 3, (92, 50, 28), a)
        cv.rect(0, 1024 - (i + 1) * 3, 1024, 3, (92, 50, 28), a)
        cv.rect(i * 3, 0, 3, 1024, (92, 50, 28), a)
        cv.rect(1024 - (i + 1) * 3, 0, 3, 1024, (92, 50, 28), a)
    return cv


def write_png(cv, path):
    raw = bytearray()
    buf = cv.buf
    for y in range(OUT_W):
        raw.append(0)
        row0 = (2 * y) * W * 3
        row1 = (2 * y + 1) * W * 3
        for x in range(OUT_W):
            i0 = row0 + 6 * x
            i1 = row1 + 6 * x
            raw.append((buf[i0] + buf[i0 + 3] + buf[i1] + buf[i1 + 3]) >> 2)
            raw.append((buf[i0 + 1] + buf[i0 + 4] + buf[i1 + 1] + buf[i1 + 4]) >> 2)
            raw.append((buf[i0 + 2] + buf[i0 + 5] + buf[i1 + 2] + buf[i1 + 5]) >> 2)

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", OUT_W, OUT_W, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    png += chunk(b"IEND", b"")
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(png)


def main(argv):
    out = argv[1] if len(argv) > 1 else "/output/entry.png"
    write_png(render(), out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

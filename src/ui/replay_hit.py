"""Viewport-space line candidates for replay hover, measured in logical pixels."""


class LineIndex:
    # Walk intersected grid rows, not a whole bounding box for each diagonal.
    S = 24.0
    RADIUS = 6.0
    EPS = 1e-9

    def __init__(self, pairs, width, height):
        s, pad = self.S, self.RADIUS
        grid = {}
        for idx, (ax, ay, bx, by) in enumerate(pairs):
            seg = self._clip(ax, ay, bx, by, -pad, -pad, width + pad, height + pad)
            if seg is None:
                continue
            x0, y0, x1, y1 = seg
            if y0 > y1:
                x0, y0, x1, y1 = x1, y1, x0, y0
            dx, dy = x1 - x0, y1 - y0
            l2 = dx * dx + dy * dy
            item = (idx, x0, y0, dx, dy, 1.0 / l2 if l2 else 0.0)
            if dy == 0:
                row = int(y0 // s)
                for c in range(int(min(x0, x1) // s), int(max(x0, x1) // s) + 1):
                    grid.setdefault((c, row), []).append(item)
                continue
            invdy = dx / dy
            for r in range(int(y0 // s), int(y1 // s) + 1):
                ya = max(y0, r * s)
                yb = min(y1, (r + 1) * s)
                xa = x0 + (ya - y0) * invdy
                xb = x0 + (yb - y0) * invdy
                if xa > xb:
                    xa, xb = xb, xa
                for c in range(int(xa // s), int(xb // s) + 1):
                    grid.setdefault((c, r), []).append(item)
        self._grid = grid

    @staticmethod
    def _clip(x0, y0, x1, y1, xmin, ymin, xmax, ymax):
        dx, dy = x1 - x0, y1 - y0
        t0, t1 = 0.0, 1.0
        for p, q in ((-dx, x0 - xmin), (dx, xmax - x0), (-dy, y0 - ymin), (dy, ymax - y0)):
            if p == 0:
                if q < 0:
                    return None
            else:
                r = q / p
                if p < 0:
                    if r > t1:
                        return None
                    if r > t0:
                        t0 = r
                else:
                    if r < t0:
                        return None
                    if r < t1:
                        t1 = r
        return x0 + t0 * dx, y0 + t0 * dy, x0 + t1 * dx, y0 + t1 * dy

    def nearest(self, x, y):
        """Return the earliest nearest segment, or -1 outside the hit radius."""
        s, pad = self.S, self.RADIUS
        cols = range(int((x-pad)//s), int((x+pad)//s)+1)
        best, ans = float('inf'), -1
        seen = set()
        eps = self.EPS
        for r in range(int((y-pad)//s), int((y+pad)//s)+1):
            for c in cols:
                for i, x0, y0, dx, dy, inv in self._grid.get((c, r), ()):
                    if i in seen:
                        continue
                    seen.add(i)
                    t = ((x - x0) * dx + (y - y0) * dy) * inv
                    t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
                    ex = x - (x0 + t * dx)
                    ey = y - (y0 + t * dy)
                    d2 = ex * ex + ey * ey
                    if d2 <= pad*pad + eps and (d2 < best - eps or (abs(d2 - best) <= eps and i < ans)):
                        best, ans = d2, i
        return ans

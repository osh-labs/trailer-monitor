"""Integer helpers for the simulator."""


def div_round(num, den):
    """Divide integers, rounding to nearest (halves away from zero)."""
    if den < 0:
        num, den = -num, -den
    if num >= 0:
        return (num + den // 2) // den
    return -((-num + den // 2) // den)


def clamp(value, low, high):
    return max(low, min(high, value))


def interp(table, x):
    """Piecewise-linear lookup in ((x0, y0), (x1, y1), ...), x ascending.

    Values outside the table take the nearest end point.
    """
    if x <= table[0][0]:
        return table[0][1]
    for (x0, y0), (x1, y1) in zip(table, table[1:]):
        if x <= x1:
            return y0 + div_round((y1 - y0) * (x - x0), x1 - x0)
    return table[-1][1]


class Rng:
    """Small seeded integer generator, identical on every Python version."""

    _MASK = (1 << 64) - 1

    def __init__(self, seed):
        self._s = seed & self._MASK

    def next_u64(self):
        # SplitMix64
        self._s = (self._s + 0x9E3779B97F4A7C15) & self._MASK
        z = self._s
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & self._MASK
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & self._MASK
        return z ^ (z >> 31)

    def between(self, low, high):
        """Integer in low..high, both included."""
        return low + self.next_u64() % (high - low + 1)

"""A small QR code maker (no library needed): for the Android pairing code Pluto Control shows (android.py).

Byte mode, error correction level M, versions 1 to 6 (up to 106 characters): enough for
"WIFI:T:ADB;S:pluto-1a2b3c;P:12345678;;". The standard layout (ISO/IEC 18004), the mask with the lowest penalty.
"""

# version: (data codewords per block, blocks, error-correction codewords per block, alignment centre or 0)
SPEC = {1: (16, 1, 10, 0), 2: (28, 1, 16, 18), 3: (44, 1, 26, 22), 4: (32, 2, 18, 26), 5: (43, 2, 24, 30), 6: (27, 4, 16, 34)}

EXP, LOG = [0] * 512, [0] * 256
_x = 1
for _i in range(255):
    EXP[_i] = _x
    LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    EXP[_i] = EXP[_i - 255]


def _mul(a, b):
    return 0 if a == 0 or b == 0 else EXP[LOG[a] + LOG[b]]


def _ecc(data, n):
    """Reed-Solomon error-correction codewords for one block."""
    gen = [1]
    for i in range(n):  # (x - a^0)(x - a^1)...(x - a^(n-1))
        gen = [a ^ _mul(b, EXP[i]) for a, b in zip(gen + [0], [0] + gen)]
    rem = list(data) + [0] * n
    for i in range(len(data)):
        c = rem[i]
        if c:
            for j in range(1, n + 1):
                rem[i + j] ^= _mul(gen[j], c)
    return rem[len(data):]


def _codewords(text):
    raw = text.encode("utf-8")
    for v in sorted(SPEC):
        per, blocks, ec, _ = SPEC[v]
        if len(raw) + 2 <= per * blocks:
            break
    else:
        raise ValueError("too long for a small QR code")
    cap = per * blocks * 8
    bits = [0, 1, 0, 0] + [(len(raw) >> (7 - i)) & 1 for i in range(8)]
    for b in raw:
        bits += [(b >> (7 - i)) & 1 for i in range(8)]
    bits += [0] * min(4, cap - len(bits))
    bits += [0] * (-len(bits) % 8)
    data = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = 0xEC
    while len(data) < per * blocks:
        data.append(pad)
        pad ^= 0xEC ^ 0x11
    split = [data[i * per:(i + 1) * per] for i in range(blocks)]
    eccs = [_ecc(b, ec) for b in split]
    out = [b[i] for i in range(per) for b in split] + [e[i] for i in range(ec) for e in eccs]
    return v, out


def _mask_bit(m, r, c):
    return [(r + c) % 2 == 0, r % 2 == 0, c % 3 == 0, (r + c) % 3 == 0, (r // 2 + c // 3) % 2 == 0,
            (r * c) % 2 + (r * c) % 3 == 0, ((r * c) % 2 + (r * c) % 3) % 2 == 0, ((r + c) % 2 + (r * c) % 3) % 2 == 0][m]


def _penalty(g):
    n, score = len(g), 0
    lines = g + [list(col) for col in zip(*g)]
    for line in lines:  # runs of 5 or more
        run, last = 0, None
        for x in line:
            run = run + 1 if x == last else 1
            last = x
            if run == 5:
                score += 3
            elif run > 5:
                score += 1
        s = "".join("1" if x else "0" for x in line)  # finder-like patterns
        score += 40 * (s.count("10111010000") + s.count("00001011101"))
    for r in range(n - 1):  # 2x2 blocks
        for c in range(n - 1):
            if g[r][c] == g[r][c + 1] == g[r + 1][c] == g[r + 1][c + 1]:
                score += 3
    dark = sum(map(sum, g))
    score += 10 * (abs(dark * 20 - n * n * 10) // (n * n))
    return score


def matrix(text):
    """The QR code for `text`: rows of True (dark) / False, without the quiet border."""
    v, words = _codewords(text)
    n = 17 + 4 * v
    g = [[False] * n for _ in range(n)]
    fixed = [[False] * n for _ in range(n)]

    def put(r, c, dark):
        g[r][c], fixed[r][c] = dark, True

    for i in range(n):
        put(6, i, i % 2 == 0)
        put(i, 6, i % 2 == 0)
    for cr, cc in ((3, 3), (3, n - 4), (n - 4, 3)):
        for dr in range(-4, 5):
            for dc in range(-4, 5):
                if 0 <= cr + dr < n and 0 <= cc + dc < n:
                    put(cr + dr, cc + dc, max(abs(dr), abs(dc)) not in (2, 4))
    a = SPEC[v][3]
    if a:
        for dr in range(-2, 3):
            for dc in range(-2, 3):
                put(a + dr, a + dc, max(abs(dr), abs(dc)) != 1)

    def format_bits(mask):
        data = (0 << 3) | mask  # level M = 00
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = ((data << 10) | rem) ^ 0x5412
        bit = [(bits >> i) & 1 == 1 for i in range(15)]
        for i in range(6):
            put(i, 8, bit[i])
        put(7, 8, bit[6])
        put(8, 8, bit[7])
        put(8, 7, bit[8])
        for i in range(9, 15):
            put(8, 14 - i, bit[i])
        for i in range(8):
            put(8, n - 1 - i, bit[i])
        for i in range(8, 15):
            put(n - 15 + i, 8, bit[i])
        put(n - 8, 8, True)

    format_bits(0)  # (reserves those places)
    i, total = 0, len(words) * 8
    for right in range(n - 1, 0, -2):
        if right <= 6:
            right -= 1
        up = (right + 1) & 2 == 0
        for vert in range(n):
            r = n - 1 - vert if up else vert
            for j in range(2):
                c = right - j
                if not fixed[r][c]:
                    g[r][c] = i < total and (words[i >> 3] >> (7 - (i & 7))) & 1 == 1
                    i += 1
    data_cells = [(r, c) for r in range(n) for c in range(n) if not fixed[r][c]]
    best = None
    for m in range(8):
        trial = [row[:] for row in g]
        for r, c in data_cells:
            if _mask_bit(m, r, c):
                trial[r][c] = not trial[r][c]
        g, saved = trial, g
        format_bits(m)
        score = _penalty(g)
        if best is None or score < best[0]:
            best = (score, [row[:] for row in g])
        g = saved
    return best[1]


def svg(text, scale=6, border=4, dark="#111", light="#fff"):
    """The QR code as an SVG picture (for Pluto Control)."""
    g = matrix(text)
    size = (len(g) + 2 * border) * scale
    path = "".join(f"M{(c + border) * scale},{(r + border) * scale}h{scale}v{scale}h-{scale}z"
                   for r, row in enumerate(g) for c, x in enumerate(row) if x)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" width="{size}" height="{size}" '
            f'shape-rendering="crispEdges" role="img" aria-label="QR code"><rect width="100%" height="100%" fill="{light}"/>'
            f'<path d="{path}" fill="{dark}"/></svg>')

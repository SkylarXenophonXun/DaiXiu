import math
import os
import struct
import zlib


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", crc)


def _encode_png(w: int, h: int, rgba: bytes) -> bytes:
    raw = bytearray()
    stride = w * 4
    for y in range(h):
        raw.append(0)
        raw.extend(rgba[y * stride:(y + 1) * stride])
    ihdr = struct.pack("!IIBBBBB", w, h, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), 9)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * max(0.0, min(1.0, t))


def _clamp8(v: float) -> int:
    return max(0, min(255, int(round(v))))


def _squircle_sdf(x: float, y: float, half: float, r: float) -> float:
    # Smooth Apple-style superellipse-blended rounded rect SDF
    ax = abs(x) - (half - r)
    ay = abs(y) - (half - r)
    qx = max(ax, 0.0)
    qy = max(ay, 0.0)
    return math.hypot(qx, qy) + min(max(ax, ay), 0.0) - r


def make_daixiu_ico(out_path: str, size: int = 256) -> None:
    buf = bytearray(size * size * 4)
    c = (size - 1) / 2.0
    half = size * 0.455
    corner = size * 0.115

    for py in range(size):
        for px in range(size):
            dx = px - c
            dy = py - c
            sdf = _squircle_sdf(dx, dy, half, corner)
            if sdf > 1.5:
                continue

            alpha = max(0.0, min(1.0, 0.85 - sdf))
            u = (dx / half + 1.0) * 0.5
            v = (dy / half + 1.0) * 0.5

            # Deep obsidian titanium base with sapphire/violet diagonal sheen
            r = _lerp(14.0, 26.0, u * 0.6 + v * 0.4)
            g = _lerp(18.0, 32.0, u * 0.5 + (1.0 - v) * 0.5)
            b = _lerp(30.0, 56.0, u * 0.7 + v * 0.3)

            # Top-left sapphire ambient glow + bottom-right violet-coral accent
            d1 = math.hypot(u - 0.22, v - 0.20)
            g1 = math.exp(-d1 * d1 * 5.2)
            r += g1 * 16.0
            g += g1 * 115.0
            b += g1 * 210.0

            d2 = math.hypot(u - 0.82, v - 0.82)
            g2 = math.exp(-d2 * d2 * 4.8)
            r += g2 * 135.0
            g += g2 * 48.0
            b += g2 * 175.0

            # Concentric iridescent optical aperture ring
            dist = math.hypot(dx, dy)
            ring_r = size * 0.285
            ring_d = abs(dist - ring_r)
            if ring_d < 3.5:
                ring_w = max(0.0, 1.0 - ring_d / 3.5) ** 1.4
                ang = (math.atan2(dy, dx) + math.pi) / (2.0 * math.pi)
                # Smooth multi-stop prism along angle
                pr = 120.0 + 115.0 * math.sin(ang * 2.0 * math.pi + 0.4)
                pg = 165.0 + 75.0 * math.sin(ang * 2.0 * math.pi + 2.3)
                pb = 235.0 + 20.0 * math.cos(ang * 2.0 * math.pi)
                mix = ring_w * 0.72
                r = _lerp(r, pr, mix)
                g = _lerp(g, pg, mix)
                b = _lerp(b, pb, mix)

            # Crisp 4-point Lumina prism star in center
            adx = abs(dx)
            ady = abs(dy)
            star_r = size * 0.205
            # Super-star curve: (|x|/a)^0.58 + (|y|/a)^0.58 <= 1
            if adx < star_r and ady < star_r:
                sval = ((adx / star_r) ** 0.58 + (ady / star_r) ** 0.58)
                if sval < 1.04:
                    star_a = max(0.0, min(1.0, (1.02 - sval) * 14.0))
                    r = _lerp(r, 255.0, star_a)
                    g = _lerp(g, 255.0, star_a)
                    b = _lerp(b, 255.0, star_a)

            # Specular top rim highlight inside squircle
            if -2.0 < sdf <= 0.0 and dy < 0:
                rim_a = max(0.0, (-dy / half)) * 0.28 * (1.0 - abs(sdf) / 2.0)
                r = _lerp(r, 255.0, rim_a)
                g = _lerp(g, 255.0, rim_a)
                b = _lerp(b, 255.0, rim_a)

            idx = (py * size + px) * 4
            buf[idx] = _clamp8(r)
            buf[idx + 1] = _clamp8(g)
            buf[idx + 2] = _clamp8(b)
            buf[idx + 3] = _clamp8(alpha * 255.0)

    png_bytes = _encode_png(size, size, bytes(buf))
    # ICO header (1 image, PNG payload for 256x256 -> width/height byte = 0)
    ico_hdr = struct.pack("<HHH", 0, 1, 1)
    ico_entry = struct.pack("<BBBBHHII", 0, 0, 0, 0, 1, 32, len(png_bytes), 22)
    with open(out_path, "wb") as f:
        f.write(ico_hdr + ico_entry + png_bytes)


if __name__ == "__main__":
    target = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico")
    make_daixiu_ico(target, 256)
    print(f"Generated {target} ({os.path.getsize(target)} bytes)")

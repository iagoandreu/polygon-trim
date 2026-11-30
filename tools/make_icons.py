"""Generate the toolbar icon.

The icon is a block with a polygon outline across it and the trimmed region in red,
the same red as the viewport preview. Rendered at 8x and downsampled so it survives
16 px. The outline nodes are disc meshes drawn by pt_core (a point image is scaled
2x and blurred on a 200 % display), and the cursor is never changed.

    py -3.10 tools/make_icons.py
"""
import os

from PIL import Image, ImageDraw

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   'resources', 'PolygonTrim')

BODY_FILL = (206, 213, 221, 255)
BODY_EDGE = (92, 104, 118, 255)
RED = (230, 30, 30, 200)
LINE = (255, 200, 0, 255)
NODE = (255, 255, 255, 255)
NODE_EDGE = (40, 40, 40, 255)


def icon(size):
    S = size * 8
    img = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img, 'RGBA')
    w = max(1, int(S * 0.024))
    front = [(S * 0.08, S * 0.36), (S * 0.66, S * 0.36), (S * 0.66, S * 0.92), (S * 0.08, S * 0.92)]
    top = [(S * 0.08, S * 0.36), (S * 0.34, S * 0.12), (S * 0.92, S * 0.12), (S * 0.66, S * 0.36)]
    side = [(S * 0.66, S * 0.36), (S * 0.92, S * 0.12), (S * 0.92, S * 0.68), (S * 0.66, S * 0.92)]
    for poly in (front, top, side):
        d.polygon(poly, fill=BODY_FILL)
        for i in range(4):
            d.line([poly[i], poly[(i + 1) % 4]], fill=BODY_EDGE, width=w)
    outline = [(S * 0.20, S * 0.50), (S * 0.50, S * 0.44), (S * 0.58, S * 0.70),
               (S * 0.36, S * 0.84), (S * 0.16, S * 0.72)]
    d.polygon(outline, fill=RED)
    for i in range(len(outline)):
        d.line([outline[i], outline[(i + 1) % len(outline)]], fill=LINE, width=w)
    r = S * 0.045
    for x, y in outline:
        d.rectangle([x - r, y - r, x + r, y + r], fill=NODE, outline=NODE_EDGE, width=max(1, w // 2))
    return img


BLACK = (20, 20, 20, 255)


def main():
    os.makedirs(OUT, exist_ok=True)
    for size in (16, 32, 64):
        path = os.path.join(OUT, '%dx%d.png' % (size, size))
        icon(size).resize((size, size), Image.LANCZOS).save(path)
        print('wrote %s' % path)


if __name__ == '__main__':
    main()

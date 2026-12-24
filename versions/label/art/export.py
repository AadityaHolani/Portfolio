"""Turn the rendered PNGs into the page's WebP files: python export.py <render-dir> <site/img/label>

The contact shadow is faded to nothing at the edges of the frame, so no rectangle shows on the band.
"""
import sys
from pathlib import Path

from PIL import Image, ImageChops

for f in sorted(Path(sys.argv[1]).glob('*.png')):
    im = Image.open(f).convert('RGBA')
    w, h = im.size
    m = int(w * 0.07)
    ramp = lambda i, n: min(255, int(255 * (min(i, n - 1 - i) / m) ** 1.5))
    x, y = Image.new('L', (w, 1)), Image.new('L', (1, h))
    x.putdata([ramp(i, w) for i in range(w)])
    y.putdata([ramp(i, h) for i in range(h)])
    fade = ImageChops.multiply(x.resize((w, h)), y.resize((w, h)))
    a = im.getchannel('A')
    # Only the soft shadow fades; solid objects keep their full alpha
    im.putalpha(Image.composite(a, ImageChops.multiply(a, fade), a.point(lambda v: 255 if v > 235 else 0)))
    im.save(Path(sys.argv[2]) / f'{f.stem}.webp', 'WEBP', quality=86, alpha_quality=90, method=6)
    print(f.stem, im.size)

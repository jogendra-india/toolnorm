"""Draw docs/demo.gif from the real output of ``toolnorm demo``. Needs Pillow.

python docs/make_demo_gif.py path/to/DejaVuSansMono.ttf path/to/DejaVuSansMono-Bold.ttf
"""

from __future__ import annotations

import io
import re
import sys
from contextlib import redirect_stdout
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from toolnorm.demo import play

SIZE, LINE, PAD = 22, 31, 34
COLORS = {"": "#d6dbe4", "1": "#ffffff", "2": "#8b95a7", "32": "#6fd08c", "33": "#f5b84b"}


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def main() -> None:
    fonts = {bold: ImageFont.truetype(sys.argv[1 + bold], SIZE) for bold in (False, True)}
    out = Terminal()
    with redirect_stdout(out):
        play(pause=False)
    lines = ["\033[1m$ toolnorm demo\033[0m", *out.getvalue().rstrip().split("\n")]
    plain = [re.sub(r"\033\[\d+m", "", line) for line in lines]
    cell = fonts[False].getlength("M")
    width = int(max(map(len, plain)) * cell) + 2 * PAD
    size = (width, len(lines) * LINE + 2 * PAD)

    # One frame per block: a scene's title and result first, then the verdict.
    stops = [1, 4]
    for i, line in enumerate(plain):
        if re.match(r"\d\. ", line):
            stops += [i + 2, next((j for j in range(i, len(plain)) if not plain[j]), len(plain))]
    stops.append(len(lines))
    frames, times = [], []
    for number, stop in enumerate(stops):
        image = Image.new("RGB", size, "#14181f")
        draw = ImageDraw.Draw(image)
        for row, line in enumerate(lines[:stop]):
            x, style = float(PAD), ""
            for part in re.split(r"(\033\[\d+m)", line):
                if code := re.fullmatch(r"\033\[(\d+)m", part):
                    style = "" if code[1] == "0" else code[1]
                    continue
                draw.text((x, PAD + row * LINE), part, COLORS[style], fonts[style == "1"])
                x += len(part) * cell
        frames.append(image.quantize(32, dither=Image.Dither.NONE))
        last = number == len(stops) - 1
        times.append(9000 if last else 700 if number == 0 else 1500 if number % 2 == 0 else 2600)
    target = Path(__file__).with_name("demo.gif")
    frames[0].save(
        target, save_all=True, append_images=frames[1:], duration=times, loop=0, optimize=True
    )
    print(target, size, len(frames), "frames", target.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()

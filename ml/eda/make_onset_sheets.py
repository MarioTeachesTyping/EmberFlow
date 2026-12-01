"""One image per onset fire with its frames in a grid, to find when smoke first shows up.

    .venv\\Scripts\\python ml\\eda\\make_onset_sheets.py [--force] [--workers 8]

Covers 1 min before to 20 min after ignition. Also writes an index.html to scroll through them.
"""

from __future__ import annotations

import argparse
import html
import time
from multiprocessing import Pool
from pathlib import Path

import pandas as pd
from figlib_eda import parse_frame_name
from paths import EDA_OUTPUTS, FIGLIB_DIR, ONSET_LABELS
from PIL import Image, ImageDraw, ImageFont

OUT = EDA_OUTPUTS / "onset_sheets"

MIN_OFFSET_S, MAX_OFFSET_S = -60, 1200
THUMB_WIDTH = 640
SHEET_COLUMNS = 4
CAPTION_HEIGHT = 40
FONT_CHOICES = ("arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf")


def caption_font() -> ImageFont.ImageFont:
    """The first installed font from FONT_CHOICES, or Pillow's default."""
    for font_name in FONT_CHOICES:
        try:
            return ImageFont.truetype(font_name, 30)
        except OSError:
            pass
    return ImageFont.load_default()


def sequence_frames(sequence_id: str) -> list[tuple[int, Path]]:
    """The fire's frames from -1 to +20 min, in time order."""
    frames = []
    for path in (FIGLIB_DIR / sequence_id).rglob("*.jp*g"):
        parsed_name = parse_frame_name(path.name)
        if parsed_name and MIN_OFFSET_S <= parsed_name["offset_s"] <= MAX_OFFSET_S:
            frames.append((parsed_name["offset_s"], path))
    return sorted(frames)


def thumbnail(path: Path) -> Image.Image:
    """Shrink a frame to THUMB_WIDTH wide, keeping its shape."""
    image = Image.open(path)
    image.draft("RGB", (THUMB_WIDTH, THUMB_WIDTH))
    image = image.convert("RGB")
    height = round(image.height * THUMB_WIDTH / image.width)
    return image.resize((THUMB_WIDTH, height), Image.BILINEAR)


def make_sheet(sequence_id: str) -> tuple[str, int, str | None]:
    """Save one fire's contact sheet. Returns (id, frame count, error or None)."""
    frames = sequence_frames(sequence_id)
    if not frames:
        return sequence_id, 0, "no frames in window"
    thumbnails = [(offset, thumbnail(path)) for offset, path in frames]

    cell_height = max(image.height for _, image in thumbnails) + CAPTION_HEIGHT
    row_count = -(-len(thumbnails) // SHEET_COLUMNS)
    sheet = Image.new("RGB", (SHEET_COLUMNS * THUMB_WIDTH, row_count * cell_height), "white")
    draw, font = ImageDraw.Draw(sheet), caption_font()
    for position, (offset, image) in enumerate(thumbnails):
        x = (position % SHEET_COLUMNS) * THUMB_WIDTH
        y = (position // SHEET_COLUMNS) * cell_height
        color = "black" if offset < 0 else "firebrick"
        draw.text((x + 8, y + 4), f"{offset:+d} s", fill=color, font=font)
        sheet.paste(image, (x, y + CAPTION_HEIGHT))
    sheet.save(OUT / f"{sequence_id}.jpg", quality=85)
    return sequence_id, len(thumbnails), None


def write_index(results: list[tuple[str, int, str | None]]) -> None:
    """Write index.html: a list of fires, then every sheet."""
    parts = [
        "<!doctype html><html><head><meta charset='utf-8'><title>Onset sheets</title>",
        "<style>body{font-family:sans-serif;margin:16px;background:#fafafa}"
        "img{max-width:100%;height:auto;border:1px solid #ccc}h2{margin-top:40px}</style>",
        "</head><body><h1>FIgLib onset contact sheets</h1>",
        f"<p>Frames from {MIN_OFFSET_S:+d} s to {MAX_OFFSET_S:+d} s around ignition. "
        "Captions are the filename offset; red = at/after ignition. Fill "
        "<code>first_visible_offset_s</code> in ml/eda/labels/onset_labels.csv.</p><ol>",
    ]
    for sequence_id, _, _ in results:
        safe_id = html.escape(sequence_id)
        parts.append(f"<li><a href='#{safe_id}'>{safe_id}</a></li>")
    parts.append("</ol>")
    for number, (sequence_id, frame_count, error) in enumerate(results, 1):
        safe_id = html.escape(sequence_id)
        parts.append(f"<h2 id='{safe_id}'>{number}. {safe_id} ({frame_count} frames)</h2>")
        if error:
            parts.append(f"<p>{html.escape(error)}</p>")
        else:
            parts.append(f"<img loading='lazy' src='{safe_id}.jpg' alt='{safe_id}'>")
    parts.append("</body></html>")
    (OUT / "index.html").write_text("\n".join(parts), encoding="utf-8")


def main() -> None:
    """Build any missing contact sheets (all of them with --force) and the index."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="rebuild sheets that already exist")
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()

    started = time.time()
    OUT.mkdir(parents=True, exist_ok=True)
    sequence_ids = list(pd.read_csv(ONSET_LABELS, dtype=str)["sequence_id"])
    to_build = [
        sequence_id
        for sequence_id in sequence_ids
        if args.force or not (OUT / f"{sequence_id}.jpg").exists()
    ]
    with Pool(args.workers) as pool:
        built = {result[0]: result for result in pool.imap_unordered(make_sheet, to_build)}

    results = [
        built.get(sequence_id) or (sequence_id, len(sequence_frames(sequence_id)), None)
        for sequence_id in sequence_ids
    ]
    write_index(results)

    on_disk_count = sum(1 for sequence_id in sequence_ids if (OUT / f"{sequence_id}.jpg").exists())
    for sequence_id, _, error in results:
        if error:
            print(f"  FAILED {sequence_id}: {error}")
    print(
        f"sheets on disk: {on_disk_count}/{len(sequence_ids)} (built this run: {len(to_build)}) "
        f"in {time.time() - started:.1f} s -> {OUT}"
    )


if __name__ == "__main__":
    main()

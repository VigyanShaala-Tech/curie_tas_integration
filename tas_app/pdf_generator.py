"""
PDF generation for TAS submissions.

Uses reportlab to embed the template background image and overlay
student-filled field values at the correct percentage-based positions.

Layout contract (must stay aligned with frontend-app-template-assignment
src/tas/utils/fieldLayout.ts and FieldOverlay.tsx):

- Coordinates: field_positions as top-left percentages of image_width x image_height
- Font size: field.fontSize ?? max(10, min(20, fieldHeightPx * 0.6))
- Padding: 2px (content inset); do not copy overlay UI borders into the PDF
- Line-height: 1.3
- Color: #111827
- Weight: 400 (regular)
- Wrapping: white-space:pre-wrap; overflow-wrap:anywhere; word-break:break-word
- Overflow: hidden via INVISIBLE clip only (clipPath stroke=0, fill=0; never paint a field rect)
- Font: bundled Liberation Sans Regular (Arial-metric). Host OS fonts are
  recovery-only if the bundled TTF is missing.
"""

import io
import math
import logging
from pathlib import Path

from django.core.files.base import ContentFile
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas

logger = logging.getLogger(__name__)

# Inspected frontend values from fieldLayout.ts
FIELD_TEXT_PADDING_PX = 2
MIN_FIELD_FONT_SIZE = 1
FIELD_TEXT_LINE_HEIGHT = 1.3
FIELD_TEXT_COLOR_RGB = (0.067, 0.094, 0.153)  # #111827
FIELD_FONT_NAME = "TASFieldFont"
BUNDLED_FONT_FILENAME = "LiberationSans-Regular.ttf"
BUNDLED_FONT_PATH = Path(__file__).resolve().parent / "fonts" / BUNDLED_FONT_FILENAME
_HELVETICA_FALLBACK = "Helvetica"

_registered_font_name = None

def bundled_font_path():
    """Absolute path to the project-controlled Liberation Sans Regular TTF."""
    return BUNDLED_FONT_PATH

def resolve_field_font_size(field, field_height_px):
    """
    Match frontend resolveFieldFontSize / calculateFontSize.

    Compute in frontend/image CSS pixels: field.fontSize when set;
    otherwise max(10, min(20, field_height_px * 0.6)).
    Convert the result to PDF units with frontend_px_to_pdf().
    """
    explicit = field.get("fontSize") if isinstance(field, dict) else None
    if explicit is not None and explicit != "":
        try:
            return float(explicit)
        except (TypeError, ValueError):
            pass
    return max(10.0, min(20.0, float(field_height_px) * 0.6))

def image_to_pdf_scale(image_size, page_size):
    """Isotropic scale from template image pixels to PDF page units."""
    image_size = float(image_size)
    if image_size <= 0:
        return 1.0
    return float(page_size) / image_size

def frontend_px_to_pdf(px, scale):
    """Convert a frontend CSS-px length into PDF units using page/image scale."""
    return float(px) * float(scale)

def _recovery_font_paths():
    """System TTFs used only when the bundled font cannot be loaded."""
    return (
        Path(r"C:\Windows\Fonts\arial.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
        Path("/usr/share/fonts/truetype/msttcorefonts/Arial.ttf"),
        Path("/usr/share/fonts/truetype/msttcorefonts/arial.ttf"),
    )

def get_field_font_name():
    """
    Register and return the PDF field font name.

    Normal path: bundled LiberationSans-Regular.ttf as TASFieldFont.
    Recovery: system TTF, then ReportLab Helvetica, with a warning.
    """
    global _registered_font_name
    if _registered_font_name:
        return _registered_font_name

    bundled = bundled_font_path()
    if bundled.is_file():
        pdfmetrics.registerFont(TTFont(FIELD_FONT_NAME, str(bundled)))
        _registered_font_name = FIELD_FONT_NAME
        return _registered_font_name

    logger.warning(
        "Bundled TAS PDF font missing at %s; using recovery font path",
        bundled,
    )
    for path in _recovery_font_paths():
        if path.is_file():
            try:
                pdfmetrics.registerFont(TTFont(FIELD_FONT_NAME, str(path)))
                _registered_font_name = FIELD_FONT_NAME
                logger.warning("Registered recovery PDF font from %s", path)
                return _registered_font_name
            except Exception:  # noqa: BLE001
                logger.warning("Failed to register recovery PDF font %s", path, exc_info=True)

    logger.warning("Falling back to ReportLab Helvetica for TAS PDF fields")
    _registered_font_name = _HELVETICA_FALLBACK
    return _registered_font_name

def _break_overlong_token(token, font_name, font_size, max_width):
    """Split a token that is wider than the box (overflow-wrap: anywhere)."""
    if max_width <= 0:
        return [token] if token else [""]

    chunks = []
    current = ""
    for char in token:
        trial = current + char
        if current and pdfmetrics.stringWidth(trial, font_name, font_size) > max_width:
            chunks.append(current)
            current = char
        else:
            current = trial
    if current:
        chunks.append(current)
    return chunks or [""]

def wrap_field_text(text, font_name, font_size, max_width):
    """
    Wrap text like FieldOverlay / print HTML:

    white-space: pre-wrap (preserve newlines)
    wrap on spaces first; mid-word break when a token exceeds max_width
    (overflow-wrap: anywhere / word-break: break-word).
    """
    lines = []
    # str.split("\n") keeps empty paragraphs from consecutive newlines.
    for paragraph in (text or "").split("\n"):
        lines.extend(_wrap_paragraph(paragraph, font_name, font_size, max_width))
    return lines

def _wrap_paragraph(paragraph, font_name, font_size, max_width):
    if paragraph == "":
        return [""]
    if max_width <= 0:
        return [paragraph]

    words = paragraph.split(" ")
    lines = []
    current = None

    for word in words:
        if current is None:
            candidate = word
        else:
            candidate = current + " " + word

        if pdfmetrics.stringWidth(candidate, font_name, font_size) <= max_width:
            current = candidate
            continue

        if current is not None:
            lines.append(current)
            current = None

        if pdfmetrics.stringWidth(word, font_name, font_size) <= max_width:
            current = word
            continue

        chunks = _break_overlong_token(word, font_name, font_size, max_width)
        lines.extend(chunks[:-1])
        current = chunks[-1]

    if current is not None:
        lines.append(current)
    elif not lines:
        lines.append("")
    return lines

def text_fits_in_box(text, font_name, font_size, width, height):
    """
    True when every wrapped line is drawn by _draw_text_in_box.

    Uses the same wrap and baseline walk as drawing. A line whose glyph
    width still exceeds the box (unbreakable character) does not fit.
    """
    if not text:
        return True
    if width <= 0 or height <= 0 or font_size <= 0:
        return False

    lines = wrap_field_text(text, font_name, font_size, width)
    line_height = font_size * FIELD_TEXT_LINE_HEIGHT
    current_y = height - font_size
    for line in lines:
        if current_y < 0:
            return False
        if pdfmetrics.stringWidth(line, font_name, font_size) > width:
            return False
        current_y -= line_height
    return True

def resolve_fitting_font_size(text, font_name, base_font_size_px, content_width, content_height, scale):
    """
    Largest CSS-px size from 1 through base_font_size_px that fits.

    Measurement is in PDF units via frontend_px_to_pdf, matching
    _draw_text_in_box. The returned value is still CSS px. It is never
    larger than base_font_size_px. Empty text keeps the base size.
    """
    base = float(base_font_size_px)
    if not text:
        return base
    if not (base > MIN_FIELD_FONT_SIZE):
        return base

    def fits_px(size_px):
        return text_fits_in_box(
            text,
            font_name,
            frontend_px_to_pdf(size_px, scale),
            content_width,
            content_height,
        )

    if fits_px(base):
        return base

    floored = int(math.floor(base))
    hi = floored - 1 if floored >= base else floored
    if hi < MIN_FIELD_FONT_SIZE:
        return float(MIN_FIELD_FONT_SIZE)

    lo = MIN_FIELD_FONT_SIZE
    best = MIN_FIELD_FONT_SIZE
    while lo <= hi:
        mid = (lo + hi) // 2
        if fits_px(mid):
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return float(best)


def _draw_text_in_box(c, text, x, y, width, height, font_size, font_name, page_y_range=None):
    """
    Draw wrapped text inside a box and clip overflow without painting the box.

    x, y is bottom-left of the content box in reportlab coordinates.
    clipPath must use stroke=0, fill=0 so the rectangle is not filled/stroked.
    """
    c.saveState()
    clip_path = c.beginPath()
    clip_path.rect(x, y, width, height)
    # Invisible clip only. fill=1 would paint the field (black by default).
    c.clipPath(clip_path, stroke=0, fill=0)

    c.setFillColorRGB(*FIELD_TEXT_COLOR_RGB)
    c.setFont(font_name, font_size)

    lines = wrap_field_text(text, font_name, font_size, width)
    line_height = font_size * FIELD_TEXT_LINE_HEIGHT
    current_y = y + height - font_size
    for line in lines:
        if current_y < y:
            break
        if page_y_range is None or (
            current_y + font_size > page_y_range[0]
            and current_y - font_size * 0.25 < page_y_range[1]
        ):
            c.drawString(x, current_y, line)
        current_y -= line_height

    c.restoreState()

def worksheet_page_boxes(width, height, artwork_size, field_positions):
    """Return (left, top, width, height) boxes in the original worksheet coordinates."""
    art_width, art_height = artwork_size
    a4_heights = (art_height / art_width) / (A4[1] / A4[0])
    count = round(a4_heights)
    # Stacked worksheet artwork has an integral number of A4 heights up to
    # raster rounding. Keep custom aspect-ratio templates on their usual page.
    if count < 2 or abs(a4_heights - count) > 0.02 * count:
        return [(0, 0, width, height)]

    # Match the existing canvas's centered, contained artwork. Trim horizontal
    # letterboxing so legacy SWOT artwork prints at full A4 size.
    fit = min(width / art_width, height / art_height)
    drawn_width, drawn_height = art_width * fit, art_height * fit
    art_left = (width - drawn_width) / 2
    art_top = (height - drawn_height) / 2
    left, right = art_left, art_left + drawn_width
    for pos in field_positions.values():
        x = float(pos.get("x") or 0)
        field_right = x + float(pos.get("width") or 0)
        left = min(left, max(0, x / 100 * width))
        right = max(right, min(width, field_right / 100 * width))

    boundaries = [0]
    boundaries.extend(art_top + drawn_height * index / count for index in range(1, count))
    boundaries.append(height)
    return [(left, top, right - left, bottom - top) for top, bottom in zip(boundaries, boundaries[1:])]


def _draw_fields(c, template, form_data, width, height, page_y_range):
    # ReportLab uses bottom-left coordinates. The editor uses top-left percentages.
    font_name = get_field_font_name()
    padding = FIELD_TEXT_PADDING_PX
    field_positions = template.field_positions or {}
    for field in template.fields or []:
        field_id = field.get("id")
        value = form_data.get(field_id, "")
        if not value or not field_id:
            continue

        pos = field_positions.get(field_id)
        if not pos:
            continue

        x = (float(pos.get("x") or 0) / 100.0) * width
        y_top = (float(pos.get("y") or 0) / 100.0) * height
        w = (float(pos.get("width") or 0) / 100.0) * width
        h = (float(pos.get("height") or 0) / 100.0) * height
        if w <= 0 or h <= 0:
            continue

        y_bottom = height - y_top - h
        if page_y_range and (y_bottom >= page_y_range[1] or y_bottom + h <= page_y_range[0]):
            continue
        content_width = max(0.0, w - padding * 2)
        content_height = max(0.0, h - padding * 2)
        # These coordinates are still in worksheet pixels. Each page scales
        # its canvas afterwards, so measure against the whole field at scale 1.
        font_size = resolve_fitting_font_size(
            value, font_name, resolve_field_font_size(field, h), content_width, content_height, 1.0,
        )
        _draw_text_in_box(
            c, value, x + padding, y_bottom + padding,
            content_width, content_height, font_size, font_name, page_y_range,
        )


def generate_submission_pdf(submission, dest_field="pdf"):
    """Save the official or preview PDF using the worksheet's original page breaks."""
    if dest_field not in ("pdf", "preview_pdf"):
        raise ValueError("dest_field must be 'pdf' or 'preview_pdf'")

    template = submission.template_block.template
    width = float(template.image_width or 794)
    height = float(template.image_height or 1123)
    image = None
    artwork_size = (width, height)
    if template.image:
        try:
            image = ImageReader(template.image.path)
            artwork_size = image.getSize()
            image.getRGBData()
        except Exception:
            image = None
            logger.warning("PDF background image missing or unreadable for submission %s", submission.id)

    boxes = worksheet_page_boxes(width, height, artwork_size, template.field_positions or {})
    paginated = len(boxes) > 1
    page_width, page_height = A4 if paginated else (width, height)
    buffer = io.BytesIO()
    c = rl_canvas.Canvas(buffer, pagesize=(page_width, page_height))
    for left, top, box_width, box_height in boxes:
        bottom = height - top - box_height
        scale = min(page_width / box_width, page_height / box_height)
        c.saveState()
        c.translate((page_width - box_width * scale) / 2, (page_height - box_height * scale) / 2)
        c.scale(scale, scale)
        c.translate(-left, -bottom)
        clip = c.beginPath()
        clip.rect(left, bottom, box_width, box_height)
        c.clipPath(clip, stroke=0, fill=0)
        if image:
            c.drawImage(image, 0, 0, width=width, height=height, preserveAspectRatio=True, anchor="c")
        _draw_fields(
            c, template, submission.form_data or {}, width, height,
            (bottom, bottom + box_height) if paginated else None,
        )
        c.restoreState()
        c.showPage()
    c.save()
    buffer.seek(0)

    if dest_field == "preview_pdf":
        file_name = f"preview_{submission.id}.pdf"
    else:
        file_name = f"submission_{submission.id}_v{submission.version_number}.pdf"

    getattr(submission, dest_field).save(file_name, ContentFile(buffer.read()), save=True)
    return file_name

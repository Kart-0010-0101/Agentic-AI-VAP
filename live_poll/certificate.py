"""Generate single-font (EB Garamond) landscape A4 PDF certificates for participation and Top-3 winners."""

from __future__ import annotations

import io
import math
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

FONTS_DIR = Path(__file__).resolve().parent / "fonts"
_FONTS_REGISTERED = False

FONT_REG = "EBGaramond-Regular"
FONT_BOLD = "EBGaramond-Bold"
FONT_ITALIC = "EBGaramond-Italic"

WORKSHOP_TITLE = "Engineering Autonomous Agentic AI Systems with Vector RAG Memory"
WORKSHOP_DESC_LINE1 = "for successfully participating in and completing the"
WORKSHOP_DESC_LINE2 = "5-Day Value Added Program,"
WORKSHOP_DESC_LINE3 = (
    "demonstrating practical proficiency in autonomous control loops, "
    "fault-tolerant tools, and semantic memory."
)


def _ensure_fonts() -> tuple[str, str, str]:
    global _FONTS_REGISTERED
    if not _FONTS_REGISTERED:
        reg_p = FONTS_DIR / "EBGaramond-Regular.ttf"
        bold_p = FONTS_DIR / "EBGaramond-Bold.ttf"
        ital_p = FONTS_DIR / "EBGaramond-Italic.ttf"
        if reg_p.is_file() and bold_p.is_file() and ital_p.is_file():
            pdfmetrics.registerFont(TTFont(FONT_REG, str(reg_p)))
            pdfmetrics.registerFont(TTFont(FONT_BOLD, str(bold_p)))
            pdfmetrics.registerFont(TTFont(FONT_ITALIC, str(ital_p)))
            _FONTS_REGISTERED = True
        else:
            return "Times-Roman", "Times-Bold", "Times-Italic"
    return FONT_REG, FONT_BOLD, FONT_ITALIC


def _make_circular_avatar(photo_bytes: bytes | None, initials: str, ring_hex: str, size: int = 380) -> bytes:
    """Create a crisp circular portrait PNG with double metallic ring, or clean ivory-navy monogram."""
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    mask = Image.new("L", (size, size), 0)
    mdraw = ImageDraw.Draw(mask)
    pad = 16
    mdraw.ellipse((pad, pad, size - pad, size - pad), fill=255)

    if photo_bytes:
        try:
            src = Image.open(io.BytesIO(photo_bytes)).convert("RGBA")
            w, h = src.size
            side = min(w, h)
            left = (w - side) // 2
            top = (h - side) // 2
            cropped = src.crop((left, top, left + side, top + side)).resize(
                (size - 2 * pad, size - 2 * pad), Image.Resampling.LANCZOS
            )
            layer = Image.new("RGBA", (size, size), (255, 255, 255, 0))
            layer.paste(cropped, (pad, pad))
            out.paste(layer, (0, 0), mask)
        except Exception:
            photo_bytes = None

    if not photo_bytes:
        bg = Image.new("RGBA", (size, size), (235, 241, 249, 255))
        out.paste(bg, (0, 0), mask)

    draw = ImageDraw.Draw(out)
    r = int(ring_hex[1:3], 16)
    g = int(ring_hex[3:5], 16)
    b = int(ring_hex[5:7], 16)
    # Outer metallic accent ring + crisp ivory ring + fine navy inner ring
    draw.ellipse((4, 4, size - 4, size - 4), outline=(r, g, b, 255), width=7)
    draw.ellipse((13, 13, size - 13, size - 13), outline=(252, 251, 246, 255), width=5)
    draw.ellipse((pad, pad, size - pad, size - pad), outline=(16, 36, 70, 220), width=3)

    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def _tier_palette(rank: int | None) -> dict[str, str]:
    if rank == 1:
        return {
            "primary": "#102446",
            "accent": "#A67312",
            "accent_dark": "#7C5208",
            "accent_soft": "#FBF3DC",
            "ribbon_fill": "#A67312",
            "ribbon_text": "#FFFDF7",
            "heading": "CERTIFICATE OF EXCELLENCE",
            "ribbon": "FIRST PLACE WINNER   ·   GOLD DISTINCTION",
            "seal_label": "1ST PLACE",
        }
    if rank == 2:
        return {
            "primary": "#102446",
            "accent": "#526277",
            "accent_dark": "#334155",
            "accent_soft": "#EEF2F7",
            "ribbon_fill": "#475569",
            "ribbon_text": "#FFFFFF",
            "heading": "CERTIFICATE OF EXCELLENCE",
            "ribbon": "SECOND PLACE WINNER   ·   SILVER HONOURS",
            "seal_label": "2ND PLACE",
        }
    if rank == 3:
        return {
            "primary": "#102446",
            "accent": "#9A4319",
            "accent_dark": "#742E0E",
            "accent_soft": "#FBEDE5",
            "ribbon_fill": "#9A4319",
            "ribbon_text": "#FFFDF9",
            "heading": "CERTIFICATE OF EXCELLENCE",
            "ribbon": "THIRD PLACE WINNER   ·   BRONZE HONOURS",
            "seal_label": "3RD PLACE",
        }
    return {
        "primary": "#102446",
        "accent": "#B37A1E",
        "accent_dark": "#85570F",
        "accent_soft": "#F9F3E4",
        "ribbon_fill": "#102446",
        "ribbon_text": "#FCFBF6",
        "heading": "CERTIFICATE OF ACHIEVEMENT",
        "ribbon": "PARTICIPATION   ·   TECHNICAL EVALUATION",
        "seal_label": "EVAL SCORE",
    }


def _draw_diamond(c: canvas.Canvas, x: float, y: float, r: float, fill_col, stroke_col=None, lw: float = 0.8) -> None:
    p = c.beginPath()
    p.moveTo(x, y + r)
    p.lineTo(x + r, y)
    p.lineTo(x, y - r)
    p.lineTo(x - r, y)
    p.close()
    c.setFillColor(fill_col)
    if stroke_col is not None:
        c.setStrokeColor(stroke_col)
        c.setLineWidth(lw)
        c.drawPath(p, fill=1, stroke=1)
    else:
        c.drawPath(p, fill=1, stroke=0)


def _draw_five_star(c: canvas.Canvas, cx: float, cy: float, r_outer: float, r_inner: float, fill_col) -> None:
    p = c.beginPath()
    for i in range(10):
        ang = math.radians(90 + i * 36)
        rad = r_outer if i % 2 == 0 else r_inner
        px = cx + rad * math.cos(ang)
        py = cy + rad * math.sin(ang)
        if i == 0:
            p.moveTo(px, py)
        else:
            p.lineTo(px, py)
    p.close()
    c.setFillColor(fill_col)
    c.drawPath(p, fill=1, stroke=0)


def _draw_ornate_divider(c: canvas.Canvas, cx: float, y: float, half_w: float, line_col, accent_col) -> None:
    c.setStrokeColor(line_col)
    c.setLineWidth(0.75)
    c.line(cx - half_w, y, cx - 14, y)
    c.line(cx + 14, y, cx + half_w, y)
    _draw_diamond(c, cx, y, 4.2, accent_col)
    _draw_diamond(c, cx - 10, y, 2.0, line_col)
    _draw_diamond(c, cx + 10, y, 2.0, line_col)


def _draw_corner_flourish(
    c: canvas.Canvas,
    x: float,
    y: float,
    sx: int,
    sy: int,
    navy,
    accent,
) -> None:
    """Draw symmetric geometric corner sash + nested diamond medallion."""
    # Diagonal corner triangle sash tucked inside outer border
    p = c.beginPath()
    p.moveTo(x, y)
    p.lineTo(x + sx * 42, y)
    p.lineTo(x, y + sy * 42)
    p.close()
    c.setFillColor(navy)
    c.drawPath(p, fill=1, stroke=0)

    # Inner metallic accent stripe along the diagonal
    p2 = c.beginPath()
    p2.moveTo(x + sx * 24, y)
    p2.lineTo(x + sx * 30, y)
    p2.lineTo(x, y + sy * 30)
    p2.lineTo(x, y + sy * 24)
    p2.close()
    c.setFillColor(accent)
    c.drawPath(p2, fill=1, stroke=0)

    # Small ivory diamond inside the corner
    _draw_diamond(c, x + sx * 11, y + sy * 11, 3.6, colors.HexColor("#FCFBF6"))


def _draw_swallowtail_ribbon(
    c: canvas.Canvas,
    cx: float,
    y_center: float,
    width: float,
    height: float,
    fill_col,
    fold_col,
    border_col,
    text: str,
    text_col,
    font_name: str,
    show_stars: bool,
) -> None:
    """Draw a classic notched swallowtail ribbon banner with folded end tails."""
    half_w = width / 2.0
    half_h = height / 2.0
    tail_ext = 20.0
    tail_drop = 4.0
    notch = 9.0

    # Left & right recessed ribbon tails
    for sign in (-1, 1):
        p = c.beginPath()
        bx = cx + sign * (half_w - 8)
        tx = cx + sign * (half_w + tail_ext)
        top_y = y_center + half_h - tail_drop
        bot_y = y_center - half_h - tail_drop
        mid_y = (top_y + bot_y) / 2.0
        p.moveTo(bx, top_y)
        p.lineTo(tx, top_y)
        p.lineTo(tx - sign * notch, mid_y)
        p.lineTo(tx, bot_y)
        p.lineTo(bx, bot_y)
        p.close()
        c.setFillColor(fold_col)
        c.drawPath(p, fill=1, stroke=0)

    # Main centered ribbon plate
    c.setFillColor(fill_col)
    c.setStrokeColor(border_col)
    c.setLineWidth(1.0)
    c.rect(cx - half_w, y_center - half_h, width, height, fill=1, stroke=1)

    # Inner top & bottom gold hairline trim inside ribbon
    c.setStrokeColor(colors.HexColor("#F3E5C2"))
    c.setLineWidth(0.5)
    c.line(cx - half_w + 4, y_center + half_h - 3, cx + half_w - 4, y_center + half_h - 3)
    c.line(cx - half_w + 4, y_center - half_h + 3, cx + half_w - 4, y_center - half_h + 3)

    # Label text
    c.setFillColor(text_col)
    c.setFont(font_name, 10.5)
    c.drawCentredString(cx, y_center - 3.6, text)

    if show_stars:
        star_dx = min(half_w - 18, c.stringWidth(text, font_name, 10.5) / 2.0 + 14)
        star_col = colors.HexColor("#FCECC9")
        _draw_five_star(c, cx - star_dx, y_center, 4.6, 2.0, star_col)
        _draw_five_star(c, cx + star_dx, y_center, 4.6, 2.0, star_col)


def _draw_score_seal(
    c: canvas.Canvas,
    cx: float,
    cy: float,
    score: int,
    grade: str,
    label: str,
    navy,
    accent,
    accent_dark,
    accent_soft,
    f_reg: str,
    f_bold: str,
) -> None:
    """Draw an ornate scalloped official evaluation seal displaying Score & Grade."""
    # Hanging dual V-notched ribbon tails behind bottom of seal
    for sign in (-1, 1):
        p = c.beginPath()
        rx = cx + sign * 14
        p.moveTo(rx - 12, cy - 28)
        p.lineTo(rx + 12, cy - 28)
        p.lineTo(rx + 12 + sign * 4, cy - 75)
        p.lineTo(rx + sign * 2, cy - 66)
        p.lineTo(rx - 12 + sign * 4, cy - 75)
        p.close()
        c.setFillColor(navy if sign < 0 else accent_dark)
        c.setStrokeColor(accent)
        c.setLineWidth(0.7)
        c.drawPath(p, fill=1, stroke=1)

    # Scalloped 28-point rosette polygon
    points = 28
    r_outer = 58.0
    r_inner = 53.0
    rosette = c.beginPath()
    for i in range(points * 2):
        ang = math.radians(i * (360.0 / (points * 2)))
        rad = r_outer if i % 2 == 0 else r_inner
        px = cx + rad * math.cos(ang)
        py = cy + rad * math.sin(ang)
        if i == 0:
            rosette.moveTo(px, py)
        else:
            rosette.lineTo(px, py)
    rosette.close()
    c.setFillColor(accent)
    c.setStrokeColor(accent_dark)
    c.setLineWidth(1.0)
    c.drawPath(rosette, fill=1, stroke=1)

    # Crisp ivory face + inner metallic double ring
    c.setFillColor(colors.HexColor("#FCFBF6"))
    c.setStrokeColor(accent_dark)
    c.setLineWidth(1.1)
    c.circle(cx, cy, 48.0, fill=1, stroke=1)

    c.setFillColor(accent_soft)
    c.setStrokeColor(accent)
    c.setLineWidth(0.8)
    c.circle(cx, cy, 43.5, fill=1, stroke=1)

    # Top seal caption (e.g. "EVAL SCORE" or "1ST PLACE")
    c.setFillColor(accent_dark)
    c.setFont(f_bold, 8.2)
    c.drawCentredString(cx, cy + 25.5, label)

    # Large Score ("86 / 100" with refined two-weight baseline pairing)
    score_main = f"{score}"
    score_denom = "/100"
    main_sz = 26.0 if score < 100 else 23.0
    denom_sz = 11.5
    w_main = c.stringWidth(score_main, f_bold, main_sz)
    w_denom = c.stringWidth(score_denom, f_reg, denom_sz)
    total_w = w_main + 1.5 + w_denom
    start_x = cx - total_w / 2.0

    c.setFillColor(navy)
    c.setFont(f_bold, main_sz)
    c.drawString(start_x, cy - 3.0, score_main)
    c.setFillColor(colors.HexColor("#475569"))
    c.setFont(f_reg, denom_sz)
    c.drawString(start_x + w_main + 1.5, cy - 1.0, score_denom)

    # Delicate horizontal divider inside seal
    c.setStrokeColor(accent)
    c.setLineWidth(0.75)
    c.line(cx - 28, cy - 11.5, cx + 28, cy - 11.5)

    # Grade label at bottom of seal
    c.setFillColor(accent_dark)
    c.setFont(f_bold, 11.5)
    c.drawCentredString(cx, cy - 26.5, f"GRADE {grade}")


def _draw_subtle_watermark(c: canvas.Canvas, cx: float, cy: float) -> None:
    """Draw a very subtle geometric compass watermark behind the diploma body."""
    wm = colors.HexColor("#F2EDE3")
    c.saveState()
    c.setStrokeColor(wm)
    c.setLineWidth(0.85)
    for r in (90, 120, 127):
        c.circle(cx, cy, r, fill=0, stroke=1)
    for i in range(12):
        ang = math.radians(i * 30)
        c.line(
            cx + 90 * math.cos(ang),
            cy + 90 * math.sin(ang),
            cx + 120 * math.cos(ang),
            cy + 120 * math.sin(ang),
        )
    c.restoreState()


def generate_certificate_pdf(
    *,
    name: str,
    usn: str,
    college: str,
    score: int,
    grade: str,
    verification_id: str,
    photo_bytes: bytes | None = None,
    rank: int | None = None,
    issue_date: str | None = None,
) -> bytes:
    """Render an elevated single-font (EB Garamond) landscape A4 PDF certificate."""
    f_reg, f_bold, f_ital = _ensure_fonts()
    pal = _tier_palette(rank)

    w, h = landscape(A4)  # 841.89 x 595.27 pt
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=landscape(A4))
    c.setTitle(f"{pal['heading']} - {name}")

    navy = colors.HexColor(pal["primary"])
    accent = colors.HexColor(pal["accent"])
    accent_dark = colors.HexColor(pal["accent_dark"])
    accent_soft = colors.HexColor(pal["accent_soft"])
    ribbon_fill = colors.HexColor(pal["ribbon_fill"])
    ribbon_text = colors.HexColor(pal["ribbon_text"])
    ink = colors.HexColor("#0B192C")
    slate = colors.HexColor("#334155")
    muted = colors.HexColor("#64748B")
    outer_ivory = colors.HexColor("#F7F4EC")
    inner_ivory = colors.HexColor("#FCFBF7")
    rule_col = colors.HexColor("#CBD5E1")

    cx = w / 2.0

    # 1. Warm ivory outer mat & crisp inner parchment panel
    c.setFillColor(outer_ivory)
    c.rect(0, 0, w, h, fill=1, stroke=0)

    c.setFillColor(inner_ivory)
    c.rect(34, 34, w - 68, h - 68, fill=1, stroke=0)

    # Subtle geometric watermark behind text
    _draw_subtle_watermark(c, cx, h * 0.465)

    # 2. Architectural triple frame (Navy outer + Metallic accent mid + Hairline inner)
    c.setStrokeColor(navy)
    c.setLineWidth(3.0)
    c.rect(20, 20, w - 40, h - 40, fill=0, stroke=1)

    c.setStrokeColor(accent)
    c.setLineWidth(1.2)
    c.rect(28, 28, w - 56, h - 56, fill=0, stroke=1)

    c.setStrokeColor(navy)
    c.setLineWidth(0.5)
    c.rect(34, 34, w - 68, h - 68, fill=0, stroke=1)

    # Symmetric ornate corner sashes
    _draw_corner_flourish(c, 28, h - 28, 1, -1, navy, accent)
    _draw_corner_flourish(c, w - 28, h - 28, -1, -1, navy, accent)
    _draw_corner_flourish(c, 28, 28, 1, 1, navy, accent)
    _draw_corner_flourish(c, w - 28, 28, -1, 1, navy, accent)

    # 3. Institution Header
    c.setFillColor(navy)
    c.setFont(f_bold, 15.0)
    c.drawCentredString(cx, h - 68, "ACHARYA INSTITUTE OF TECHNOLOGY, BENGALURU")

    c.setFillColor(slate)
    c.setFont(f_ital, 12.0)
    c.drawCentredString(cx, h - 86, "Department of Electronics and Communication Engineering")

    _draw_ornate_divider(c, cx, h - 98, 215, rule_col, accent)

    # 4. Grand Heading & Swallowtail Tier Ribbon
    c.setFillColor(navy)
    c.setFont(f_bold, 32.5)
    c.drawCentredString(cx, h - 137, pal["heading"])

    _draw_swallowtail_ribbon(
        c,
        cx=cx,
        y_center=h - 166,
        width=362,
        height=24,
        fill_col=ribbon_fill,
        fold_col=accent_dark if rank in (1, 2, 3) else colors.HexColor("#09162D"),
        border_col=accent,
        text=pal["ribbon"],
        text_col=ribbon_text,
        font_name=f_bold,
        show_stars=(rank in (1, 2, 3)),
    )

    # 5. Balanced 3-Column Hero Section (Left Portrait | Center Recipient | Right Score & Grade Seal)
    hero_cy = h - 258

    # Left: Circular Portrait with subtle outer concentric accent halo
    avatar_r = 52.0
    avatar_cx = 128.0
    c.setStrokeColor(accent)
    c.setLineWidth(0.75)
    c.circle(avatar_cx, hero_cy, avatar_r + 6.0, fill=0, stroke=1)

    initials = "".join(p[0].upper() for p in name.split()[:2]) or "ST"
    avatar_png = _make_circular_avatar(photo_bytes, initials, pal["accent"])
    avatar_size = avatar_r * 2.0
    c.drawImage(
        ImageReader(io.BytesIO(avatar_png)),
        avatar_cx - avatar_r,
        hero_cy - avatar_r,
        width=avatar_size,
        height=avatar_size,
        mask="auto",
    )
    if not photo_bytes:
        c.setFillColor(navy)
        c.setFont(f_bold, 32.0)
        c.drawCentredString(avatar_cx, hero_cy - 10, initials)

    # Right: Ornate Evaluation Seal showing Score & Grade
    _draw_score_seal(
        c,
        cx=w - 128.0,
        cy=hero_cy,
        score=score,
        grade=grade,
        label=pal["seal_label"],
        navy=navy,
        accent=accent,
        accent_dark=accent_dark,
        accent_soft=accent_soft,
        f_reg=f_reg,
        f_bold=f_bold,
    )

    # Center: Recipient Showcase
    c.setFillColor(muted)
    c.setFont(f_ital, 14.0)
    c.drawCentredString(cx, h - 216, "This certificate is proudly presented to")

    name_size = 34.0 if len(name) <= 22 else 27.0
    c.setFillColor(ink)
    c.setFont(f_bold, name_size)
    c.drawCentredString(cx, h - 258, name)

    _draw_ornate_divider(c, cx, h - 270, 178, accent, accent_dark)

    c.setFillColor(slate)
    c.setFont(f_reg, 12.8)
    c.drawCentredString(cx, h - 291, f"USN: {usn}   ·   {college}")

    # 6. Program Description Block (exact approved wording, generous breathing room)
    c.setFillColor(slate)
    c.setFont(f_reg, 13.0)
    c.drawCentredString(cx, h - 344, WORKSHOP_DESC_LINE1)

    c.setFillColor(navy)
    c.setFont(f_bold, 18.0)
    c.drawCentredString(cx, h - 370, WORKSHOP_TITLE)

    c.setFillColor(accent_dark)
    c.setFont(f_bold, 13.5)
    c.drawCentredString(cx, h - 393, WORKSHOP_DESC_LINE2)

    c.setFillColor(slate)
    c.setFont(f_ital, 12.2)
    c.drawCentredString(cx, h - 415, WORKSHOP_DESC_LINE3)

    # Subtle separator rule above signature row
    _draw_ornate_divider(c, cx, 146, 265, rule_col, accent)

    # 7. Prestige Signatures & Verification Footer
    sig_y = 84
    c.setStrokeColor(navy)
    c.setLineWidth(0.95)
    c.line(96, sig_y + 22, 286, sig_y + 22)
    c.line(w - 286, sig_y + 22, w - 96, sig_y + 22)

    c.setFillColor(ink)
    c.setFont(f_bold, 11.8)
    c.drawCentredString(191, sig_y + 6, "Workshop Instructor & Coordinator")
    c.drawCentredString(w - 191, sig_y + 6, "Head of Department, ECE")

    c.setFillColor(muted)
    c.setFont(f_ital, 10.2)
    c.drawCentredString(191, sig_y - 9, "Agentic AI VAP  ·  Bengaluru")
    c.drawCentredString(w - 191, sig_y - 9, "Acharya Institute of Technology")

    # Center Verification & Issue Date
    dt_str = issue_date or date.today().strftime("%B %d, %Y")
    c.setFillColor(navy)
    c.setFont(f_bold, 10.8)
    c.drawCentredString(cx, sig_y + 9, f"Issued on {dt_str}")
    c.setFillColor(muted)
    c.setFont(f_ital, 9.8)
    c.drawCentredString(cx, sig_y - 7, f"Verification ID: {verification_id}")

    c.showPage()
    c.save()
    return buf.getvalue()

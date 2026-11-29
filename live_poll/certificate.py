"""Generate modern single-font (EB Garamond) digital landscape A4 PDF certificates."""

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

WORKSHOP_TITLE_L1 = "Engineering Autonomous Agentic AI Systems"
WORKSHOP_TITLE_L2 = "with Vector RAG Memory"
WORKSHOP_DESC_INTRO = "for successfully participating in and completing the"
WORKSHOP_DESC_PROGRAM = "5-Day Value Added Program,"
WORKSHOP_DESC_BODY_L1 = "demonstrating practical proficiency in autonomous control loops,"
WORKSHOP_DESC_BODY_L2 = "fault-tolerant tools, and semantic memory."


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


def _make_circular_avatar(photo_bytes: bytes | None, ring_hex: str, size: int = 380) -> bytes:
    """Create a crisp circular portrait PNG with metallic double ring, or clean monogram base."""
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
    draw.ellipse((4, 4, size - 4, size - 4), outline=(r, g, b, 255), width=8)
    draw.ellipse((13, 13, size - 13, size - 13), outline=(252, 251, 247, 255), width=5)
    draw.ellipse((pad, pad, size - pad, size - pad), outline=(13, 32, 64, 220), width=3)

    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def _tier_palette(rank: int | None) -> dict[str, str]:
    if rank == 1:
        return {
            "hero_bg": "#0C1E3C",
            "hero_line": "#1B3663",
            "accent": "#B8860B",
            "accent_dark": "#855D06",
            "accent_bright": "#F0CA6C",
            "accent_soft": "#FCF6E3",
            "alcove_bg": "#F7F2E4",
            "alcove_border": "#DECFA9",
            "heading": "CERTIFICATE OF EXCELLENCE",
            "subtitle": "FIRST PLACE WINNER   ·   GOLD DISTINCTION",
            "seal_label": "1ST PLACE",
            "footer_badge": "GOLD DISTINCTION",
        }
    if rank == 2:
        return {
            "hero_bg": "#0F223D",
            "hero_line": "#223D63",
            "accent": "#5A6B82",
            "accent_dark": "#334155",
            "accent_bright": "#CBD5E1",
            "accent_soft": "#F1F5F9",
            "alcove_bg": "#F1F4F8",
            "alcove_border": "#CBD5E1",
            "heading": "CERTIFICATE OF EXCELLENCE",
            "subtitle": "SECOND PLACE WINNER   ·   SILVER HONOURS",
            "seal_label": "2ND PLACE",
            "footer_badge": "SILVER HONOURS",
        }
    if rank == 3:
        return {
            "hero_bg": "#141F36",
            "hero_line": "#273759",
            "accent": "#9E471C",
            "accent_dark": "#733010",
            "accent_bright": "#E9A984",
            "accent_soft": "#FBF0E9",
            "alcove_bg": "#F7EFE9",
            "alcove_border": "#DEC4B3",
            "heading": "CERTIFICATE OF EXCELLENCE",
            "subtitle": "THIRD PLACE WINNER   ·   BRONZE HONOURS",
            "seal_label": "3RD PLACE",
            "footer_badge": "BRONZE HONOURS",
        }
    return {
        "hero_bg": "#0C1E3C",
        "hero_line": "#1B3663",
        "accent": "#B37A1E",
        "accent_dark": "#85570F",
        "accent_bright": "#E8C67D",
        "accent_soft": "#FAF4E6",
        "alcove_bg": "#F6F2E8",
        "alcove_border": "#DDD2B8",
        "heading": "CERTIFICATE OF ACHIEVEMENT",
        "subtitle": "PARTICIPATION   ·   TECHNICAL EVALUATION",
        "seal_label": "EVAL SCORE",
        "footer_badge": "DIGITAL CREDENTIAL",
    }


def _draw_diamond(c: canvas.Canvas, x: float, y: float, r: float, fill_col) -> None:
    p = c.beginPath()
    p.moveTo(x, y + r)
    p.lineTo(x + r, y)
    p.lineTo(x, y - r)
    p.lineTo(x - r, y)
    p.close()
    c.setFillColor(fill_col)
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


def _draw_hero_constellation(c: canvas.Canvas, w: float, h: float, band_h: float, line_col, node_col) -> None:
    """Draw subtle geometric vector-graph constellation lines on the right side of the dark hero header."""
    y0 = h - band_h
    nodes = [
        (w - 290, y0 + 28),
        (w - 230, y0 + 96),
        (w - 175, y0 + 48),
        (w - 118, y0 + 114),
        (w - 64, y0 + 72),
        (w - 28, y0 + 124),
        (w - 78, y0 + 22),
        (w - 150, y0 + 126),
    ]
    edges = [(0, 1), (0, 2), (1, 2), (1, 3), (2, 3), (2, 4), (2, 6), (3, 4), (3, 5), (3, 7), (4, 5), (4, 6), (1, 7)]
    c.saveState()
    clip = c.beginPath()
    clip.rect(0, y0, w, band_h)
    c.clipPath(clip, stroke=0, fill=0)
    c.setStrokeColor(line_col)
    c.setLineWidth(0.9)
    for a, b in edges:
        c.line(nodes[a][0], nodes[a][1], nodes[b][0], nodes[b][1])
    # Subtle concentric radial arcs anchored top-right
    c.setLineWidth(0.6)
    for rad in (78, 132, 188):
        c.circle(w - 38, h - 22, rad, fill=0, stroke=1)
    for nx, ny in nodes:
        c.setFillColor(line_col)
        c.circle(nx, ny, 3.6, fill=1, stroke=0)
        c.setFillColor(node_col)
        c.circle(nx, ny, 1.8, fill=1, stroke=0)
    c.restoreState()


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
    """Draw a large 32-point scalloped official rosette seal displaying Score & Grade."""
    # Hanging dual V-cut ribbon tails behind bottom of seal
    for sign in (-1, 1):
        p = c.beginPath()
        rx = cx + sign * 18
        p.moveTo(rx - 15, cy - 36)
        p.lineTo(rx + 15, cy - 36)
        p.lineTo(rx + 15 + sign * 6, cy - 102)
        p.lineTo(rx + sign * 3, cy - 89)
        p.lineTo(rx - 15 + sign * 6, cy - 102)
        p.close()
        c.setFillColor(navy if sign < 0 else accent_dark)
        c.setStrokeColor(accent)
        c.setLineWidth(0.8)
        c.drawPath(p, fill=1, stroke=1)

    # Outer 32-point scalloped rosette
    points = 32
    r_outer = 74.0
    r_inner = 68.0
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
    c.setLineWidth(1.1)
    c.drawPath(rosette, fill=1, stroke=1)

    # Crisp ivory face + inner metallic double ring
    c.setFillColor(colors.HexColor("#FCFBF7"))
    c.setStrokeColor(accent_dark)
    c.setLineWidth(1.2)
    c.circle(cx, cy, 61.5, fill=1, stroke=1)

    c.setFillColor(accent_soft)
    c.setStrokeColor(accent)
    c.setLineWidth(0.9)
    c.circle(cx, cy, 56.0, fill=1, stroke=1)

    # Top seal caption (e.g. "EVAL SCORE" or "1ST PLACE")
    c.setFillColor(accent_dark)
    c.setFont(f_bold, 9.5)
    c.drawCentredString(cx, cy + 33.0, label)

    # Large Score ("86/100" with refined two-weight baseline pairing)
    score_main = f"{score}"
    score_denom = "/100"
    main_sz = 34.0 if score < 100 else 29.0
    denom_sz = 14.0
    w_main = c.stringWidth(score_main, f_bold, main_sz)
    w_denom = c.stringWidth(score_denom, f_reg, denom_sz)
    total_w = w_main + 2.0 + w_denom
    start_x = cx - total_w / 2.0

    c.setFillColor(navy)
    c.setFont(f_bold, main_sz)
    c.drawString(start_x, cy - 4.0, score_main)
    c.setFillColor(colors.HexColor("#475569"))
    c.setFont(f_reg, denom_sz)
    c.drawString(start_x + w_main + 2.0, cy - 1.5, score_denom)

    # Delicate horizontal divider with center diamond inside seal
    c.setStrokeColor(accent)
    c.setLineWidth(0.8)
    c.line(cx - 34, cy - 15.0, cx - 5, cy - 15.0)
    c.line(cx + 5, cy - 15.0, cx + 34, cy - 15.0)
    _draw_diamond(c, cx, cy - 15.0, 2.4, accent_dark)

    # Grade label at bottom of seal
    c.setFillColor(accent_dark)
    c.setFont(f_bold, 13.5)
    c.drawCentredString(cx, cy - 34.0, f"GRADE {grade}")


def _fit_font_size(c: canvas.Canvas, text: str, font_name: str, max_w: float, max_sz: float, min_sz: float) -> float:
    sz = max_sz
    while sz > min_sz and c.stringWidth(text, font_name, sz) > max_w:
        sz -= 0.5
    return sz


def generate_certificate_pdf(
    *,
    name: str,
    usn: str,
    college: str,
    score: int,
    grade: str,
    verification_id: str = "",
    photo_bytes: bytes | None = None,
    rank: int | None = None,
    issue_date: str | None = None,
) -> bytes:
    """Render a modern digital landscape A4 PDF certificate (no signatures, score & grade in right seal)."""
    del verification_id  # Digital certificate uses live repo/date metadata; no unbacked text ID
    f_reg, f_bold, f_ital = _ensure_fonts()
    pal = _tier_palette(rank)

    w, h = landscape(A4)  # 841.89 x 595.27 pt
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=landscape(A4))
    c.setTitle(f"{pal['heading']} - {name}")

    hero_bg = colors.HexColor(pal["hero_bg"])
    hero_line = colors.HexColor(pal["hero_line"])
    accent = colors.HexColor(pal["accent"])
    accent_dark = colors.HexColor(pal["accent_dark"])
    accent_bright = colors.HexColor(pal["accent_bright"])
    accent_soft = colors.HexColor(pal["accent_soft"])
    alcove_bg = colors.HexColor(pal["alcove_bg"])
    alcove_border = colors.HexColor(pal["alcove_border"])
    ink = colors.HexColor("#0B192C")
    slate = colors.HexColor("#334155")
    muted = colors.HexColor("#64748B")
    ivory = colors.HexColor("#FCFBF7")
    rule_col = colors.HexColor("#CBD5E1")

    # 1. Full warm-ivory canvas
    c.setFillColor(ivory)
    c.rect(0, 0, w, h, fill=1, stroke=0)

    # Left vertical architectural accent spine along full height
    c.setFillColor(hero_bg)
    c.rect(0, 0, 22, h, fill=1, stroke=0)
    c.setFillColor(accent)
    c.rect(22, 0, 4.5, h, fill=1, stroke=0)

    # 2. Full-bleed Midnight Navy Top Hero Band
    hero_h = 148.0
    hero_y = h - hero_h
    c.setFillColor(hero_bg)
    c.rect(0, hero_y, w, hero_h, fill=1, stroke=0)

    # Subtle geometric constellation artwork in upper-right hero area
    _draw_hero_constellation(c, w, h, hero_h, hero_line, accent_bright)

    # Metallic horizontal accent seam under hero band
    c.setFillColor(accent)
    c.rect(0, hero_y - 4.5, w, 4.5, fill=1, stroke=0)
    c.setStrokeColor(accent_bright)
    c.setLineWidth(0.7)
    c.line(0, hero_y + 2.0, w, hero_y + 2.0)

    # Left-aligned Hero Typography
    left_x = 58.0
    c.setFillColor(accent_bright)
    c.setFont(f_bold, 11.2)
    c.drawString(left_x, h - 44, "ACHARYA INSTITUTE OF TECHNOLOGY, BENGALURU   ·   DEPARTMENT OF ECE")

    c.setFillColor(colors.HexColor("#FFFDF8"))
    c.setFont(f_bold, 34.0)
    c.drawString(left_x, h - 92, pal["heading"])

    # Tier Subtitle with subtle vector stars for Top-3 winners
    sub_y = h - 122
    sub_x = left_x
    if rank in (1, 2, 3):
        _draw_five_star(c, sub_x + 5, sub_y + 3.8, 5.2, 2.2, accent_bright)
        sub_x += 17
    c.setFillColor(accent_bright)
    c.setFont(f_bold, 11.8)
    c.drawString(sub_x, sub_y, pal["subtitle"])
    if rank in (1, 2, 3):
        end_x = sub_x + c.stringWidth(pal["subtitle"], f_bold, 11.8) + 12
        _draw_five_star(c, end_x, sub_y + 3.8, 5.2, 2.2, accent_bright)

    # Subtle bottom outer hairline border on the ivory body
    c.setStrokeColor(alcove_border)
    c.setLineWidth(0.9)
    c.line(26.5, 18, w - 18, 18)
    c.line(w - 18, 18, w - 18, hero_y - 4.5)

    # 3. Dedicated Right Prestige Alcove for Official Score & Grade Seal
    alcove_x = 590.0
    alcove_w = 216.0
    alcove_y = 38.0
    alcove_h = hero_y - 62.0  # spans gracefully from footer up to below hero band
    alcove_cx = alcove_x + alcove_w / 2.0

    c.setFillColor(alcove_bg)
    c.setStrokeColor(alcove_border)
    c.setLineWidth(1.0)
    c.roundRect(alcove_x, alcove_y, alcove_w, alcove_h, 10, fill=1, stroke=1)

    # Inner hairline inset inside right alcove
    c.setStrokeColor(colors.HexColor("#FFFFFF"))
    c.setLineWidth(0.8)
    c.roundRect(alcove_x + 5, alcove_y + 5, alcove_w - 10, alcove_h - 10, 7, fill=0, stroke=1)

    # Top heading inside right alcove
    top_alc_y = alcove_y + alcove_h - 30
    c.setFillColor(accent_dark)
    c.setFont(f_bold, 9.8)
    c.drawCentredString(alcove_cx, top_alc_y, "AUTOMATED EVALUATION")

    c.setStrokeColor(alcove_border)
    c.setLineWidth(0.75)
    c.line(alcove_cx - 64, top_alc_y - 10, alcove_cx - 8, top_alc_y - 10)
    c.line(alcove_cx + 8, top_alc_y - 10, alcove_cx + 64, top_alc_y - 10)
    _draw_diamond(c, alcove_cx, top_alc_y - 10, 2.8, accent)

    # Grand Scalloped Score & Grade Rosette Seal centered in right alcove
    seal_cy = alcove_y + alcove_h * 0.565
    _draw_score_seal(
        c,
        cx=alcove_cx,
        cy=seal_cy,
        score=score,
        grade=grade,
        label=pal["seal_label"],
        navy=hero_bg,
        accent=accent,
        accent_dark=accent_dark,
        accent_soft=accent_soft,
        f_reg=f_reg,
        f_bold=f_bold,
    )

    # Bottom tier/credential caption inside right alcove
    c.setStrokeColor(alcove_border)
    c.setLineWidth(0.75)
    c.line(alcove_cx - 68, alcove_y + 58, alcove_cx + 68, alcove_y + 58)
    c.setFillColor(hero_bg)
    c.setFont(f_bold, 10.2)
    c.drawCentredString(alcove_cx, alcove_y + 40, pal["footer_badge"])
    c.setFillColor(muted)
    c.setFont(f_ital, 9.8)
    c.drawCentredString(alcove_cx, alcove_y + 24, "Agentic AI VAP  ·  Bengaluru")

    # 4. Left Main Editorial Column (Student Portrait + Identity + Program Description + Date)
    # 4a. Circular Portrait paired beside Student Name
    avatar_r = 49.0
    avatar_cx = left_x + avatar_r
    avatar_cy = hero_y - 84.0

    # Subtle concentric accent halo around portrait
    c.setStrokeColor(accent)
    c.setLineWidth(0.8)
    c.circle(avatar_cx, avatar_cy, avatar_r + 5.5, fill=0, stroke=1)

    initials = "".join(p[0].upper() for p in name.split()[:2]) or "ST"
    avatar_png = _make_circular_avatar(photo_bytes, pal["accent"])
    c.drawImage(
        ImageReader(io.BytesIO(avatar_png)),
        avatar_cx - avatar_r,
        avatar_cy - avatar_r,
        width=avatar_r * 2.0,
        height=avatar_r * 2.0,
        mask="auto",
    )
    if not photo_bytes:
        c.setFillColor(hero_bg)
        c.setFont(f_bold, 30.0)
        c.drawCentredString(avatar_cx, avatar_cy - 10, initials)

    # Recipient Identity beside portrait
    id_x = left_x + avatar_r * 2.0 + 26.0
    max_id_w = alcove_x - id_x - 24.0

    c.setFillColor(accent_dark)
    c.setFont(f_ital, 13.5)
    c.drawString(id_x, avatar_cy + 27, "This certificate is proudly presented to")

    name_sz = _fit_font_size(c, name, f_bold, max_id_w, 33.0, 21.0)
    c.setFillColor(ink)
    c.setFont(f_bold, name_sz)
    c.drawString(id_x, avatar_cy - 9, name)

    # Tapered metallic accent rule under name
    c.setStrokeColor(accent)
    c.setLineWidth(1.3)
    c.line(id_x, avatar_cy - 20, id_x + min(max_id_w, 335.0), avatar_cy - 20)

    usn_line = f"USN: {usn}   ·   {college}"
    usn_sz = _fit_font_size(c, usn_line, f_reg, max_id_w, 12.8, 10.2)
    c.setFillColor(slate)
    c.setFont(f_reg, usn_sz)
    c.drawString(id_x, avatar_cy - 39, usn_line)

    # 4b. Exact Approved Program Description Block (clean left-aligned editorial hierarchy)
    desc_top = hero_y - 178.0
    c.setFillColor(slate)
    c.setFont(f_reg, 13.5)
    c.drawString(left_x, desc_top, WORKSHOP_DESC_INTRO)

    c.setFillColor(hero_bg)
    c.setFont(f_bold, 21.0)
    c.drawString(left_x, desc_top - 30, WORKSHOP_TITLE_L1)
    c.drawString(left_x, desc_top - 56, WORKSHOP_TITLE_L2)

    # Accent vertical bar alongside the program subtitle & outcomes
    c.setFillColor(accent)
    c.rect(left_x, desc_top - 129, 3.0, 56.0, fill=1, stroke=0)

    c.setFillColor(accent_dark)
    c.setFont(f_bold, 14.5)
    c.drawString(left_x + 14, desc_top - 86, WORKSHOP_DESC_PROGRAM)

    c.setFillColor(slate)
    c.setFont(f_ital, 12.8)
    c.drawString(left_x + 14, desc_top - 108, WORKSHOP_DESC_BODY_L1)
    c.drawString(left_x + 14, desc_top - 126, WORKSHOP_DESC_BODY_L2)

    # 4c. Clean Digital Footer (Date & Host only — zero signature lines, zero fake Verification ID)
    footer_rule_y = 104.0
    c.setStrokeColor(rule_col)
    c.setLineWidth(0.9)
    c.line(left_x, footer_rule_y, alcove_x - 28, footer_rule_y)
    _draw_diamond(c, left_x + 4, footer_rule_y, 2.8, accent)

    dt_str = issue_date or date.today().strftime("%B %d, %Y")
    c.setFillColor(muted)
    c.setFont(f_bold, 8.8)
    c.drawString(left_x, 82, "DATE OF COMPLETION")
    c.setFillColor(hero_bg)
    c.setFont(f_bold, 14.5)
    c.drawString(left_x, 62, dt_str)

    host_x = left_x + 205
    c.setFillColor(muted)
    c.setFont(f_bold, 8.8)
    c.drawString(host_x, 82, "ORGANIZED BY")
    c.setFillColor(slate)
    c.setFont(f_reg, 12.5)
    c.drawString(host_x, 62, "Dept. of ECE, Acharya Institute of Technology")

    c.showPage()
    c.save()
    return buf.getvalue()

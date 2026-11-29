"""Generate luxury single-font (EB Garamond) digital landscape A4 PDF certificates."""

from __future__ import annotations

import io
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

BASE_DIR = Path(__file__).resolve().parent
FONTS_DIR = BASE_DIR / "fonts"
ASSETS_DIR = BASE_DIR / "assets"
_FONTS_REGISTERED = False

FONT_REG = "EBGaramond-Regular"
FONT_BOLD = "EBGaramond-Bold"
FONT_ITALIC = "EBGaramond-Italic"

WORKSHOP_DESC_INTRO = "for successfully participating in and completing the"
WORKSHOP_TITLE_L1 = "Engineering Autonomous Agentic AI Systems"
WORKSHOP_DESC_PROGRAM = "5-Day Value Added Program"
WORKSHOP_DESC_BODY_L1 = "demonstrating practical proficiency in autonomous control loops, fault-tolerant tools,"
WORKSHOP_DESC_BODY_L2 = "and semantic memory."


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
        bg = Image.new("RGBA", (size, size), (229, 236, 244, 255))
        out.paste(bg, (0, 0), mask)

    draw = ImageDraw.Draw(out)
    r = int(ring_hex[1:3], 16)
    g = int(ring_hex[3:5], 16)
    b = int(ring_hex[5:7], 16)
    draw.ellipse((4, 4, size - 4, size - 4), outline=(r, g, b, 255), width=7)
    draw.ellipse((13, 13, size - 13, size - 13), outline=(252, 251, 247, 255), width=4)
    draw.ellipse((pad, pad, size - pad, size - pad), outline=(14, 30, 56, 200), width=3)

    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def _tier_palette(rank: int | None) -> dict[str, str]:
    if rank == 1:
        return {
            "bg_file": "cert_bg_gold.jpg",
            "navy": "#0D1E3A",
            "accent": "#C28B1E",
            "accent_bright": "#F3CE74",
            "accent_dark": "#8C610C",
            "pill_bg": "#0D1E3A",
            "subtitle": "OF EXCELLENCE",
            "rank_tag": "FIRST PLACE WINNER  ·  GOLD DISTINCTION",
            "sidebar_tag": "1ST PLACE · GOLD",
        }
    if rank == 2:
        return {
            "bg_file": "cert_bg_silver.jpg",
            "navy": "#0F223B",
            "accent": "#64748B",
            "accent_bright": "#E2E8F0",
            "accent_dark": "#475569",
            "pill_bg": "#152842",
            "subtitle": "OF EXCELLENCE",
            "rank_tag": "SECOND PLACE WINNER  ·  SILVER HONOURS",
            "sidebar_tag": "2ND PLACE · SILVER",
        }
    if rank == 3:
        return {
            "bg_file": "cert_bg_bronze.jpg",
            "navy": "#141D32",
            "accent": "#B35B2B",
            "accent_bright": "#EAB18A",
            "accent_dark": "#853D17",
            "pill_bg": "#1A2236",
            "subtitle": "OF EXCELLENCE",
            "rank_tag": "THIRD PLACE WINNER  ·  BRONZE HONOURS",
            "sidebar_tag": "3RD PLACE · BRONZE",
        }
    return {
        "bg_file": "cert_bg_participation.jpg",
        "navy": "#0D1E3A",
        "accent": "#B88424",
        "accent_bright": "#EBC97D",
        "accent_dark": "#8B6012",
        "pill_bg": "#0D1E3A",
        "subtitle": "OF COMPLETION",
        "rank_tag": "",
        "sidebar_tag": "AGENTIC AI · 2026",
    }


def _fit_font_size(c: canvas.Canvas, text: str, font_name: str, max_w: float, max_sz: float, min_sz: float) -> float:
    sz = max_sz
    while sz > min_sz and c.stringWidth(text, font_name, sz) > max_w:
        sz -= 0.5
    return sz


def _draw_tracked_centred(
    c: canvas.Canvas,
    cx: float,
    y: float,
    text: str,
    font_name: str,
    font_size: float,
    tracking: float,
) -> float:
    """Draw centered text with explicit letter spacing; returns total width."""
    c.setFont(font_name, font_size)
    widths = [c.stringWidth(ch, font_name, font_size) for ch in text]
    total_w = sum(widths) + tracking * max(0, len(text) - 1)
    x = cx - total_w / 2.0
    for ch, cw in zip(text, widths):
        c.drawString(x, y, ch)
        x += cw + tracking
    return total_w


def _chamfer_path(c: canvas.Canvas, x: float, y: float, w: float, h: float, cut: float):
    """Build a sleek hexagonal/chamfered horizontal pill path (pointed left & right tips)."""
    p = c.beginPath()
    mid_y = y + h / 2.0
    p.moveTo(x + cut, y + h)
    p.lineTo(x + w - cut, y + h)
    p.lineTo(x + w, mid_y)
    p.lineTo(x + w - cut, y)
    p.lineTo(x + cut, y)
    p.lineTo(x, mid_y)
    p.close()
    return p


def _draw_calendar_icon(c: canvas.Canvas, x: float, y: float, size: float, col) -> None:
    """Draw a tiny crisp vector calendar icon inside the 5-Day Value Added Program pill."""
    c.saveState()
    c.setStrokeColor(col)
    c.setFillColor(col)
    c.setLineWidth(1.0)
    c.roundRect(x, y, size, size * 0.88, 1.5, fill=0, stroke=1)
    # Header bar
    c.line(x, y + size * 0.62, x + size, y + size * 0.62)
    # Rings on top
    c.line(x + size * 0.28, y + size * 0.82, x + size * 0.28, y + size * 1.05)
    c.line(x + size * 0.72, y + size * 0.82, x + size * 0.72, y + size * 1.05)
    # 2x3 mini calendar dots
    for row in (0.22, 0.42):
        for col_f in (0.25, 0.50, 0.75):
            c.circle(x + size * col_f, y + size * row, 0.85, fill=1, stroke=0)
    c.restoreState()


def _draw_open_chevrons(
    c: canvas.Canvas,
    left_x: float,
    right_x: float,
    y_bot: float,
    y_top: float,
    accent,
) -> None:
    """Draw delicate open metallic `<` and `>` framing brackets around the course title."""
    mid_y = (y_bot + y_top) / 2.0
    tip = 16.0
    c.saveState()
    c.setStrokeColor(accent)
    c.setLineWidth(1.1)
    # Left bracket `<`
    p_l = c.beginPath()
    p_l.moveTo(left_x + tip + 10, y_top)
    p_l.lineTo(left_x + tip, y_top)
    p_l.lineTo(left_x, mid_y)
    p_l.lineTo(left_x + tip, y_bot)
    p_l.lineTo(left_x + tip + 10, y_bot)
    c.drawPath(p_l, fill=0, stroke=1)
    # Right bracket `>`
    p_r = c.beginPath()
    p_r.moveTo(right_x - tip - 10, y_top)
    p_r.lineTo(right_x - tip, y_top)
    p_r.lineTo(right_x, mid_y)
    p_r.lineTo(right_x - tip, y_bot)
    p_r.lineTo(right_x - tip - 10, y_bot)
    c.drawPath(p_r, fill=0, stroke=1)
    c.restoreState()


def _draw_split_score_pill(
    c: canvas.Canvas,
    cx: float,
    y_bot: float,
    width: float,
    height: float,
    score: int,
    grade: str,
    navy,
    accent,
    accent_bright,
    f_reg: str,
    f_bold: str,
) -> None:
    """Draw the signature split chamfered metallic Score & Grade badge."""
    x0 = cx - width / 2.0
    cut = 16.0
    split_x_top = x0 + width * 0.44
    split_x_bot = x0 + width * 0.405

    # Outer ivory chamfered plate
    outer = _chamfer_path(c, x0, y_bot, width, height, cut)
    c.setFillColor(colors.HexColor("#FCFBF7"))
    c.setStrokeColor(accent)
    c.setLineWidth(1.3)
    c.drawPath(outer, fill=1, stroke=1)

    # Right dark-navy diagonal-cut chamfered fill
    pad = 2.6
    p_dark = c.beginPath()
    p_dark.moveTo(split_x_top, y_bot + height - pad)
    p_dark.lineTo(x0 + width - cut - 1, y_bot + height - pad)
    p_dark.lineTo(x0 + width - pad * 1.1, y_bot + height / 2.0)
    p_dark.lineTo(x0 + width - cut - 1, y_bot + pad)
    p_dark.lineTo(split_x_bot, y_bot + pad)
    p_dark.close()
    c.setFillColor(navy)
    c.setStrokeColor(accent)
    c.setLineWidth(0.6)
    c.drawPath(p_dark, fill=1, stroke=1)

    # Subtle vertical accent hairline inside left white half
    c.setStrokeColor(colors.HexColor("#CBD5E1"))
    c.setLineWidth(0.8)
    c.line(split_x_bot - 14, y_bot + 10, split_x_bot - 14, y_bot + height - 10)

    # Left half text: "Submission Score"
    left_center = (x0 + cut + split_x_bot - 14) / 2.0
    c.setFillColor(navy)
    c.setFont(f_bold, 13.5)
    c.drawCentredString(left_center, y_bot + height / 2.0 - 4.5, "Submission Score")

    # Right dark half text: "99 /100  |  Grade A+"
    right_center = (split_x_top + x0 + width - cut) / 2.0
    score_str = f"{score}"
    denom_str = "/100"
    sep_str = "   ·   "
    grade_str = f"Grade {grade}"

    sz_num = 22.0 if score < 100 else 20.0
    sz_den = 13.5
    sz_grd = 14.5

    w_num = c.stringWidth(score_str, f_bold, sz_num)
    w_den = c.stringWidth(denom_str, f_reg, sz_den)
    w_sep = c.stringWidth(sep_str, f_reg, sz_den)
    w_grd = c.stringWidth(grade_str, f_bold, sz_grd)
    tot_w = w_num + 1.5 + w_den + w_sep + w_grd

    tx = right_center - tot_w / 2.0
    base_y = y_bot + height / 2.0 - 5.5

    c.setFillColor(accent_bright)
    c.setFont(f_bold, sz_num)
    c.drawString(tx, base_y - 1.5, score_str)
    tx += w_num + 1.5

    c.setFillColor(colors.HexColor("#E2E8F0"))
    c.setFont(f_reg, sz_den)
    c.drawString(tx, base_y + 1.0, denom_str)
    tx += w_den

    c.setFillColor(accent)
    c.setFont(f_reg, sz_den)
    c.drawString(tx, base_y + 1.0, sep_str)
    tx += w_sep

    c.setFillColor(accent_bright)
    c.setFont(f_bold, sz_grd)
    c.drawString(tx, base_y + 0.5, grade_str)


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
    """Render a luxury single-font (EB Garamond) digital landscape A4 PDF certificate."""
    del verification_id  # Digital certificate uses clean date & institution footer (no fake text ID)
    f_reg, f_bold, f_ital = _ensure_fonts()
    pal = _tier_palette(rank)

    w, h = landscape(A4)  # 841.89 x 595.27 pt
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=landscape(A4))
    c.setTitle(f"CERTIFICATE {pal['subtitle']} - {name}")

    navy = colors.HexColor(pal["navy"])
    accent = colors.HexColor(pal["accent"])
    accent_bright = colors.HexColor(pal["accent_bright"])
    accent_dark = colors.HexColor(pal["accent_dark"])
    pill_bg = colors.HexColor(pal["pill_bg"])
    ink = colors.HexColor("#0B192C")
    slate = colors.HexColor("#334155")
    muted = colors.HexColor("#64748B")

    # 1. Edge-to-edge luxury backdrop image
    bg_path = ASSETS_DIR / pal["bg_file"]
    if bg_path.is_file():
        c.drawImage(ImageReader(str(bg_path)), 0, 0, width=w, height=h)
    else:
        c.setFillColor(colors.HexColor("#FCFBF7"))
        c.rect(0, 0, w, h, fill=1, stroke=0)

    # 2. Left Dark S-Wave Sidebar Text (below the glowing neural-circuit brain)
    side_cx = 76.0
    c.setFillColor(colors.HexColor("#F8FAFC"))
    c.setFont(f_bold, 15.0)
    _draw_tracked_centred(c, side_cx, 286, "VALUE", f_bold, 15.0, 2.2)
    _draw_tracked_centred(c, side_cx, 267, "ADDED", f_bold, 15.0, 2.2)
    _draw_tracked_centred(c, side_cx, 248, "PROGRAM", f_bold, 15.0, 1.8)

    # Sleek metallic underline bar under VALUE ADDED PROGRAM
    c.setStrokeColor(accent_bright)
    c.setLineWidth(1.5)
    c.line(side_cx - 34, 234, side_cx + 34, 234)

    # Subtle tier/year tag in sidebar
    c.setFillColor(accent_bright)
    _draw_tracked_centred(c, side_cx, 216, pal["sidebar_tag"], f_bold, 8.2, 1.0)

    # 3. Top Header centered cleanly between the two laurel wreaths
    cx = w * 0.60  # 505.13 pt — exact midpoint between left and right laurel wreaths!

    c.setFillColor(navy)
    _draw_tracked_centred(c, cx, h - 98, "CERTIFICATE", f_bold, 38.0, 3.6)

    # Subtitle with flanking metallic hairlines ("─── OF COMPLETION ───")
    sub_y = h - 125
    c.setFillColor(navy)
    sub_w = _draw_tracked_centred(c, cx, sub_y, pal["subtitle"], f_bold, 14.5, 3.0)
    c.setStrokeColor(accent)
    c.setLineWidth(1.0)
    c.line(cx - sub_w / 2.0 - 52, sub_y + 4.5, cx - sub_w / 2.0 - 14, sub_y + 4.5)
    c.line(cx + sub_w / 2.0 + 14, sub_y + 4.5, cx + sub_w / 2.0 + 52, sub_y + 4.5)

    # For Top-3 Winners: crisp metallic distinction line right beneath subtitle
    if pal["rank_tag"]:
        c.setFillColor(accent_dark)
        _draw_tracked_centred(c, cx, h - 146, pal["rank_tag"], f_bold, 10.2, 1.4)

    # 4. Recipient Row: Circular Portrait | Vertical Hairline | Name + USN + College
    avatar_r = 49.0
    avatar_cx = 260.0
    avatar_cy = h - 222.0

    # Outer fine accent halo around portrait
    c.setStrokeColor(accent)
    c.setLineWidth(0.8)
    c.circle(avatar_cx, avatar_cy, avatar_r + 5.0, fill=0, stroke=1)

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
        c.setFillColor(navy)
        c.setFont(f_bold, 30.0)
        c.drawCentredString(avatar_cx, avatar_cy - 10, initials)

    # Vertical hairline divider right of portrait (exact reference echo)
    div_x = 326.0
    c.setStrokeColor(colors.HexColor("#94A3B8"))
    c.setLineWidth(0.9)
    c.line(div_x, avatar_cy - 44, div_x, avatar_cy + 44)

    # Recipient Identity Block
    id_x = 344.0
    max_id_w = 420.0

    c.setFillColor(slate)
    c.setFont(f_ital, 14.2)
    c.drawString(id_x, avatar_cy + 27, "This certificate is proudly presented to")

    name_sz = _fit_font_size(c, name, f_bold, max_id_w, 35.0, 22.0)
    c.setFillColor(ink)
    c.setFont(f_bold, name_sz)
    c.drawString(id_x, avatar_cy - 11, name)

    # Clean horizontal rule beneath student name
    c.setStrokeColor(colors.HexColor("#94A3B8"))
    c.setLineWidth(0.85)
    c.line(id_x, avatar_cy - 22, id_x + max_id_w, avatar_cy - 22)

    usn_line = f"USN: {usn}   ·   {college}"
    usn_sz = _fit_font_size(c, usn_line, f_reg, max_id_w, 13.0, 10.5)
    c.setFillColor(slate)
    c.setFont(f_reg, usn_sz)
    c.drawString(id_x, avatar_cy - 41, usn_line)

    # 5. Program Citation Block (exact approved wording with open gold chevrons & highlighted "Vector RAG")
    c.setFillColor(slate)
    c.setFont(f_ital, 13.8)
    c.drawCentredString(cx, h - 302, WORKSHOP_DESC_INTRO)

    # Open metallic chevrons flanking the 2-line course title
    _draw_open_chevrons(c, left_x=220.0, right_x=790.0, y_bot=h - 376, y_top=h - 314, accent=accent)

    # Line 1 of course title
    c.setFillColor(ink)
    c.setFont(f_bold, 21.5)
    c.drawCentredString(cx, h - 337, WORKSHOP_TITLE_L1)

    # Line 2: "with Vector RAG Memory" with "Vector RAG" highlighted in metallic accent!
    p1, p2, p3 = "with ", "Vector RAG", " Memory"
    t2_sz = 21.5
    w1 = c.stringWidth(p1, f_bold, t2_sz)
    w2 = c.stringWidth(p2, f_bold, t2_sz)
    w3 = c.stringWidth(p3, f_bold, t2_sz)
    t2_x = cx - (w1 + w2 + w3) / 2.0
    t2_y = h - 365
    c.setFont(f_bold, t2_sz)
    c.setFillColor(ink)
    c.drawString(t2_x, t2_y, p1)
    c.setFillColor(accent)
    c.drawString(t2_x + w1, t2_y, p2)
    c.setFillColor(ink)
    c.drawString(t2_x + w1 + w2, t2_y, p3)

    # Dark chamfered pill with metallic trim + calendar icon: "5-Day Value Added Program"
    pill_w = 326.0
    pill_h = 28.0
    pill_y = h - 414.0
    pill_x = cx - pill_w / 2.0
    outer_pill = _chamfer_path(c, pill_x - 2.5, pill_y - 2.0, pill_w + 5.0, pill_h + 4.0, 14.0)
    c.setFillColor(colors.HexColor("#FCFBF7"))
    c.setStrokeColor(accent)
    c.setLineWidth(1.0)
    c.drawPath(outer_pill, fill=1, stroke=1)

    inner_pill = _chamfer_path(c, pill_x, pill_y, pill_w, pill_h, 12.5)
    c.setFillColor(pill_bg)
    c.setStrokeColor(accent_bright)
    c.setLineWidth(0.6)
    c.drawPath(inner_pill, fill=1, stroke=1)

    prog_sz = 13.5
    prog_w = c.stringWidth(WORKSHOP_DESC_PROGRAM, f_bold, prog_sz)
    icon_sz = 12.5
    icon_gap = 8.5
    grp_x = cx - (icon_sz + icon_gap + prog_w) / 2.0
    _draw_calendar_icon(c, grp_x, pill_y + 7.5, icon_sz, accent_bright)
    c.setFillColor(colors.HexColor("#FFFFFF"))
    c.setFont(f_bold, prog_sz)
    c.drawString(grp_x + icon_sz + icon_gap, pill_y + 9.2, WORKSHOP_DESC_PROGRAM)

    # Outcomes 2-line italic caption
    c.setFillColor(slate)
    c.setFont(f_ital, 12.6)
    c.drawCentredString(cx, h - 438, WORKSHOP_DESC_BODY_L1)
    c.drawCentredString(cx, h - 455, WORKSHOP_DESC_BODY_L2)

    # 6. Signature Split Chamfered Submission Score & Grade Pill
    _draw_split_score_pill(
        c,
        cx=cx,
        y_bot=74.0,
        width=418.0,
        height=44.0,
        score=score,
        grade=grade,
        navy=navy,
        accent=accent,
        accent_bright=accent_bright,
        f_reg=f_reg,
        f_bold=f_bold,
    )

    # 7. Clean Digital Footer (Date & Department only — zero signature lines, zero fake ID)
    dt_str = issue_date or date.today().strftime("%B %d, %Y")
    c.setFillColor(muted)
    c.setFont(f_reg, 10.5)
    c.drawCentredString(
        cx,
        44.0,
        f"Issued on {dt_str}   ·   Department of ECE, Acharya Institute of Technology, Bengaluru",
    )

    c.showPage()
    c.save()
    return buf.getvalue()

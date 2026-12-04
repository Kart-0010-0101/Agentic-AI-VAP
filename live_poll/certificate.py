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


def _make_circular_avatar(photo_bytes: bytes | None, ring_hex: str, size: int = 400) -> bytes:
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
    """Unified luxury Royal Navy & Warm Gold tint across all certificates, distinguished by rank badges."""
    base = {
        "bg_file": "cert_bg_participation.jpg",
        "navy": "#0D1E3A",
        "accent": "#C08A1E",
        "accent_bright": "#F3CE74",
        "accent_dark": "#8F6310",
        "pill_bg": "#0D1E3A",
    }
    if rank == 1:
        return {
            **base,
            "bg_file": "cert_bg_gold.jpg",
            "subtitle": "OF EXCELLENCE",
            "rank_tag": "FIRST PLACE WINNER  ·  GOLD DISTINCTION",
            "sidebar_tag": "1ST PLACE · GOLD",
        }
    if rank == 2:
        return {
            **base,
            "bg_file": "cert_bg_gold.jpg",
            "subtitle": "OF EXCELLENCE",
            "rank_tag": "SECOND PLACE WINNER  ·  SILVER HONOURS",
            "sidebar_tag": "2ND PLACE · SILVER",
        }
    if rank == 3:
        return {
            **base,
            "bg_file": "cert_bg_gold.jpg",
            "subtitle": "OF EXCELLENCE",
            "rank_tag": "THIRD PLACE WINNER  ·  BRONZE HONOURS",
            "sidebar_tag": "3RD PLACE · BRONZE",
        }
    return {
        **base,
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
    """Draw a crisp vector calendar icon inside the 5-Day Value Added Program pill."""
    c.saveState()
    c.setStrokeColor(col)
    c.setFillColor(col)
    c.setLineWidth(1.2)
    c.roundRect(x, y, size, size * 0.88, 1.8, fill=0, stroke=1)
    c.line(x, y + size * 0.62, x + size, y + size * 0.62)
    c.line(x + size * 0.28, y + size * 0.82, x + size * 0.28, y + size * 1.06)
    c.line(x + size * 0.72, y + size * 0.82, x + size * 0.72, y + size * 1.06)
    for row in (0.22, 0.42):
        for col_f in (0.25, 0.50, 0.75):
            c.circle(x + size * col_f, y + size * row, 1.05, fill=1, stroke=0)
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
    tip = 18.0
    c.saveState()
    c.setStrokeColor(accent)
    c.setLineWidth(1.2)
    p_l = c.beginPath()
    p_l.moveTo(left_x + tip + 10, y_top)
    p_l.lineTo(left_x + tip, y_top)
    p_l.lineTo(left_x, mid_y)
    p_l.lineTo(left_x + tip, y_bot)
    p_l.lineTo(left_x + tip + 10, y_bot)
    c.drawPath(p_l, fill=0, stroke=1)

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
    cut = 18.0
    split_x_top = x0 + width * 0.44
    split_x_bot = x0 + width * 0.402

    outer = _chamfer_path(c, x0, y_bot, width, height, cut)
    c.setFillColor(colors.HexColor("#FCFBF7"))
    c.setStrokeColor(accent)
    c.setLineWidth(1.4)
    c.drawPath(outer, fill=1, stroke=1)

    pad = 2.8
    p_dark = c.beginPath()
    p_dark.moveTo(split_x_top, y_bot + height - pad)
    p_dark.lineTo(x0 + width - cut - 1, y_bot + height - pad)
    p_dark.lineTo(x0 + width - pad * 1.1, y_bot + height / 2.0)
    p_dark.lineTo(x0 + width - cut - 1, y_bot + pad)
    p_dark.lineTo(split_x_bot, y_bot + pad)
    p_dark.close()
    c.setFillColor(navy)
    c.setStrokeColor(accent)
    c.setLineWidth(0.65)
    c.drawPath(p_dark, fill=1, stroke=1)

    c.setStrokeColor(colors.HexColor("#CBD5E1"))
    c.setLineWidth(0.9)
    c.line(split_x_bot - 14, y_bot + 10, split_x_bot - 14, y_bot + height - 10)

    # Left half: "Submission Score"
    left_center = (x0 + cut + split_x_bot - 14) / 2.0
    c.setFillColor(navy)
    c.setFont(f_bold, 15.0)
    c.drawCentredString(left_center, y_bot + height / 2.0 - 5.0, "Submission Score")

    # Right dark half: "99/100 · Grade A+"
    right_center = (split_x_top + x0 + width - cut) / 2.0
    score_str = f"{score}"
    denom_str = "/100"
    sep_str = "  ·  "
    grade_str = f"Grade {grade}"

    sz_num = 22.0 if score < 100 else 20.0
    sz_den = 13.5
    sz_grd = 15.5

    w_num = c.stringWidth(score_str, f_bold, sz_num)
    w_den = c.stringWidth(denom_str, f_reg, sz_den)
    w_sep = c.stringWidth(sep_str, f_reg, sz_den)
    w_grd = c.stringWidth(grade_str, f_bold, sz_grd)
    tot_w = w_num + 1.5 + w_den + w_sep + w_grd

    tx = right_center - tot_w / 2.0
    base_y = y_bot + height / 2.0 - 5.5

    c.setFillColor(accent_bright)
    c.setFont(f_bold, sz_num)
    c.drawString(tx, base_y - 1.0, score_str)
    tx += w_num + 1.5

    c.setFillColor(colors.HexColor("#E2E8F0"))
    c.setFont(f_reg, sz_den)
    c.drawString(tx, base_y + 1.2, denom_str)
    tx += w_den

    c.setFillColor(accent)
    c.setFont(f_reg, sz_den)
    c.drawString(tx, base_y + 1.2, sep_str)
    tx += w_sep

    c.setFillColor(accent_bright)
    c.setFont(f_bold, sz_grd)
    c.drawString(tx, base_y + 0.6, grade_str)


def _draw_image_fit(
    c: canvas.Canvas,
    img_path: Path,
    cx: float,
    y_bot: float,
    max_w: float,
    max_h: float,
) -> float:
    """Draw a PNG preserving aspect ratio centered horizontally at cx and resting on y_bot. Returns drawn height."""
    if not img_path.is_file():
        return 0.0
    with Image.open(img_path) as im:
        iw, ih = im.size
    if iw <= 0 or ih <= 0:
        return 0.0
    scale = min(max_w / iw, max_h / ih)
    dw, dh = iw * scale, ih * scale
    c.drawImage(
        ImageReader(str(img_path)),
        cx - dw / 2.0,
        y_bot,
        width=dw,
        height=dh,
        mask="auto",
    )
    return dh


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

    # 1. Edge-to-edge unified Royal Navy + Warm Gold backdrop
    bg_path = ASSETS_DIR / pal["bg_file"]
    if bg_path.is_file():
        c.drawImage(ImageReader(str(bg_path)), 0, 0, width=w, height=h)
    else:
        c.setFillColor(colors.HexColor("#FCFBF7"))
        c.rect(0, 0, w, h, fill=1, stroke=0)

    # 2. Left Dark S-Wave Sidebar: Solo Acharya Cream-Gold Seal + Acharya / Dept of ECE Text
    side_cx = 74.5
    _draw_image_fit(c, ASSETS_DIR / "logo_acharya.png", cx=side_cx + 2.0, y_bot=428.0, max_w=88.0, max_h=88.0)

    c.setStrokeColor(accent_bright)
    c.setLineWidth(1.4)
    c.line(side_cx - 40, 404, side_cx + 40, 404)

    c.setFillColor(colors.HexColor("#F8FAFC"))
    _draw_tracked_centred(c, side_cx, 376, "ACHARYA", f_bold, 15.0, 1.9)
    _draw_tracked_centred(c, side_cx, 357, "INSTITUTE OF", f_bold, 10.8, 1.4)
    _draw_tracked_centred(c, side_cx, 338, "TECHNOLOGY", f_bold, 11.8, 1.4)

    c.setStrokeColor(accent)
    c.setLineWidth(0.95)
    c.line(side_cx - 26, 321, side_cx + 26, 321)

    c.setFillColor(accent_bright)
    _draw_tracked_centred(c, side_cx, 299, "DEPARTMENT", f_bold, 10.4, 1.4)
    _draw_tracked_centred(c, side_cx, 280, "OF ECE", f_bold, 12.0, 2.0)

    # 3. Grand Header centered between the golden laurel wreaths
    cx = w * 0.60  # 505.13 pt

    c.setFillColor(navy)
    _draw_tracked_centred(c, cx, h - 88, "CERTIFICATE", f_bold, 44.0, 3.8)

    sub_y = h - 115
    c.setFillColor(navy)
    sub_w = _draw_tracked_centred(c, cx, sub_y, pal["subtitle"], f_bold, 16.5, 3.2)
    c.setStrokeColor(accent)
    c.setLineWidth(1.15)
    c.line(cx - sub_w / 2.0 - 52, sub_y + 5.5, cx - sub_w / 2.0 - 14, sub_y + 5.5)
    c.line(cx + sub_w / 2.0 + 14, sub_y + 5.5, cx + sub_w / 2.0 + 52, sub_y + 5.5)

    if pal["rank_tag"]:
        c.setFillColor(accent_dark)
        _draw_tracked_centred(c, cx, h - 134, pal["rank_tag"], f_bold, 10.8, 1.4)

    # 4. Recipient Row: Portrait | Vertical Divider | Bold Recipient Name + USN & College
    avatar_r = 49.0
    avatar_cx = 252.0
    avatar_cy = h - 196.0

    c.setStrokeColor(accent)
    c.setLineWidth(0.9)
    c.circle(avatar_cx, avatar_cy, avatar_r + 4.5, fill=0, stroke=1)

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

    div_x = 320.0
    c.setStrokeColor(colors.HexColor("#94A3B8"))
    c.setLineWidth(1.0)
    c.line(div_x, avatar_cy - 44, div_x, avatar_cy + 44)

    id_x = 338.0
    max_id_w = 448.0

    c.setFillColor(slate)
    c.setFont(f_reg, 15.2)
    c.drawString(id_x, avatar_cy + 28, "This certificate is proudly presented to")

    name_sz = _fit_font_size(c, name, f_bold, max_id_w, 40.0, 24.0)
    c.setFillColor(ink)
    c.setFont(f_bold, name_sz)
    c.drawString(id_x, avatar_cy - 11, name)

    c.setStrokeColor(colors.HexColor("#94A3B8"))
    c.setLineWidth(0.95)
    c.line(id_x, avatar_cy - 22, id_x + max_id_w, avatar_cy - 22)

    usn_line = f"USN: {usn}   ·   {college}"
    usn_sz = _fit_font_size(c, usn_line, f_reg, max_id_w, 14.5, 11.0)
    c.setFillColor(slate)
    c.setFont(f_reg, usn_sz)
    c.drawString(id_x, avatar_cy - 41, usn_line)

    # 5. Program Citation Block
    c.setFillColor(slate)
    c.setFont(f_reg, 15.0)
    c.drawCentredString(cx, h - 266, WORKSHOP_DESC_INTRO)

    _draw_open_chevrons(c, left_x=198.0, right_x=812.0, y_bot=h - 339, y_top=h - 277, accent=accent)

    t1_sz = _fit_font_size(c, WORKSHOP_TITLE_L1, f_bold, 558.0, 26.0, 20.5)
    c.setFillColor(ink)
    c.setFont(f_bold, t1_sz)
    c.drawCentredString(cx, h - 300, WORKSHOP_TITLE_L1)

    p1, p2, p3 = "with ", "Vector RAG", " Memory"
    t2_sz = t1_sz
    w1 = c.stringWidth(p1, f_bold, t2_sz)
    w2 = c.stringWidth(p2, f_bold, t2_sz)
    w3 = c.stringWidth(p3, f_bold, t2_sz)
    t2_x = cx - (w1 + w2 + w3) / 2.0
    t2_y = h - 329
    c.setFont(f_bold, t2_sz)
    c.setFillColor(ink)
    c.drawString(t2_x, t2_y, p1)
    c.setFillColor(accent)
    c.drawString(t2_x + w1, t2_y, p2)
    c.setFillColor(ink)
    c.drawString(t2_x + w1 + w2, t2_y, p3)

    # Dark chamfered pill: "5-Day Value Added Program"
    pill_w = 356.0
    pill_h = 28.0
    pill_y = h - 377.0
    pill_x = cx - pill_w / 2.0
    outer_pill = _chamfer_path(c, pill_x - 2.6, pill_y - 2.0, pill_w + 5.2, pill_h + 4.0, 14.0)
    c.setFillColor(colors.HexColor("#FCFBF7"))
    c.setStrokeColor(accent)
    c.setLineWidth(1.05)
    c.drawPath(outer_pill, fill=1, stroke=1)

    inner_pill = _chamfer_path(c, pill_x, pill_y, pill_w, pill_h, 12.8)
    c.setFillColor(pill_bg)
    c.setStrokeColor(accent_bright)
    c.setLineWidth(0.6)
    c.drawPath(inner_pill, fill=1, stroke=1)

    prog_sz = 15.0
    prog_w = c.stringWidth(WORKSHOP_DESC_PROGRAM, f_bold, prog_sz)
    icon_sz = 13.5
    icon_gap = 9.0
    grp_x = cx - (icon_sz + icon_gap + prog_w) / 2.0
    _draw_calendar_icon(c, grp_x, pill_y + 7.5, icon_sz, accent_bright)
    c.setFillColor(colors.HexColor("#FFFFFF"))
    c.setFont(f_bold, prog_sz)
    c.drawString(grp_x + icon_sz + icon_gap, pill_y + 9.2, WORKSHOP_DESC_PROGRAM)

    # Outcomes 2-line caption (single unified upright EB Garamond family)
    c.setFillColor(slate)
    c.setFont(f_reg, 13.8)
    c.drawCentredString(cx, h - 399, WORKSHOP_DESC_BODY_L1)
    c.drawCentredString(cx, h - 416, WORKSHOP_DESC_BODY_L2)

    # Partner Logos flanking the Program Pill & Outcomes Block (Left: SPECTRA E.C.E | Right: IEEE)
    _draw_image_fit(c, ASSETS_DIR / "logo_spectra_ece.png", cx=254.0, y_bot=165.0, max_w=80.0, max_h=80.0)
    _draw_image_fit(c, ASSETS_DIR / "logo_ieee.png", cx=756.0, y_bot=197.0, max_w=108.0, max_h=34.0)

    # 6. Signature Split Chamfered Submission Score & Grade Pill
    _draw_split_score_pill(
        c,
        cx=cx,
        y_bot=127.0,
        width=436.0,
        height=40.0,
        score=score,
        grade=grade,
        navy=navy,
        accent=accent,
        accent_bright=accent_bright,
        f_reg=f_reg,
        f_bold=f_bold,
    )

    # 7. 2x1 Official Signature Row (Left: Co-Ordinator | Right: HOD ECE in green ink)
    sig_line_y = 75.5
    sig_half_w = 88.0

    # Left: Co-Ordinator — Dr Munnavar Sheriff I
    sig_l_cx = 345.0
    _draw_image_fit(c, ASSETS_DIR / "sig_coordinator.png", cx=sig_l_cx, y_bot=sig_line_y + 2.0, max_w=112.0, max_h=44.0)
    c.setStrokeColor(colors.HexColor("#94A3B8"))
    c.setLineWidth(0.85)
    c.line(sig_l_cx - sig_half_w, sig_line_y, sig_l_cx + sig_half_w, sig_line_y)
    c.setFillColor(ink)
    c.setFont(f_bold, 12.2)
    c.drawCentredString(sig_l_cx, sig_line_y - 15.0, "Dr. Munnavar Sheriff I")
    c.setFillColor(slate)
    c.setFont(f_reg, 10.4)
    c.drawCentredString(sig_l_cx, sig_line_y - 28.0, "Co-Ordinator")

    # Right: HOD ECE — Dr Rajeshwari (green signature)
    sig_r_cx = 665.0
    _draw_image_fit(c, ASSETS_DIR / "sig_hod_green.png", cx=sig_r_cx, y_bot=sig_line_y + 1.0, max_w=112.0, max_h=48.0)
    c.setStrokeColor(colors.HexColor("#94A3B8"))
    c.setLineWidth(0.85)
    c.line(sig_r_cx - sig_half_w, sig_line_y, sig_r_cx + sig_half_w, sig_line_y)
    c.setFillColor(ink)
    c.setFont(f_bold, 12.2)
    c.drawCentredString(sig_r_cx, sig_line_y - 15.0, "Dr. Rajeshwari")
    c.setFillColor(slate)
    c.setFont(f_reg, 10.4)
    c.drawCentredString(sig_r_cx, sig_line_y - 28.0, "HOD, ECE")

    # 8. Clean Digital Footer
    dt_str = issue_date or date.today().strftime("%B %d, %Y")
    c.setFillColor(muted)
    c.setFont(f_reg, 10.4)
    c.drawCentredString(
        cx,
        24.0,
        f"Issued on {dt_str}   ·   Department of ECE, Acharya Institute of Technology, Bengaluru",
    )

    c.showPage()
    c.save()
    return buf.getvalue()

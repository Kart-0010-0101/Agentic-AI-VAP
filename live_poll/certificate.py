"""Generate single-font (EB Garamond) landscape A4 PDF certificates for participation and Top-3 winners."""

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

FONTS_DIR = Path(__file__).resolve().parent / "fonts"
_FONTS_REGISTERED = False

FONT_REG = "EBGaramond-Regular"
FONT_BOLD = "EBGaramond-Bold"
FONT_ITALIC = "EBGaramond-Italic"

WORKSHOP_TITLE = "Engineering Autonomous Agentic AI Systems with Vector RAG Memory"
WORKSHOP_DESC_LINE1 = "for successfully participating in and completing the"
WORKSHOP_DESC_LINE2 = "5-Day Value Added Program on Engineering Autonomous Agentic AI Systems with Vector RAG Architecture,"
WORKSHOP_DESC_LINE3 = "demonstrating practical proficiency in autonomous control loops, fault-tolerant tools, and semantic memory."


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


def _make_circular_avatar(photo_bytes: bytes | None, initials: str, ring_hex: str, size: int = 360) -> bytes:
    """Create a crisp circular portrait PNG with soft border ring, or clean monogram fallback."""
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    mask = Image.new("L", (size, size), 0)
    mdraw = ImageDraw.Draw(mask)
    pad = 12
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
        bg = Image.new("RGBA", (size, size), (239, 246, 255, 255))
        out.paste(bg, (0, 0), mask)

    draw = ImageDraw.Draw(out)
    r = int(ring_hex[1:3], 16)
    g = int(ring_hex[3:5], 16)
    b = int(ring_hex[5:7], 16)
    draw.ellipse((4, 4, size - 4, size - 4), outline=(r, g, b, 255), width=6)
    draw.ellipse((pad, pad, size - pad, size - pad), outline=(255, 255, 255, 255), width=4)

    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def _tier_palette(rank: int | None) -> dict[str, str]:
    if rank == 1:
        return {
            "primary": "#1E3A8A",
            "accent": "#B45309",
            "accent_light": "#FEF3C7",
            "heading": "CERTIFICATE OF EXCELLENCE",
            "ribbon": "FIRST PLACE WINNER  ·  GOLD DISTINCTION",
            "seal_top": "1ST",
            "seal_bot": "PLACE",
        }
    if rank == 2:
        return {
            "primary": "#1E3A8A",
            "accent": "#475569",
            "accent_light": "#F1F5F9",
            "heading": "CERTIFICATE OF EXCELLENCE",
            "ribbon": "SECOND PLACE WINNER  ·  SILVER HONOURS",
            "seal_top": "2ND",
            "seal_bot": "PLACE",
        }
    if rank == 3:
        return {
            "primary": "#1E3A8A",
            "accent": "#9A3412",
            "accent_light": "#FFEDD5",
            "heading": "CERTIFICATE OF EXCELLENCE",
            "ribbon": "THIRD PLACE WINNER  ·  BRONZE HONOURS",
            "seal_top": "3RD",
            "seal_bot": "PLACE",
        }
    return {
        "primary": "#1E3A8A",
        "accent": "#EA580C",
        "accent_light": "#FFF7ED",
        "heading": "CERTIFICATE OF ACHIEVEMENT",
        "ribbon": "PARTICIPATION & TECHNICAL EVALUATION",
        "seal_top": "VAP",
        "seal_bot": "2026",
    }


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
    """Render a crisp single-font (EB Garamond) landscape A4 PDF certificate."""
    f_reg, f_bold, f_ital = _ensure_fonts()
    pal = _tier_palette(rank)

    w, h = landscape(A4)  # 841.89 x 595.27 pt
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=landscape(A4))
    c.setTitle(f"{pal['heading']} - {name}")

    navy = colors.HexColor(pal["primary"])
    accent = colors.HexColor(pal["accent"])
    accent_bg = colors.HexColor(pal["accent_light"])
    ink = colors.HexColor("#0F172A")
    slate = colors.HexColor("#334155")
    muted = colors.HexColor("#64748B")
    ivory = colors.HexColor("#FFFDF9")
    rule_col = colors.HexColor("#CBD5E1")

    # Warm ivory background
    c.setFillColor(ivory)
    c.rect(0, 0, w, h, fill=1, stroke=0)

    # Outer double border + inner hairline
    c.setStrokeColor(navy)
    c.setLineWidth(3.2)
    c.rect(24, 24, w - 48, h - 48, fill=0, stroke=1)

    c.setStrokeColor(accent)
    c.setLineWidth(1.2)
    c.rect(32, 32, w - 64, h - 64, fill=0, stroke=1)

    # Subtle top & bottom architectural accent bars
    c.setFillColor(accent)
    c.rect(32, h - 38, w - 64, 6, fill=1, stroke=0)
    c.setFillColor(navy)
    c.rect(32, 32, w - 64, 4, fill=1, stroke=0)

    # Corner L-ornaments
    c.setStrokeColor(accent)
    c.setLineWidth(2.0)
    for cx_pos, cy_pos, dx, dy in [
        (42, h - 48, 22, -22),
        (w - 42, h - 48, -22, -22),
        (42, 46, 22, 22),
        (w - 42, 46, -22, 22),
    ]:
        c.line(cx_pos, cy_pos, cx_pos + dx, cy_pos)
        c.line(cx_pos, cy_pos, cx_pos, cy_pos + dy)

    cx = w / 2.0

    # Institution Header
    c.setFillColor(navy)
    c.setFont(f_bold, 15.5)
    c.drawCentredString(cx, h - 76, "ACHARYA INSTITUTE OF TECHNOLOGY, BENGALURU")

    c.setFillColor(slate)
    c.setFont(f_reg, 12.0)
    c.drawCentredString(cx, h - 95, "Department of Electronics and Communication Engineering")

    # Divider under institution
    c.setStrokeColor(rule_col)
    c.setLineWidth(0.8)
    c.line(cx - 210, h - 106, cx + 210, h - 106)

    # Certificate Main Heading
    c.setFillColor(navy)
    c.setFont(f_bold, 30.0)
    c.drawCentredString(cx, h - 144, pal["heading"])

    # Tier Ribbon Pill
    pill_w = 340
    pill_h = 24
    c.setFillColor(accent_bg)
    c.setStrokeColor(accent)
    c.setLineWidth(1.0)
    c.roundRect(cx - pill_w / 2, h - 178, pill_w, pill_h, 12, fill=1, stroke=1)
    c.setFillColor(accent)
    c.setFont(f_bold, 10.5)
    c.drawCentredString(cx, h - 170, pal["ribbon"])

    # Left: Circular Portrait Avatar (photo or initials)
    initials = "".join(p[0].upper() for p in name.split()[:2]) or "ST"
    avatar_png = _make_circular_avatar(photo_bytes, initials, pal["accent"])
    avatar_size = 98
    avatar_x = 76
    avatar_y = h - 322
    c.drawImage(ImageReader(io.BytesIO(avatar_png)), avatar_x, avatar_y, width=avatar_size, height=avatar_size, mask="auto")
    if not photo_bytes:
        c.setFillColor(navy)
        c.setFont(f_bold, 30.0)
        c.drawCentredString(avatar_x + avatar_size / 2, avatar_y + 38, initials)

    # Right: Medallion Seal (Rank / VAP Seal)
    seal_x = w - 125
    seal_y = h - 273
    c.setFillColor(accent_bg)
    c.setStrokeColor(accent)
    c.setLineWidth(2.2)
    c.circle(seal_x, seal_y, 44, fill=1, stroke=1)
    c.setLineWidth(0.9)
    c.circle(seal_x, seal_y, 37, fill=0, stroke=1)
    c.setFillColor(accent)
    c.setFont(f_bold, 20.0)
    c.drawCentredString(seal_x, seal_y + 3, pal["seal_top"])
    c.setFont(f_bold, 10.0)
    c.drawCentredString(seal_x, seal_y - 14, pal["seal_bot"])

    # Center Recipient Block
    c.setFillColor(muted)
    c.setFont(f_ital, 13.5)
    c.drawCentredString(cx, h - 212, "This certificate is proudly presented to")

    name_size = 31.0 if len(name) <= 24 else 25.0
    c.setFillColor(ink)
    c.setFont(f_bold, name_size)
    c.drawCentredString(cx, h - 252, name)

    # Gold/accent underline under student name
    c.setStrokeColor(accent)
    c.setLineWidth(1.2)
    c.line(cx - 165, h - 262, cx + 165, h - 262)

    c.setFillColor(slate)
    c.setFont(f_reg, 12.5)
    c.drawCentredString(cx, h - 282, f"USN: {usn}   |   {college}")

    # Program Description & Exact Workshop Title
    c.setFillColor(slate)
    c.setFont(f_reg, 12.5)
    c.drawCentredString(cx, h - 318, WORKSHOP_DESC_LINE1)

    c.setFillColor(navy)
    c.setFont(f_bold, 16.0)
    c.drawCentredString(cx, h - 341, WORKSHOP_TITLE)

    c.setFillColor(slate)
    c.setFont(f_ital, 11.8)
    c.drawCentredString(cx, h - 361, WORKSHOP_DESC_LINE2)

    c.setFont(f_reg, 11.5)
    c.drawCentredString(cx, h - 380, WORKSHOP_DESC_LINE3)

    # Score & Grade Achievement Box (auto-sized with generous horizontal padding)
    score_text = f"Automated Evaluation Score: {score} / 100   ·   Grade: {grade}"
    score_w = max(380.0, c.stringWidth(score_text, f_bold, 14.0) + 56.0)
    score_h = 34
    c.setFillColor(colors.HexColor("#EFF6FF"))
    c.setStrokeColor(navy)
    c.setLineWidth(1.0)
    c.roundRect(cx - score_w / 2, h - 432, score_w, score_h, 6, fill=1, stroke=1)
    c.setFillColor(navy)
    c.setFont(f_bold, 14.0)
    c.drawCentredString(cx, h - 420, score_text)

    # Signatures & Metadata Footer
    sig_y = 92
    c.setStrokeColor(slate)
    c.setLineWidth(0.9)
    c.line(96, sig_y + 18, 280, sig_y + 18)
    c.line(w - 280, sig_y + 18, w - 96, sig_y + 18)

    c.setFillColor(ink)
    c.setFont(f_bold, 11.5)
    c.drawCentredString(188, sig_y + 3, "Workshop Instructor & Coordinator")
    c.drawCentredString(w - 188, sig_y + 3, "Head of Department, ECE")

    c.setFillColor(muted)
    c.setFont(f_reg, 10.0)
    c.drawCentredString(188, sig_y - 12, "Agentic AI VAP  |  Bengaluru")
    c.drawCentredString(w - 188, sig_y - 12, "Acharya Institute of Technology")

    # Center Verification & Date
    dt_str = issue_date or date.today().strftime("%B %d, %Y")
    c.setFillColor(slate)
    c.setFont(f_reg, 10.5)
    c.drawCentredString(cx, sig_y + 6, f"Issued on {dt_str}")
    c.setFillColor(muted)
    c.setFont(f_ital, 9.5)
    c.drawCentredString(cx, sig_y - 10, f"Verification ID: {verification_id}")

    c.showPage()
    c.save()
    return buf.getvalue()

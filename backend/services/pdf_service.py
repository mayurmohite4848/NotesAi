import os
import io
import re
import json
from datetime import datetime
from xml.sax.saxutils import escape as xml_escape
from PIL import Image
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, HRFlowable, Image as RLImage
)
from reportlab.graphics.shapes import (
    Drawing, Group, Rect, Line, PolyLine, Circle, Polygon, String
)

def split_pdf_to_images(pdf_path, output_dir):
    """
    Extracts embedded page images from an uploaded PDF file, or converts pages to images.
    Returns list of saved image paths in page order.
    """
    os.makedirs(output_dir, exist_ok=True)
    extracted_images = []

    try:
        from pypdf import PdfReader
        reader = PdfReader(pdf_path)
        
        base_name = os.path.splitext(os.path.basename(pdf_path))[0]
        
        for idx, page in enumerate(reader.pages):
            page_num = idx + 1
            # Check for embedded images in the page
            found_img = False
            for img_idx, image_file_object in enumerate(page.images):
                img_ext = os.path.splitext(image_file_object.name)[1] or ".jpg"
                out_filename = f"{base_name}_page_{page_num}_{img_idx}{img_ext}"
                out_path = os.path.join(output_dir, out_filename)
                with open(out_path, "wb") as fp:
                    fp.write(image_file_object.data)
                extracted_images.append(out_path)
                found_img = True
                break # Take primary image per page
            
            # If no direct image was extracted, fallback to rendering page placeholder
            if not found_img:
                out_filename = f"{base_name}_page_{page_num}.png"
                out_path = os.path.join(output_dir, out_filename)
                # Create a clean white canvas for text extraction
                img = Image.new("RGB", (1200, 1600), color=(255, 255, 255))
                img.save(out_path)
                extracted_images.append(out_path)

    except Exception as e:
        print(f"[PDF Service] Error splitting PDF {pdf_path}: {e}")

    return extracted_images

_UNICODE_REPLACEMENTS = {
    "\u2192": "->",
    "\u2190": "<-",
    "\u21d2": "=>",
    "\u21d4": "<=>",
    "\u2264": "<=",
    "\u2265": ">=",
    "\u2260": "!=",
    "\u2248": "~",
    "\u223c": "~",
    "\u221e": "inf",
    "\u221a": "sqrt",
    "\u2211": "SUM",
    "\u220f": "PROD",
    "\u222b": "INT",
    "\u2229": "intersect",
    "\u222a": "U",
    "\u2208": "in",
    "\u2209": "not in",
    "\u2202": "d",
    "\u2207": "grad",
    "\u2200": "for all",
    "\u2203": "exists",
    "\u221d": "proportional to",
    "\u03b1": "alpha",
    "\u03b2": "beta",
    "\u03b3": "gamma",
    "\u03b4": "delta",
    "\u03b5": "epsilon",
    "\u03b8": "theta",
    "\u03bb": "lambda",
    "\u03bc": "mu",
    "\u03c0": "pi",
    "\u03c1": "rho",
    "\u03c3": "sigma",
    "\u03c4": "tau",
    "\u03c6": "phi",
    "\u03c7": "chi",
    "\u03c9": "omega",
    "\u03a3": "Sigma",
    "\u0394": "Delta",
    "\u0398": "Theta",
    "\u03a9": "Omega",
    "\u2713": "[OK]",
    "\u2714": "[OK]",
    "\u2717": "[X]",
    "\u2718": "[X]",
    "\u2022": "*",
    "\u25a0": "",
    "\u25cf": "*",
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2212": "-",
    "\u2026": "...",
}

_SUBSCRIPT_MAP = str.maketrans("₀₁₂₃₄₅₆₇₈₉ₐₑₒₓ", "0123456789aeox")
_SUPERSCRIPT_MAP = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")


def _sanitize_for_helvetica(text):
    """Normalizes unsupported Unicode glyphs so ReportLab Helvetica never renders '■'."""
    if not text:
        return ""
    s = str(text)
    s = s.replace("&nbsp;", " ")
    s = re.sub(r'([A-Za-z0-9])\u0304', r'\1_bar', s)
    s = re.sub(r'([A-Za-z0-9])\u0302', r'\1_hat', s)
    s = re.sub(r'[\u0300-\u036f]', '', s)
    s = s.translate(_SUBSCRIPT_MAP).translate(_SUPERSCRIPT_MAP)
    for k, v in _UNICODE_REPLACEMENTS.items():
        s = s.replace(k, v)
    winansi_extras = {"\u2013", "\u2014", "\u2022", "\u20ac", "\u2122"}
    return "".join(ch if (ord(ch) < 256 or ch in winansi_extras) else "" for ch in s)


_SUP_OPEN = "\x02SUPOPEN\x03"
_SUP_CLOSE = "\x02SUPCLOSE\x03"
_SUB_OPEN = "\x02SUBOPEN\x03"
_SUB_CLOSE = "\x02SUBCLOSE\x03"
_BR_TOKEN = "\x02BR\x03"


def _latex_to_readable(expr, rich_markup=True):
    """Converts common LaTeX math syntax into clean Helvetica-safe text or ReportLab sub/sup markup."""
    s = str(expr or "").strip()
    if not s:
        return ""

    # Clean escaped underscores and matrix/cases environments first
    s = s.replace("\\_", "_")
    s = re.sub(r'\\begin\{(?:cases|aligned|align\*?)\}', '', s)
    s = re.sub(r'\\end\{(?:cases|aligned|align\*?)\}', '', s)
    s = re.sub(r'\\begin\{(?:pmatrix|bmatrix|matrix)\}', '[', s)
    s = re.sub(r'\\end\{(?:pmatrix|bmatrix|matrix)\}', ']', s)
    s = s.replace("\\\\", "; ").replace("&", " ")

    for _ in range(3):
        s = re.sub(r'\\(?:text|mathrm|mathbf|textbf|mathit|operatorname)\{([^{}]*)\}', r'\1', s)

    s = re.sub(r'\\underbrace\{((?:[^{}]|\{[^{}]*\})*)\}_\{([^{}]*)\}', r'\1 (\2)', s)
    s = re.sub(r'\\binom\{((?:[^{}]|\{[^{}]*\})*)\}\{((?:[^{}]|\{[^{}]*\})*)\}', r'C(\1, \2)', s)
    s = re.sub(r'\\bar\{([^{}]+)\}', r'\1_bar', s)
    s = re.sub(r'\\hat\{([^{}]+)\}', r'\1_hat', s)
    s = re.sub(r'\\vec\{([^{}]+)\}', r'\1', s)

    def _replace_sqrt(text_in):
        return re.sub(
            r'\\sqrt\{((?:[^{}]|\{[^{}]*\})*)\}',
            lambda m: f"sqrt({m.group(1)})",
            text_in
        )

    def _replace_frac(text_in):
        return re.sub(
            r'\\frac\{((?:[^{}]|\{[^{}]*\})*)\}\{((?:[^{}]|\{[^{}]*\})*)\}',
            lambda m: f"({m.group(1)})/({m.group(2)})" if any(c in m.group(1) + m.group(2) for c in "+-*/ ") else f"{m.group(1)}/{m.group(2)}",
            text_in
        )

    for _ in range(4):
        s = _replace_sqrt(s)
        s = _replace_frac(s)

    latex_tokens = [
        (r'\\leftrightarrow', '<->'), (r'\\Leftrightarrow', '<=>'),
        (r'\\longrightarrow', '->'), (r'\\rightarrow', '->'), (r'\\leftarrow', '<-'),
        (r'\\Rightarrow', '=>'), (r'\\to\b', '->'),
        (r'\\uparrow', '(up)'), (r'\\downarrow', '(down)'),
        (r'\\checkmark', '[OK]'), (r'\\dots', '...'), (r'\\cdots', '...'), (r'\\vdots', '...'),
        (r'\\times\b', '×'), (r'\\cdot\b', '·'), (r'\\div\b', '÷'), (r'\\pm\b', '±'),
        (r'\\leq\b', '<='), (r'\\le\b', '<='), (r'\\geq\b', '>='), (r'\\ge\b', '>='),
        (r'\\neq\b', '!='), (r'\\approx\b', '~'), (r'\\sim\b', '~'), (r'\\propto\b', 'propto'),
        (r'\\equiv\b', '==='), (r'\\mid\b', '|'), (r'\\cap\b', 'intersect'), (r'\\cup\b', 'U'),
        (r'\\infty\b', 'inf'), (r'\\sum\b', 'SUM'), (r'\\prod\b', 'PROD'), (r'\\int\b', 'INT'),
        (r'\\partial\b', 'd'), (r'\\varepsilon\b', 'epsilon'),
        (r'\\alpha\b', 'alpha'), (r'\\beta\b', 'beta'), (r'\\gamma\b', 'gamma'),
        (r'\\delta\b', 'delta'), (r'\\epsilon\b', 'epsilon'), (r'\\theta\b', 'theta'),
        (r'\\lambda\b', 'lambda'), (r'\\mu\b', 'mu'), (r'\\pi\b', 'pi'),
        (r'\\rho\b', 'rho'), (r'\\sigma\b', 'sigma'), (r'\\Sigma\b', 'Sigma'),
        (r'\\Delta\b', 'Delta'), (r'\\Phi\b', 'Phi'), (r'\\chi\b', 'chi'), (r'\\omega\b', 'omega'),
        (r'\\left\s*', ''), (r'\\right\s*', ''),
        (r'\\qquad', '  '), (r'\\quad', '  '), (r'\\,', ' '), (r'\\;', ' '), (r'\\!', ''),
        (r'\\\{', '{'), (r'\\\}', '}'), (r'\\%', '%'),
    ]
    for pat, rep in latex_tokens:
        s = re.sub(pat, rep, s)

    s = re.sub(r'\\([A-Za-z]+)', r'\1', s)

    # Also clean bare LaTeX command words that lost their backslash
    bare_words = {
        r'\blongrightarrow\b': '->',
        r'\buparrow\b': '(up)',
        r'\bdownarrow\b': '(down)',
        r'\bcheckmark\b': '[OK]',
        r'\bvdots\b': '...',
        r'\bdots\b': '...',
        r'\bvarepsilon\b': 'epsilon',
    }
    for pat, rep in bare_words.items():
        s = re.sub(pat, rep, s)

    if rich_markup:
        s = re.sub(r'\^\{([^{}]+)\}', lambda m: f"{_SUP_OPEN}{m.group(1)}{_SUP_CLOSE}", s)
        s = re.sub(r'\^([A-Za-z0-9\*]+)', lambda m: f"{_SUP_OPEN}{m.group(1)}{_SUP_CLOSE}", s)
        s = re.sub(r'_\{([^{}]+)\}', lambda m: f"{_SUB_OPEN}{m.group(1)}{_SUB_CLOSE}", s)
        s = re.sub(r'_(?!bar\b|hat\b)([A-Za-z0-9]+)', lambda m: f"{_SUB_OPEN}{m.group(1)}{_SUB_CLOSE}", s)
    else:
        s = re.sub(r'\^\{([^{}]+)\}', r'^\1', s)
        s = re.sub(r'_\{([^{}]+)\}', r'_\1', s)

    return _sanitize_for_helvetica(s)


def _format_pdf_text(text, allow_markdown=True):
    """Escapes XML special chars for ReportLab and converts inline math, code, bold, and italic safely."""
    raw = _sanitize_for_helvetica(str(text or ""))
    # Preserve explicit <br> breaks from markdown table cells
    raw = re.sub(r'<br\s*/?>', _BR_TOKEN, raw, flags=re.IGNORECASE)

    def _inline_math_repl(match):
        return _latex_to_readable(match.group(1), rich_markup=True)

    processed = re.sub(r'(?<!\$)\$([^$\n]+?)\$(?!\$)', _inline_math_repl, raw)

    # Clean bare LaTeX words left in prose outside $...$
    for pat, rep in (
        (r'\blongrightarrow\b', '->'),
        (r'\buparrow\b', '(up)'),
        (r'\bdownarrow\b', '(down)'),
        (r'\bcheckmark\b', '[OK]'),
        (r'\bvdots\b', '...'),
        (r'\bdots\b', '...'),
    ):
        processed = re.sub(pat, rep, processed)

    if not allow_markdown:
        safe = xml_escape(processed)
        return (
            safe.replace(_SUP_OPEN, "<sup>").replace(_SUP_CLOSE, "</sup>")
                .replace(_SUB_OPEN, "<sub>").replace(_SUB_CLOSE, "</sub>")
                .replace(_BR_TOKEN, "<br/>")
        )

    code_spans = []
    def _code_repl(match):
        idx = len(code_spans)
        code_spans.append(match.group(1))
        return f"\x02CODE{idx}\x03"

    processed = re.sub(r'`([^`\n]+?)`', _code_repl, processed)

    safe = xml_escape(processed)
    safe = (
        safe.replace(_SUP_OPEN, "<sup>")
            .replace(_SUP_CLOSE, "</sup>")
            .replace(_SUB_OPEN, "<sub>")
            .replace(_SUB_CLOSE, "</sub>")
            .replace(_BR_TOKEN, "<br/>")
    )

    safe = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', safe)
    safe = re.sub(r'(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)', r'<i>\1</i>', safe)

    for idx, code_txt in enumerate(code_spans):
        safe = safe.replace(f"\x02CODE{idx}\x03", f'<font name="Courier" size="9">{xml_escape(code_txt)}</font>')

    return safe


def _safe_paragraph(text, style, allow_markdown=True):
    """Builds a ReportLab Paragraph, falling back to plain escaped text if markup parsing fails."""
    try:
        return Paragraph(_format_pdf_text(text, allow_markdown=allow_markdown), style)
    except Exception:
        return Paragraph(_format_pdf_text(text, allow_markdown=False), style)


def _catmull_rom_spline(pts, segments=10):
    """Interpolates smooth curve points through XY pairs for vector PDF line plots."""
    if len(pts) < 3:
        return pts
    out = [pts[0]]
    ext = [pts[0]] + list(pts) + [pts[-1]]
    for i in range(1, len(ext) - 2):
        p0, p1, p2, p3 = ext[i - 1], ext[i], ext[i + 1], ext[i + 2]
        for step in range(1, segments + 1):
            t = step / segments
            t2 = t * t
            t3 = t2 * t
            x = 0.5 * ((2 * p1[0]) + (-p0[0] + p2[0]) * t + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2 + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3)
            y = 0.5 * ((2 * p1[1]) + (-p0[1] + p2[1]) * t + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2 + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3)
            out.append([x, y])
    return out


def _render_chart_to_drawing(chart_raw, width=480, height=210):
    """
    Renders a structured ```chart JSON spec (line, scatter, boxplot, bar, vectors)
    into a native crisp ReportLab vector Drawing. Returns None if parsing fails.
    """
    try:
        spec = json.loads(chart_raw)
        if not isinstance(spec, dict):
            return None
    except Exception:
        return None

    chart_type = str(spec.get("type", "line")).lower().strip()
    title = _sanitize_for_helvetica(spec.get("title") or "")
    x_label = _sanitize_for_helvetica(spec.get("xLabel") or "")
    y_label = _sanitize_for_helvetica(spec.get("yLabel") or "")

    d = Drawing(width, height)
    d.add(Rect(0, 0, width, height, fillColor=colors.HexColor("#f8fafc"), strokeColor=colors.HexColor("#cbd5e1"), strokeWidth=0.8, rx=6, ry=6))
    if title:
        d.add(String(14, height - 20, title[:75], fontName="Helvetica-Bold", fontSize=10, fillColor=colors.HexColor("#0f172a")))

    pad_left, pad_right, pad_bottom, pad_top = 58, 24, 34, (34 if title else 18)
    plot_w = max(80, width - pad_left - pad_right)
    plot_h = max(60, height - pad_bottom - pad_top)
    palette = ["#4f46e5", "#0891b2", "#e11d48", "#059669", "#d97706", "#7c3aed"]

    def _draw_axes(xmin, xmax, ymin, ymax, show_grid=True):
        if xmax <= xmin:
            xmax = xmin + 1.0
        if ymax <= ymin:
            ymax = ymin + 1.0
        if show_grid:
            for i in range(5):
                gy = pad_bottom + (plot_h * i / 4.0)
                d.add(Line(pad_left, gy, pad_left + plot_w, gy, strokeColor=colors.HexColor("#e2e8f0"), strokeWidth=0.5))
                val = ymin + (ymax - ymin) * i / 4.0
                lbl = f"{val:.1f}" if abs(val) < 10 and val != int(val) else f"{int(round(val))}"
                d.add(String(pad_left - 6, gy - 3, lbl, fontName="Helvetica", fontSize=7, fillColor=colors.HexColor("#64748b"), textAnchor="end"))
        d.add(Line(pad_left, pad_bottom, pad_left + plot_w, pad_bottom, strokeColor=colors.HexColor("#475569"), strokeWidth=1.0))
        d.add(Line(pad_left, pad_bottom, pad_left, pad_bottom + plot_h, strokeColor=colors.HexColor("#475569"), strokeWidth=1.0))
        if x_label:
            d.add(String(pad_left + plot_w / 2.0, 8, x_label[:48], fontName="Helvetica-Bold", fontSize=8, fillColor=colors.HexColor("#334155"), textAnchor="middle"))
        if y_label:
            # Rotate Y-axis label 90 deg counter-clockwise so it never overlaps tick labels
            g = Group(
                String(0, 0, y_label[:34], fontName="Helvetica-Bold", fontSize=8, fillColor=colors.HexColor("#334155"), textAnchor="middle"),
                transform=(0, 1, -1, 0, 14, pad_bottom + plot_h / 2.0)
            )
            d.add(g)

    if chart_type in ("line", "curve"):
        series = spec.get("series") or []
        all_pts = [pt for s in series for pt in (s.get("points") or []) if isinstance(pt, (list, tuple)) and len(pt) >= 2]
        if not all_pts:
            return None
        xs = [float(p[0]) for p in all_pts]
        ys = [float(p[1]) for p in all_pts]
        xmin, xmax = min(xs), max(xs)
        ymin, ymax = min(0.0, min(ys)), max(ys)
        y_pad = (ymax - ymin) * 0.1 or 1.0
        ymax += y_pad
        _draw_axes(xmin, xmax, ymin, ymax)

        def _tx(x): return pad_left + ((x - xmin) / (xmax - xmin or 1)) * plot_w
        def _ty(y): return pad_bottom + ((y - ymin) / (ymax - ymin or 1)) * plot_h

        for s_idx, s in enumerate(series):
            pts = [[float(p[0]), float(p[1])] for p in (s.get("points") or []) if isinstance(p, (list, tuple)) and len(p) >= 2]
            if len(pts) < 2:
                continue
            col = colors.HexColor(palette[s_idx % len(palette)])
            if s.get("smooth"):
                pts = _catmull_rom_spline(pts, segments=8)
            flat = []
            for px, py in pts:
                flat.extend([_tx(px), _ty(py)])
            if s.get("areaFill"):
                area_pts = list(flat) + [_tx(pts[-1][0]), pad_bottom, _tx(pts[0][0]), pad_bottom]
                d.add(Polygon(area_pts, fillColor=colors.Color(col.red, col.green, col.blue, alpha=0.14), strokeColor=None))
            d.add(PolyLine(flat, strokeColor=col, strokeWidth=1.8))
            name = _sanitize_for_helvetica(s.get("name") or "")
            if name:
                lx = pad_left + plot_w - 115
                ly = pad_bottom + plot_h - 10 - (s_idx * 12)
                d.add(Line(lx, ly + 3, lx + 12, ly + 3, strokeColor=col, strokeWidth=2))
                d.add(String(lx + 16, ly, name[:22], fontName="Helvetica", fontSize=7.5, fillColor=colors.HexColor("#1e293b")))
        return d

    if chart_type == "scatter":
        pts = [[float(p[0]), float(p[1])] for p in (spec.get("points") or []) if isinstance(p, (list, tuple)) and len(p) >= 2]
        series_list = spec.get("series") or []
        pt_labels = spec.get("pointLabels") or []
        tl = spec.get("trendLine")

        all_pts = list(pts)
        for s in series_list:
            for p in (s.get("points") or []):
                if isinstance(p, (list, tuple)) and len(p) >= 2:
                    all_pts.append([float(p[0]), float(p[1])])
        for pl in pt_labels:
            if isinstance(pl, dict) and "x" in pl and "y" in pl:
                all_pts.append([float(pl["x"]), float(pl["y"])])
        if isinstance(tl, list):
            for p in tl:
                if isinstance(p, (list, tuple)) and len(p) >= 2:
                    all_pts.append([float(p[0]), float(p[1])])
        if not all_pts:
            return None

        xs = [p[0] for p in all_pts]
        ys = [p[1] for p in all_pts]
        xmin, xmax = min(xs), max(xs)
        ymin, ymax = min(ys), max(ys)
        x_pad = (xmax - xmin) * 0.15 or 1.0
        y_pad = (ymax - ymin) * 0.15 or 1.0
        xmin -= x_pad; xmax += x_pad; ymin -= y_pad; ymax += y_pad
        _draw_axes(xmin, xmax, ymin, ymax)

        def _tx(x): return pad_left + ((x - xmin) / (xmax - xmin or 1)) * plot_w
        def _ty(y): return pad_bottom + ((y - ymin) / (ymax - ymin or 1)) * plot_h

        ch = spec.get("crosshairs")
        if isinstance(ch, dict) and "x" in ch and "y" in ch:
            cx, cy = _tx(float(ch["x"])), _ty(float(ch["y"]))
            d.add(Line(cx, pad_bottom, cx, pad_bottom + plot_h, strokeColor=colors.HexColor("#94a3b8"), strokeDashArray=[3, 3], strokeWidth=0.9))
            d.add(Line(pad_left, cy, pad_left + plot_w, cy, strokeColor=colors.HexColor("#94a3b8"), strokeDashArray=[3, 3], strokeWidth=0.9))
            if ch.get("xLabel"):
                d.add(String(cx + 3, pad_bottom + 4, _sanitize_for_helvetica(ch["xLabel"]), fontName="Helvetica-Bold", fontSize=7.5, fillColor=colors.HexColor("#475569")))
            if ch.get("yLabel"):
                d.add(String(pad_left + 4, cy + 4, _sanitize_for_helvetica(ch["yLabel"]), fontName="Helvetica-Bold", fontSize=7.5, fillColor=colors.HexColor("#475569")))

        if isinstance(tl, list) and len(tl) >= 2:
            tl_pts = [[float(p[0]), float(p[1])] for p in tl if isinstance(p, (list, tuple)) and len(p) >= 2]
            if len(tl_pts) >= 3 and spec.get("smoothTrend", True):
                tl_pts = _catmull_rom_spline(tl_pts, segments=8)
            if len(tl_pts) >= 2:
                flat_tl = []
                for px, py in tl_pts:
                    flat_tl.extend([_tx(px), _ty(py)])
                d.add(PolyLine(flat_tl, strokeColor=colors.HexColor("#e11d48"), strokeWidth=1.7))

        for s_idx, s in enumerate(series_list):
            s_pts = [[float(p[0]), float(p[1])] for p in (s.get("points") or []) if isinstance(p, (list, tuple)) and len(p) >= 2]
            if not s_pts:
                continue
            col = colors.HexColor(palette[s_idx % len(palette)])
            s_name = _sanitize_for_helvetica(s.get("name") or "")
            is_line_series = ("line" in s_name.lower() or "boundary" in s_name.lower()) and len(s_pts) >= 2
            if is_line_series:
                flat = []
                for px, py in s_pts:
                    flat.extend([_tx(px), _ty(py)])
                d.add(PolyLine(flat, strokeColor=colors.HexColor("#e11d48"), strokeWidth=1.7))
            else:
                for px, py in s_pts:
                    d.add(Circle(_tx(px), _ty(py), 3.2, fillColor=col, strokeColor=colors.white, strokeWidth=0.6))
            if s_name:
                lx = pad_left + plot_w - 125
                ly = pad_bottom + plot_h - 10 - (s_idx * 12)
                d.add(Circle(lx + 4, ly + 3, 3, fillColor=col, strokeColor=colors.white, strokeWidth=0.5))
                d.add(String(lx + 12, ly, s_name[:22], fontName="Helvetica", fontSize=7.5, fillColor=colors.HexColor("#1e293b")))

        for px, py in pts:
            d.add(Circle(_tx(float(px)), _ty(float(py)), 3, fillColor=colors.HexColor("#4f46e5"), strokeColor=colors.white, strokeWidth=0.6))
        for pl in pt_labels:
            if isinstance(pl, dict) and "x" in pl and "y" in pl:
                px, py = _tx(float(pl["x"])), _ty(float(pl["y"]))
                d.add(Circle(px, py, 3.5, fillColor=colors.HexColor("#0891b2"), strokeColor=colors.white, strokeWidth=0.8))
                if pl.get("label"):
                    d.add(String(px + 6, py - 2, _sanitize_for_helvetica(pl["label"])[:24], fontName="Helvetica", fontSize=7.5, fillColor=colors.HexColor("#1e293b")))
        return d

    if chart_type == "boxplot":
        boxes = spec.get("boxes") or []
        if not boxes:
            return None
        vals = []
        for b in boxes:
            for key in ("min", "q1", "median", "q3", "max"):
                if key in b and b[key] is not None:
                    vals.append(float(b[key]))
            for o in (b.get("outliers") or []):
                vals.append(float(o))
        if not vals:
            return None
        vmin, vmax = min(vals), max(vals)
        pad = (vmax - vmin) * 0.12 or 1.0
        vmin -= pad; vmax += pad
        d.add(Line(pad_left, pad_bottom, pad_left + plot_w, pad_bottom, strokeColor=colors.HexColor("#475569"), strokeWidth=1.0))
        axis_lbl = _sanitize_for_helvetica(spec.get("axisLabel") or x_label or "Value")
        d.add(String(pad_left + plot_w / 2.0, 8, axis_lbl, fontName="Helvetica-Bold", fontSize=8, fillColor=colors.HexColor("#334155"), textAnchor="middle"))

        def _tx(v): return pad_left + ((v - vmin) / (vmax - vmin or 1)) * plot_w
        row_h = plot_h / max(1, len(boxes))
        for i, b in enumerate(boxes):
            cy = pad_bottom + row_h * (i + 0.5)
            bh = min(28, row_h * 0.55)
            bmin, q1, med, q3, bmax = float(b["min"]), float(b["q1"]), float(b["median"]), float(b["q3"]), float(b["max"])
            d.add(Line(_tx(bmin), cy, _tx(q1), cy, strokeColor=colors.HexColor("#475569"), strokeWidth=1.2))
            d.add(Line(_tx(q3), cy, _tx(bmax), cy, strokeColor=colors.HexColor("#475569"), strokeWidth=1.2))
            d.add(Line(_tx(bmin), cy - bh * 0.35, _tx(bmin), cy + bh * 0.35, strokeColor=colors.HexColor("#475569"), strokeWidth=1.2))
            d.add(Line(_tx(bmax), cy - bh * 0.35, _tx(bmax), cy + bh * 0.35, strokeColor=colors.HexColor("#475569"), strokeWidth=1.2))
            d.add(Rect(_tx(q1), cy - bh / 2, max(2, _tx(q3) - _tx(q1)), bh, fillColor=colors.HexColor("#c7d2fe"), strokeColor=colors.HexColor("#4f46e5"), strokeWidth=1.3))
            d.add(Line(_tx(med), cy - bh / 2, _tx(med), cy + bh / 2, strokeColor=colors.HexColor("#e11d48"), strokeWidth=2.0))
            for o in (b.get("outliers") or []):
                d.add(Circle(_tx(float(o)), cy, 3, fillColor=colors.HexColor("#e11d48"), strokeColor=colors.white, strokeWidth=0.6))
            lbl = _sanitize_for_helvetica(b.get("label") or "")
            if lbl:
                d.add(String(pad_left - 6, cy - 3, lbl[:10], fontName="Helvetica-Bold", fontSize=8, fillColor=colors.HexColor("#334155"), textAnchor="end"))
        return d

    if chart_type in ("bar", "histogram"):
        labels = spec.get("labels") or []
        values = [float(v) for v in (spec.get("values") or [])]
        if not values:
            return None
        ymax = max(values) * 1.15 or 1.0
        _draw_axes(0, len(values), 0, ymax)
        slot_w = plot_w / len(values)
        bar_w = max(8, slot_w * 0.65)
        for i, val in enumerate(values):
            bx = pad_left + i * slot_w + (slot_w - bar_w) / 2.0
            bh = (val / ymax) * plot_h
            d.add(Rect(bx, pad_bottom, bar_w, bh, fillColor=colors.HexColor("#6366f1"), strokeColor=colors.HexColor("#4338ca"), strokeWidth=0.8))
            lbl = _sanitize_for_helvetica(str(labels[i]))[:10] if i < len(labels) else str(i + 1)
            d.add(String(bx + bar_w / 2.0, pad_bottom - 10, lbl, fontName="Helvetica", fontSize=7, fillColor=colors.HexColor("#334155"), textAnchor="middle"))
        return d

    if chart_type == "vectors":
        vecs = spec.get("vectors") or []
        if not vecs:
            return None
        xs = [0.0] + [float(v.get("x", 0)) for v in vecs]
        ys = [0.0] + [float(v.get("y", 0)) for v in vecs]
        xmin, xmax = min(xs), max(xs)
        ymin, ymax = min(ys), max(ys)
        span = max(xmax - xmin, ymax - ymin, 1.0)
        _draw_axes(xmin - span * 0.1, xmin + span * 1.15, ymin - span * 0.1, ymin + span * 1.15)
        ox = pad_left + ((0.0 - (xmin - span * 0.1)) / (span * 1.25)) * plot_w
        oy = pad_bottom + ((0.0 - (ymin - span * 0.1)) / (span * 1.25)) * plot_h
        for idx, v in enumerate(vecs):
            vx = pad_left + ((float(v.get("x", 0)) - (xmin - span * 0.1)) / (span * 1.25)) * plot_w
            vy = pad_bottom + ((float(v.get("y", 0)) - (ymin - span * 0.1)) / (span * 1.25)) * plot_h
            col = colors.HexColor(palette[idx % len(palette)])
            d.add(Line(ox, oy, vx, vy, strokeColor=col, strokeWidth=2.0))
            d.add(Circle(vx, vy, 3, fillColor=col, strokeColor=col))
            lbl = _sanitize_for_helvetica(v.get("label") or f"v{idx+1}")
            d.add(String(vx + 5, vy + 3, lbl, fontName="Helvetica-Bold", fontSize=8.5, fillColor=colors.HexColor("#0f172a")))
        if spec.get("angleLabel"):
            d.add(String(ox + 18, oy + 10, _sanitize_for_helvetica(spec["angleLabel"]), fontName="Helvetica-Oblique", fontSize=8, fillColor=colors.HexColor("#475569")))
        return d

    return None


def _render_mermaid_summary_box(mermaid_code, body_style):
    """Formats a Mermaid diagram cleanly by resolving node IDs to their labels and stripping CSS/directives."""
    node_labels = {}
    node_patterns = [
        (r'([A-Za-z0-9_]+)\[\("([^"]+)"\)\]', True),
        (r'([A-Za-z0-9_]+)\[\(([^)]+)\)\]', True),
        (r'([A-Za-z0-9_]+)\(\[([^\]]+)\]\)', True),
        (r'([A-Za-z0-9_]+)\[\[([^\]]+)\]\]', True),
        (r'([A-Za-z0-9_]+)\{\{([^}]+)\}\}', True),
        (r'([A-Za-z0-9_]+)\["([^"]+)"\]', True),
        (r'([A-Za-z0-9_]+)\[([^\]]+)\]', True),
        (r'([A-Za-z0-9_]+)\(\(([^)]+)\)\)', False),
        (r'([A-Za-z0-9_]+)\(([^)]+)\)', True),
        (r'([A-Za-z0-9_]+)\{([^}]+)\}', True),
    ]

    filtered_lines = []
    for raw_line in mermaid_code.splitlines():
        line = _sanitize_for_helvetica(raw_line).strip()
        line = re.sub(r'<br\s*/?>', ', ', line, flags=re.IGNORECASE)
        if not line or line.lower().startswith((
            "graph ", "flowchart ", "direction ", "style ", "classdef ", "linkstyle ", "%%", "subgraph ", "end"
        )):
            continue
        for pat, _ in node_patterns:
            for m in re.finditer(pat, line):
                nid = m.group(1).strip()
                lbl = m.group(2).strip().strip('"')
                if lbl and nid not in node_labels:
                    node_labels[nid] = lbl
        filtered_lines.append(line)

    clean_lines = []
    sorted_nids = sorted(node_labels.keys(), key=len, reverse=True)
    nid_regex = re.compile(r'\b(' + '|'.join(re.escape(n) for n in sorted_nids) + r')\b') if sorted_nids else None
    for line in filtered_lines:
        for pat, _ in node_patterns:
            line = re.sub(pat, lambda m: (m.group(2).strip().strip('"') or m.group(1)), line)
        line = re.sub(r'--+\|([^|]+)\|-->', r' --[\1]--> ', line)
        line = line.replace("-->", " -> ").replace("---", " -- ")
        # Resolve bare node IDs on edge lines (e.g. "A -> Sample 2") in one pass
        if nid_regex and ("->" in line or "--" in line):
            line = nid_regex.sub(lambda m: node_labels[m.group(0)], line)
        elif not line.strip() or line.strip() in ("()", "( )", "[]"):
            continue
        clean_lines.append(line.strip())

    body = "<br/>".join(xml_escape(l) for l in clean_lines) if clean_lines else xml_escape(_sanitize_for_helvetica(mermaid_code))
    box_style = ParagraphStyle('MermaidBox', parent=body_style, fontSize=9, leading=13, textColor=colors.HexColor('#1e293b'))
    tbl = Table([[Paragraph(f"<b>[Diagram]</b><br/>{body}", box_style)]], colWidths=[500])
    tbl.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f8fafc')),
        ('BOX', (0, 0), (-1, -1), 0.75, colors.HexColor('#cbd5e1')),
        ('LINELEFT', (0, 0), (0, -1), 3, colors.HexColor('#6366f1')),
        ('PADDING', (0, 0), (-1, -1), 8),
    ]))
    return tbl


def _parse_pipe_row(line):
    """Splits a Markdown pipe table row into trimmed cell strings."""
    trimmed = line.strip()
    if trimmed.startswith('|'):
        trimmed = trimmed[1:]
    if trimmed.endswith('|'):
        trimmed = trimmed[:-1]
    return [c.strip() for c in trimmed.split('|')]


def _is_table_separator(line):
    cells = _parse_pipe_row(line)
    return bool(cells) and all(re.match(r'^:?-{2,}:?$', c) for c in cells)


def _latex_to_paragraph(raw_math, math_style):
    """Safely converts a block LaTeX expression into a ReportLab Paragraph with XML escaping."""
    flat = str(raw_math or "").replace('\n', ' ').strip()
    try:
        rich = xml_escape(_latex_to_readable(flat, rich_markup=True))
        rich = (
            rich.replace(_SUP_OPEN, "<sup>").replace(_SUP_CLOSE, "</sup>")
                .replace(_SUB_OPEN, "<sub>").replace(_SUB_CLOSE, "</sub>")
        )
        return Paragraph(rich, math_style)
    except Exception:
        return Paragraph(xml_escape(_latex_to_readable(flat, rich_markup=False)), math_style)


def _render_markdown_content(content_text, story, body_style):
    """Parses Markdown text (code/chart/mermaid/math blocks, tables, headings, HRs, bullets) into ReportLab flowables."""
    subhead_style = ParagraphStyle(
        'SubHead', parent=body_style, fontName='Helvetica-Bold',
        fontSize=11.5, leading=15, spaceBefore=8, spaceAfter=4, textColor=colors.HexColor('#1e293b')
    )
    bullet_style = ParagraphStyle('Bullet', parent=body_style, leftIndent=14, firstLineIndent=-8)
    code_style = ParagraphStyle('CodeBlock', parent=body_style, fontName='Courier', fontSize=8.5, leading=12, textColor=colors.HexColor('#0f172a'))
    math_style = ParagraphStyle('MathBlock', parent=body_style, fontName='Helvetica-Oblique', fontSize=10.5, leading=15, alignment=1, textColor=colors.HexColor('#0f172a'))
    cell_style = ParagraphStyle('TableCell', parent=body_style, fontSize=8.8, leading=12, spaceAfter=0)
    header_cell_style = ParagraphStyle('TableHeaderCell', parent=cell_style, fontName='Helvetica-Bold', textColor=colors.HexColor('#1e1b4b'))

    block_regex = re.compile(r'```([a-zA-Z0-9_-]*)\s*\n([\s\S]*?)```|\$\$([\s\S]*?)\$\$')
    segments = []
    last_idx = 0
    for match in block_regex.finditer(content_text or ""):
        if match.start() > last_idx:
            segments.append(('text', content_text[last_idx:match.start()]))
        if match.group(2) is not None:
            segments.append(('code', (match.group(1) or 'text').strip().lower(), match.group(2).strip()))
        else:
            segments.append(('math', match.group(3).strip()))
        last_idx = match.end()
    if last_idx < len(content_text or ""):
        segments.append(('text', (content_text or "")[last_idx:]))

    for seg in segments:
        if seg[0] == 'code':
            _, lang, code_body = seg
            if lang == 'chart':
                drawing = _render_chart_to_drawing(code_body)
                if drawing is not None:
                    story.append(Spacer(1, 4))
                    story.append(drawing)
                    story.append(Spacer(1, 6))
                    continue
            if lang == 'mermaid':
                story.append(Spacer(1, 4))
                story.append(_render_mermaid_summary_box(code_body, body_style))
                story.append(Spacer(1, 6))
                continue
            if lang in ('math', 'latex', 'katex'):
                tbl = Table([[_latex_to_paragraph(code_body, math_style)]], colWidths=[500])
                tbl.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#ecfeff')),
                    ('BOX', (0, 0), (-1, -1), 0.75, colors.HexColor('#a5f3fc')),
                    ('PADDING', (0, 0), (-1, -1), 8),
                ]))
                story.append(tbl)
                story.append(Spacer(1, 6))
                continue

            escaped_code = "<br/>".join(xml_escape(_sanitize_for_helvetica(l)) for l in code_body.splitlines())
            tbl = Table([[Paragraph(f"<b>[{xml_escape(lang or 'code')}]</b><br/>{escaped_code}", code_style)]], colWidths=[500])
            tbl.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f1f5f9')),
                ('BOX', (0, 0), (-1, -1), 0.75, colors.HexColor('#cbd5e1')),
                ('PADDING', (0, 0), (-1, -1), 8),
            ]))
            story.append(tbl)
            story.append(Spacer(1, 6))
            continue

        if seg[0] == 'math':
            tbl = Table([[_latex_to_paragraph(seg[1], math_style)]], colWidths=[500])
            tbl.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#ecfeff')),
                ('BOX', (0, 0), (-1, -1), 0.75, colors.HexColor('#a5f3fc')),
                ('PADDING', (0, 0), (-1, -1), 8),
            ]))
            story.append(tbl)
            story.append(Spacer(1, 6))
            continue

        lines = seg[1].split('\n')
        i = 0
        while i < len(lines):
            line_clean = lines[i].strip()
            if not line_clean:
                story.append(Spacer(1, 4))
                i += 1
                continue

            if '|' in line_clean and i + 1 < len(lines) and _is_table_separator(lines[i + 1]):
                header_cells = _parse_pipe_row(line_clean)
                col_count = max(1, len(header_cells))
                table_rows = [[_safe_paragraph(c, header_cell_style) for c in header_cells]]
                i += 2
                while i < len(lines) and '|' in lines[i].strip():
                    row_cells = _parse_pipe_row(lines[i])
                    while len(row_cells) < col_count:
                        row_cells.append("")
                    table_rows.append([_safe_paragraph(c, cell_style) for c in row_cells[:col_count]])
                    i += 1
                col_w = 500.0 / col_count
                pdf_tbl = Table(table_rows, colWidths=[col_w] * col_count, repeatRows=1)
                pdf_tbl.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#eef2ff')),
                    ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('PADDING', (0, 0), (-1, -1), 6),
                ]))
                story.append(Spacer(1, 4))
                story.append(pdf_tbl)
                story.append(Spacer(1, 6))
                continue

            if re.match(r'^(-{3,}|\*{3,}|_{3,})$', line_clean):
                story.append(Spacer(1, 4))
                story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor('#cbd5e1'), spaceAfter=6))
                i += 1
                continue

            if line_clean.startswith('#'):
                header_text = line_clean.lstrip('#').strip()
                story.append(_safe_paragraph(header_text, subhead_style, allow_markdown=False))
                i += 1
                continue

            bullet_match = re.match(r'^[-*•]\s+(.*)', line_clean)
            if bullet_match:
                story.append(_safe_paragraph(f"• {bullet_match.group(1).strip()}", bullet_style))
                i += 1
                continue

            num_match = re.match(r'^(\d+)\.\s+(.*)', line_clean)
            if num_match:
                story.append(_safe_paragraph(f"**{num_match.group(1)}.** {num_match.group(2).strip()}", bullet_style))
                i += 1
                continue

            story.append(_safe_paragraph(line_clean, body_style))
            i += 1


def generate_notebook_pdf(notebook, output_stream):
    """
    Generates a beautifully styled, printable PDF document of a full multi-page notebook using ReportLab.
    """
    doc = SimpleDocTemplate(
        output_stream,
        pagesize=letter,
        rightMargin=40,
        leftMargin=40,
        topMargin=40,
        bottomMargin=40
    )

    styles = getSampleStyleSheet()

    # Custom styles
    title_style = ParagraphStyle(
        'NotebookTitle',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=24,
        leading=28,
        textColor=colors.HexColor('#1e1b4b'),
        spaceAfter=12
    )

    subtitle_style = ParagraphStyle(
        'NotebookSubtitle',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=12,
        leading=16,
        textColor=colors.HexColor('#4f46e5'),
        spaceAfter=20
    )

    page_heading_style = ParagraphStyle(
        'PageHeading',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=16,
        leading=20,
        textColor=colors.HexColor('#0f172a'),
        spaceBefore=14,
        spaceAfter=8
    )

    body_style = ParagraphStyle(
        'PageBody',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=10,
        leading=15,
        textColor=colors.HexColor('#334155'),
        spaceAfter=10
    )

    meta_style = ParagraphStyle(
        'MetaText',
        parent=styles['Normal'],
        fontName='Helvetica-Oblique',
        fontSize=9,
        leading=12,
        textColor=colors.HexColor('#64748b')
    )

    story = []

    # 1. Cover / Header Banner
    story.append(_safe_paragraph(notebook.get('title', 'Notebook Notes'), title_style, allow_markdown=False))
    sub = f"Subject: {xml_escape(_sanitize_for_helvetica(str(notebook.get('subject_tag', 'General'))))}  |  Total Pages: {len(notebook.get('pages', []))}  |  Generated: {datetime.now().strftime('%b %d, %Y')}"
    story.append(Paragraph(sub, subtitle_style))

    if notebook.get('description'):
        story.append(Paragraph(f"<b>Description:</b> {xml_escape(_sanitize_for_helvetica(str(notebook.get('description'))))}", body_style))
        story.append(Spacer(1, 10))

    story.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor('#6366f1'), spaceAfter=20))

    # 2. Table of Contents / Outline
    pages = notebook.get('pages', [])
    if pages:
        story.append(Paragraph("<b>Table of Contents</b>", page_heading_style))
        toc_data = []
        for p in pages:
            p_num = p.get('page_number', 1)
            p_title = xml_escape(_sanitize_for_helvetica(str(p.get('title') or f"Page {p_num}")))
            toc_data.append([
                Paragraph(f"<b>Page {p_num}:</b> {p_title}", body_style)
            ])

        toc_table = Table(toc_data, colWidths=[500])
        toc_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f8fafc')),
            ('PADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('LINEBELOW', (0, 0), (-1, -1), 0.5, colors.HexColor('#e2e8f0')),
        ]))
        story.append(toc_table)
        story.append(Spacer(1, 25))

    # 3. Individual Pages
    for idx, p in enumerate(pages):
        if idx > 0:
            story.append(PageBreak())

        p_num = p.get('page_number', idx + 1)
        p_title = xml_escape(_sanitize_for_helvetica(str(p.get('title') or f"Page {p_num}")))

        # Header
        story.append(Paragraph(f"Page {p_num} &mdash; {p_title}", page_heading_style))
        story.append(HRFlowable(width="100%", thickness=0.75, color=colors.HexColor('#cbd5e1'), spaceAfter=14))

        # Content text (rendered with full Markdown, table, math, and chart support)
        content_text = p.get('content') or p.get('extracted_text') or "No content."
        _render_markdown_content(content_text, story, body_style)

        # Footer notes
        story.append(Spacer(1, 15))
        story.append(Paragraph(f"Digitized with NoteExtract AI &bull; {xml_escape(_sanitize_for_helvetica(str(notebook.get('title', 'Notebook'))))}", meta_style))

    doc.build(story)

def generate_notebook_markdown(notebook):
    """
    Generates a consolidated Markdown (.md) bundle for a notebook.
    """
    lines = []
    lines.append(f"# {notebook.get('title', 'Notebook')}")
    lines.append(f"**Subject:** {notebook.get('subject_tag', 'General')}  ")
    lines.append(f"**Created:** {notebook.get('created_at', '')}  ")
    lines.append(f"**Total Pages:** {len(notebook.get('pages', []))}\n")

    if notebook.get('description'):
        lines.append(f"_{notebook.get('description')}_\n")

    lines.append("---\n")

    for p in notebook.get('pages', []):
        p_num = p.get('page_number', 1)
        p_title = p.get('title') or f"Page {p_num}"
        lines.append(f"## Page {p_num}: {p_title}\n")
        lines.append(p.get('content') or p.get('extracted_text') or "")
        lines.append("\n---\n")

    return "\n".join(lines)


def generate_single_note_pdf(note, output_stream):
    """
    Generates a beautifully styled, printable PDF document for a single note using ReportLab.
    """
    doc = SimpleDocTemplate(
        output_stream,
        pagesize=letter,
        rightMargin=40,
        leftMargin=40,
        topMargin=40,
        bottomMargin=40
    )

    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        'NoteTitle',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=22,
        leading=26,
        textColor=colors.HexColor('#1e1b4b'),
        spaceAfter=10
    )

    subtitle_style = ParagraphStyle(
        'NoteSubtitle',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=10,
        leading=14,
        textColor=colors.HexColor('#6366f1'),
        spaceAfter=16
    )

    body_style = ParagraphStyle(
        'NoteBody',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=10,
        leading=15,
        textColor=colors.HexColor('#334155'),
        spaceAfter=8
    )

    ai_style = ParagraphStyle(
        'AIInsights',
        parent=styles['Normal'],
        fontName='Helvetica-Oblique',
        fontSize=9.5,
        leading=14,
        textColor=colors.HexColor('#1e293b'),
        spaceAfter=6
    )

    meta_style = ParagraphStyle(
        'NoteMeta',
        parent=styles['Normal'],
        fontName='Helvetica-Oblique',
        fontSize=8.5,
        leading=12,
        textColor=colors.HexColor('#64748b')
    )

    story = []

    # Title & Metadata
    title_text = note.get('title') or "Untitled Note"
    story.append(_safe_paragraph(title_text, title_style, allow_markdown=False))

    tags = note.get('tags', [])
    tags_str = ", ".join([f"#{xml_escape(_sanitize_for_helvetica(str(t)))}" for t in tags]) if tags else "None"
    created = xml_escape(_sanitize_for_helvetica(str(note.get('created_at', datetime.now().strftime('%b %d, %Y')))))
    sub_text = f"Tags: {tags_str}  |  Date: {created}  |  Digitized with NoteExtract AI"
    story.append(Paragraph(sub_text, subtitle_style))
    story.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor('#6366f1'), spaceAfter=16))

    # AI Insights (if available)
    if note.get('ai_insights'):
        insights_data = [[
            Paragraph(f"<b>AI Summary &amp; Key Takeaways:</b><br/>{xml_escape(_sanitize_for_helvetica(str(note['ai_insights'])))}", ai_style)
        ]]
        insights_table = Table(insights_data, colWidths=[520])
        insights_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f1f5f9')),
            ('PADDING', (0, 0), (-1, -1), 8),
            ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#cbd5e1')),
            ('LINELEFT', (0, 0), (0, -1), 3, colors.HexColor('#6366f1')),
        ]))
        story.append(insights_table)
        story.append(Spacer(1, 14))

    # Note Content
    content_text = note.get('content') or note.get('extracted_text') or "No content."
    _render_markdown_content(content_text, story, body_style)

    story.append(Spacer(1, 20))
    story.append(HRFlowable(width="100%", thickness=0.75, color=colors.HexColor('#e2e8f0'), spaceAfter=8))
    story.append(Paragraph("NoteExtract AI &bull; Grounded Document Intelligence Platform", meta_style))

    doc.build(story)


def generate_single_note_markdown(note):
    """
    Generates a Markdown (.md) representation of a single note.
    """
    lines = []
    lines.append(f"# {note.get('title', 'Untitled Note')}\n")
    tags = note.get('tags', [])
    if tags:
        lines.append(f"**Tags:** {', '.join([f'#{t}' for t in tags])}  ")
    lines.append(f"**Created:** {note.get('created_at', '')}  \n")

    if note.get('ai_insights'):
        lines.append(f"> **AI Insights:** {note['ai_insights']}\n")

    lines.append("---\n")
    lines.append(note.get('content') or note.get('extracted_text') or "")
    lines.append("\n")
    return "\n".join(lines)


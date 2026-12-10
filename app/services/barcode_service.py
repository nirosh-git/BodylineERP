import os
import io
from typing import Optional

import sys

def _get_app_dir():
    if getattr(sys, 'frozen', False):
        return sys._MEIPASS
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BASE_DIR = _get_app_dir()
BARCODE_DIR = os.path.join(BASE_DIR, "app", "static", "barcodes")
os.makedirs(BARCODE_DIR, exist_ok=True)


def generate_member_barcode(member_id: int) -> str:
    """Generate a Code128 barcode PNG for a member ID and return path."""
    code = f"BL{member_id:06d}"
    return generate_barcode_png(code, filename=f"member_{member_id}")


def generate_barcode_png(code: str, filename: Optional[str] = None) -> str:
    """Generate a Code128 barcode PNG and return the file path."""
    if filename is None:
        import hashlib
        filename = hashlib.md5(code.encode()).hexdigest()[:12]

    output_path = os.path.join(BARCODE_DIR, filename)

    try:
        import barcode
        from barcode.writer import ImageWriter

        code128 = barcode.get("code128", code, writer=ImageWriter())
        full_path = code128.save(output_path)
        return full_path
    except Exception as e:
        # Fallback: generate a simple placeholder PNG using Pillow
        try:
            from PIL import Image, ImageDraw, ImageFont
            img = Image.new("RGB", (300, 80), color="white")
            draw = ImageDraw.Draw(img)
            draw.text((10, 30), f"Barcode: {code}", fill="black")
            png_path = output_path + ".png"
            img.save(png_path)
            return png_path
        except Exception:
            # Return empty path if all else fails
            return ""


def generate_barcode_svg(code: str) -> str:
    """Generate a Code128 barcode SVG string."""
    try:
        import barcode

        output = io.StringIO()
        code128 = barcode.get("code128", code)
        svg_data = code128.render()
        if isinstance(svg_data, bytes):
            return svg_data.decode("utf-8")
        return svg_data
    except Exception:
        return f'<svg xmlns="http://www.w3.org/2000/svg" width="200" height="50"><text x="10" y="30">{code}</text></svg>'

"""Draw a synthetic prescription for Saroja with Mox 500 (made-up clinic, for Scene 8).
    docker run --rm -v "$PWD/docs/samples:/out" python:3.11-slim sh -c "pip -q install pillow && python - < scripts/make_sample_rx.py"
"""
from PIL import Image, ImageDraw, ImageFont

img = Image.new("RGB", (900, 1100), "#fbfaf6")
d = ImageDraw.Draw(img)
def font(size):
    for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            pass
    return ImageFont.load_default(size)
d.rectangle([40, 40, 860, 1060], outline="#1f3b57", width=3)
d.text((80, 80), "Avadi Family Clinic (sample)", fill="#1f3b57", font=font(40))
d.text((80, 135), "Dr. K. Lakshmi, MBBS  -  Reg. No. TN-00000 (demo)", fill="#333", font=font(24))
d.line([80, 185, 820, 185], fill="#1f3b57", width=2)
d.text((80, 215), "Patient: Saroja      Age: 62      Date: 03-12-2026", fill="#222", font=font(28))
d.text((80, 300), "Rx", fill="#1f3b57", font=font(64))
d.text((140, 420), "1.  Mox 500 mg capsules", fill="#111", font=font(36))
d.text((180, 475), "1 cap three times a day x 5 days", fill="#333", font=font(28))
d.text((140, 560), "2.  Steam inhalation", fill="#111", font=font(32))
d.text((80, 900), "Signature: ______________", fill="#333", font=font(26))
d.text((80, 990), "SAMPLE FOR A SOFTWARE DEMO - NOT A REAL PRESCRIPTION", fill="#a33", font=font(22))
img.save("/out/rx_saroja_mox500.png")
print("wrote /out/rx_saroja_mox500.png")

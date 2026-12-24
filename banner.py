from PIL import Image, ImageDraw, ImageFont
import requests
from io import BytesIO

FONT_PATH = "DejaVuSans.ttf"
FONT_BOLD = "DejaVuSans-Bold.ttf"

def _get_font(path, size):
    try:
        return ImageFont.truetype(path, size)
    except Exception:
        return ImageFont.load_default()

def create_banner(username, ban_type, status, avatar_url=None, verdict=None, theme="dark"):
    W, H = 900, 300
    if theme == "light":
        bg_top, bg_bot = (235, 242, 250), (205, 222, 240)
        text_main = (20, 30, 50)
        text_soft = (60, 80, 110)
        panel = (255, 255, 255, 180)
    else:
        bg_top, bg_bot = (18, 26, 42), (8, 12, 22)
        text_main = (255, 255, 255)
        text_soft = (170, 210, 250)
        panel = (5, 10, 18, 190)

    img = Image.new("RGBA", (W, H), (0, 0, 0, 255))
    draw = ImageDraw.Draw(img)
    for y in range(H):
        r = int(bg_top[0] + (bg_bot[0] - bg_top[0]) * (y / H))
        g = int(bg_top[1] + (bg_bot[1] - bg_top[1]) * (y / H))
        b = int(bg_top[2] + (bg_bot[2] - bg_top[2]) * (y / H))
        draw.line([(0, y), (W, y)], fill=(r, g, b, 255))

    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    odraw.rounded_rectangle((24, 24, W-24, H-24), radius=22, fill=panel)
    img = Image.alpha_composite(img, overlay)
    draw = ImageDraw.Draw(img)

    if avatar_url:
        try:
            resp = requests.get(avatar_url, timeout=5)
            avatar = Image.open(BytesIO(resp.content)).convert("RGBA").resize((132, 132))
            mask = Image.new("L", (132, 132), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, 132, 132), fill=255)
            img.paste(avatar, (56, 84), mask)
            draw.ellipse((54, 82, 190, 218), outline=(100, 200, 255), width=4)
        except Exception:
            pass

    font_title = _get_font(FONT_BOLD, 34)
    font_sub = _get_font(FONT_PATH, 22)
    font_small = _get_font(FONT_PATH, 17)

    draw.text((215, 48), "⚖️ АПЕЛЛЯЦИЯ", font=font_title, fill=text_main)
    draw.text((215, 98), f"Заявитель: {username}", font=font_sub, fill=text_soft)
    draw.text((215, 134), f"Тип: {ban_type}", font=font_sub, fill=text_soft)
    draw.text((215, 170), f"Статус: {status}", font=font_small, fill=text_soft)
    if verdict:
        draw.text((215, 202), f"Вердикт: {verdict[:42]}", font=font_small, fill=(255, 120, 120))

    out = BytesIO()
    img.convert("RGB").save(out, format="PNG")
    out.seek(0)
    return out

def create_stamp_gif(text, color=(255, 60, 60), theme="dark"):
    W, H = 400, 200
    frames = []
    base = (10, 15, 25) if theme == "dark" else (235, 242, 250)
    for i in range(1, 7):
        img = Image.new("RGBA", (W, H), base + (255,))
        draw = ImageDraw.Draw(img)
        alpha = int(255 * (i / 6))
        draw.rounded_rectangle((36, 46, W-36, H-46), radius=18, outline=color + (alpha,), width=6)
        font = _get_font(FONT_BOLD, 44)
        bbox = draw.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text(((W-tw)//2, (H-th)//2), text, font=font, fill=color + (alpha,))
        frames.append(img.convert("P", palette=Image.ADAPTIVE))
    out = BytesIO()
    frames[0].save(out, format="GIF", save_all=True, append_images=frames[1:], duration=110, loop=0)
    out.seek(0)
    return out
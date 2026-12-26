"""生成「简校·离线版」双端通用图标素材与 Inno Setup 向导侧边图（PRD/TDD v2.1 第 1.2 节与第 11.1 节）。

设计严格对齐文档图 1-1：
- 色彩：清爽天蓝至海蓝纵向渐变（#0EA5E9 -> #0369A1）
- 图形：纯白实心极简钢笔笔尖（顶部宽平肩部、向下尖锐笔尖、镂空中缝与圆孔）+ 右侧锐利校对对勾，无任何文字
- 尺寸：1024x1024 32 位 RGBA 透明背景 PNG，四周预留 8% 透明外边距
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

PROJECT_ROOT = Path(__file__).resolve().parent.parent

ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024" width="1024" height="1024">
  <defs>
    <linearGradient id="skyGrad" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#0EA5E9"/>
      <stop offset="100%" stop-color="#0369A1"/>
    </linearGradient>
    <mask id="nibCutout">
      <rect width="1024" height="1024" fill="white"/>
      <!-- 笔尖中缝与圆孔（镂空透出渐变背景） -->
      <rect x="444" y="458" width="24" height="270" fill="black"/>
      <circle cx="456" cy="458" r="42" fill="black"/>
      <!-- 笔尖底部简洁横线分隔 -->
    </mask>
  </defs>
  <!-- 预留约 8% 透明外边距（82px）的圆角超椭圆底板 -->
  <rect x="82" y="82" width="860" height="860" rx="196" ry="196" fill="url(#skyGrad)"/>
  <!-- 纯白实心钢笔笔尖（向下收尖，对齐文档图 1-1） -->
  <g mask="url(#nibCutout)">
    <path d="M312 246 L600 246 L640 318 L456 728 L272 318 Z" fill="#FFFFFF"/>
  </g>
  <!-- 笔尖肩部简洁衬条 -->
  <rect x="330" y="210" width="252" height="24" rx="12" fill="#FFFFFF"/>
  <!-- 右侧高对比校对对勾（带轻微负形描边防粘连） -->
  <path d="M510 618 L602 710 L790 456" fill="none" stroke="#0377B5" stroke-width="96" stroke-linecap="round" stroke-linejoin="round"/>
  <path d="M510 618 L602 710 L790 456" fill="none" stroke="#FFFFFF" stroke-width="62" stroke-linecap="round" stroke-linejoin="round"/>
</svg>
"""


def _make_vertical_gradient(size: tuple[int, int], top_rgb: tuple[int, int, int], bottom_rgb: tuple[int, int, int]) -> Image.Image:
    w, h = size
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    for y in range(h):
        ratio = y / max(1, h - 1)
        r = int(top_rgb[0] + (bottom_rgb[0] - top_rgb[0]) * ratio)
        g = int(top_rgb[1] + (bottom_rgb[1] - top_rgb[1]) * ratio)
        b = int(top_rgb[2] + (bottom_rgb[2] - top_rgb[2]) * ratio)
        draw.line([(0, y), (w, y)], fill=(r, g, b, 255))
    return img


def generate_app_icon_png(out_path: Path, size: int = 1024) -> None:
    scale = 2
    S = size * scale
    canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    margin = int(82 * scale)
    rect_size = S - 2 * margin
    radius = int(196 * scale)

    grad = _make_vertical_gradient((S, S), (0x0E, 0xA5, 0xE9), (0x03, 0x69, 0xA1))
    bg_mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(bg_mask).rounded_rectangle(
        [margin, margin, margin + rect_size, margin + rect_size],
        radius=radius,
        fill=255,
    )
    canvas.paste(grad, (0, 0), bg_mask)

    # 先在独立遮罩层绘制纯白钢笔笔尖并镂空中缝与圆孔
    nib_alpha = Image.new("L", (S, S), 0)
    nd = ImageDraw.Draw(nib_alpha)
    # 笔尖顶部肩条
    nd.rounded_rectangle([322 * scale, 212 * scale, 590 * scale, 240 * scale], radius=14 * scale, fill=255)
    # 实心笔尖主体（对称菱形肩部向下收尖）
    nib_poly = [
        (332 * scale, 260 * scale),
        (580 * scale, 260 * scale),
        (630 * scale, 356 * scale),
        (456 * scale, 728 * scale),
        (282 * scale, 356 * scale),
    ]
    nd.polygon(nib_poly, fill=255)
    # 镂空圆孔与垂直中缝
    cx, cy, cr = 456 * scale, 456 * scale, 42 * scale
    nd.ellipse([cx - cr, cy - cr, cx + cr, cy + cr], fill=0)
    nd.rectangle([444 * scale, 456 * scale, 468 * scale, 732 * scale], fill=0)

    # 右侧对勾先在笔尖遮罩上做干净负形切口（完全透出渐变底色，无杂色光晕！）
    chk_pts = [
        (506 * scale, 616 * scale),
        (600 * scale, 710 * scale),
        (788 * scale, 456 * scale),
    ]
    nd.line(chk_pts, fill=0, width=116 * scale, joint="curve")
    for px, py in chk_pts:
        r_cut = 58 * scale
        nd.ellipse([px - r_cut, py - r_cut, px + r_cut, py + r_cut], fill=0)

    # 将白色笔尖贴到渐变底板上
    white_layer = Image.new("RGBA", (S, S), (255, 255, 255, 255))
    canvas.paste(white_layer, (0, 0), nib_alpha)

    # 绘制纯白校对对勾
    chk_alpha = Image.new("L", (S, S), 0)
    cd = ImageDraw.Draw(chk_alpha)
    cd.line(chk_pts, fill=255, width=62 * scale, joint="curve")
    for px, py in (chk_pts[0], chk_pts[1], chk_pts[2]):
        r_end = 31 * scale
        cd.ellipse([px - r_end, py - r_end, px + r_end, py + r_end], fill=255)
    canvas.paste(white_layer, (0, 0), chk_alpha)

    final_img = canvas.resize((size, size), Image.Resampling.LANCZOS)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    final_img.save(out_path, format="PNG")
    print(f"[已生成] {out_path} ({size}x{size} RGBA)")


def generate_wizard_sidebar_bmp(out_path: Path, icon_path: Path) -> None:
    w, h = 164, 314
    bg = _make_vertical_gradient((w, h), (0x0E, 0xA5, 0xE9), (0x03, 0x69, 0xA1))
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.ellipse([-60, 210, 224, 420], fill=(255, 255, 255, 22))
    od.ellipse([40, -70, 250, 120], fill=(255, 255, 255, 18))
    # 给图标衬一层极淡白底圆角框，增强与天蓝背景的对比度
    od.rounded_rectangle([30, 74, 134, 178], radius=24, fill=(255, 255, 255, 235))
    bg = Image.alpha_composite(bg, overlay)

    icon = Image.open(icon_path).convert("RGBA").resize((96, 96), Image.Resampling.LANCZOS)
    bg.paste(icon, ((w - 96) // 2, 78), icon)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    bg.convert("RGB").save(out_path, format="BMP")
    print(f"[已生成] {out_path} ({w}x{h} BMP)")


def main() -> int:
    svg_path = PROJECT_ROOT / "frontend" / "assets" / "app-icon.svg"
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_path.write_text(ICON_SVG.strip() + "\n", encoding="utf-8")
    print(f"[已生成] {svg_path}")

    master_png = PROJECT_ROOT / "src-tauri" / "icons" / "app-icon.png"
    generate_app_icon_png(master_png, 1024)

    fe_png = PROJECT_ROOT / "frontend" / "assets" / "app-icon.png"
    Image.open(master_png).resize((256, 256), Image.Resampling.LANCZOS).save(fe_png, format="PNG")
    print(f"[已生成] {fe_png}")

    sidebar_bmp = PROJECT_ROOT / "installer" / "assets" / "wizard_sidebar.bmp"
    generate_wizard_sidebar_bmp(sidebar_bmp, master_png)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

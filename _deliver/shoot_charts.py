"""
[INPUT]: 依赖本机 Chrome 无头模式；读取三个课题 output/*.html
[OUTPUT]: 把每张图表渲染成 PNG 到 _deliver/charts/，供 PPT 插图
[POS]: 交付物生成辅助脚本。与课程源码隔离，不参与三课题运行
[PROTOCOL]: 更新本头后同步检查 ../CLAUDE.md
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(r"D:\crawler-course")
OUT = Path(__file__).resolve().parent / "charts"

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

CHARTS = [
    ("topic1_weather", "temp_trend",   "w1_temp_trend"),
    ("topic1_weather", "weather_pie",  "w2_weather_pie"),
    ("topic1_weather", "advice_bar",   "w3_advice_bar"),
    ("topic2_market",  "prov_bar",     "m1_prov_bar"),
    ("topic2_market",  "price_box",    "m2_price_box"),
    ("topic2_market",  "city_top",     "m3_city_top"),
    ("topic2_market",  "dist_table",   "m4_dist_table"),
    ("topic2_market",  "dist_pie",     "m5_dist_pie"),
    ("topic3_jd",      "brand_bar",    "j1_brand_bar"),
    ("topic3_jd",      "ram_pie",      "j2_ram_pie"),
    ("topic3_jd",      "price_comment_scatter", "j3_scatter"),
    ("topic3_jd",      "value_top",    "j4_value_top"),
]


def find_chrome():
    for c in CHROME_CANDIDATES:
        if Path(c).exists():
            return c
    return None


def shoot(chrome, html_path: Path, png_path: Path, w=1400, h=900) -> bool:
    cmd = [
        chrome,
        "--headless=new",
        "--disable-gpu",
        "--hide-scrollbars",
        "--no-sandbox",
        "--force-device-scale-factor=2",   # 2 倍像素，投影时不糊
        f"--window-size={w},{h}",
        "--virtual-time-budget=6000",      # 等 echarts 画完
        f"--screenshot={png_path}",
        html_path.as_uri(),
    ]
    subprocess.run(cmd, capture_output=True, timeout=90)
    if not (png_path.exists() and png_path.stat().st_size > 5000):
        return False
    crop_white(png_path)
    return True


def crop_white(png_path: Path, pad: int = 24, thresh: int = 246) -> None:
    """裁掉四周的白边。

    pyecharts 生成的页面高度固定，图只占上部，直接截图会带一大片空白；
    放进 PPT 后图片框内会缩得很小。这里按像素扫描非白区域后裁切，
    只留 pad 像素留白。
    """
    from PIL import Image

    im = Image.open(png_path).convert("RGB")
    w, h = im.size
    px = im.load()

    def row_blank(y):
        return all(px[x, y][0] >= thresh and px[x, y][1] >= thresh
                   and px[x, y][2] >= thresh for x in range(0, w, 4))

    def col_blank(x):
        return all(px[x, y][0] >= thresh and px[x, y][1] >= thresh
                   and px[x, y][2] >= thresh for y in range(0, h, 4))

    top = 0
    while top < h - 1 and row_blank(top):
        top += 1
    bottom = h - 1
    while bottom > top and row_blank(bottom):
        bottom -= 1
    left = 0
    while left < w - 1 and col_blank(left):
        left += 1
    right = w - 1
    while right > left and col_blank(right):
        right -= 1

    box = (max(0, left - pad), max(0, top - pad),
           min(w, right + pad), min(h, bottom + pad))
    if box[2] - box[0] > 200 and box[3] - box[1] > 150:
        im.crop(box).save(png_path)


def main():
    chrome = find_chrome()
    if not chrome:
        print("找不到 Chrome / Edge，无法截图", file=sys.stderr)
        return 1
    print("浏览器:", chrome)
    OUT.mkdir(parents=True, exist_ok=True)

    ok = fail = 0
    for topic, name, alias in CHARTS:
        src = ROOT / topic / "output" / f"{name}.html"
        dst = OUT / f"{alias}.png"
        if not src.exists():
            print(f"  [跳过] 源文件不存在 {src}")
            fail += 1
            continue
        if shoot(chrome, src, dst):
            print(f"  [OK] {alias}.png  {dst.stat().st_size//1024} KB")
            ok += 1
        else:
            print(f"  [失败] {alias}  产出为空")
            fail += 1

    print(f"\n完成 {ok} 张，失败 {fail} 张 -> {OUT}")
    return 0 if fail == 0 else 2


if __name__ == "__main__":
    sys.exit(main())

"""Runs in CI right after `npx cap add android`:
generates the app icon / splash / notification icon, patches the manifest and styles,
and copies google-services.json (if you added it) into the Android project."""
import glob, math, os, shutil
from PIL import Image, ImageDraw

RES = "android/app/src/main/res"
BG, EM, WHT = (8, 12, 9, 255), (61, 220, 132, 255), (255, 255, 255, 255)
S = 2000
K = S / 1000.0


def scissors(color):
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    P = (500, 440)
    for ring, tip in (((360, 760), (700, 110)), ((640, 760), (300, 110))):
        vx, vy = tip[0] - P[0], tip[1] - P[1]
        L = math.hypot(vx, vy)
        ux, uy = vx / L, vy / L
        nx, ny = -uy, ux
        bx, by = P[0] - ux * 70, P[1] - uy * 70
        poly = [(bx + nx * 40, by + ny * 40), (tip[0] + nx * 4, tip[1] + ny * 4),
                (tip[0] - nx * 4, tip[1] - ny * 4), (bx - nx * 40, by - ny * 40)]
        d.polygon([(x * K, y * K) for x, y in poly], fill=color)
        d.line([(ring[0] * K, ring[1] * K), (bx * K, by * K)], fill=color, width=int(54 * K))
        rx, ry, th = 105, 125, 46
        cx, cy = ring[0], ring[1] + 60
        d.ellipse([(cx - rx) * K, (cy - ry) * K, (cx + rx) * K, (cy + ry) * K], fill=color)
        d.ellipse([(cx - rx + th) * K, (cy - ry + th) * K, (cx + rx - th) * K, (cy + ry - th) * K], fill=(0, 0, 0, 0))
    r = 24
    d.ellipse([(P[0] - r) * K, (P[1] - r) * K, (P[0] + r) * K, (P[1] + r) * K], fill=(0, 0, 0, 0))
    return img


def fit(layer, size, scale):
    c = layer.crop(layer.getbbox())
    f = size * scale / max(c.size)
    c = c.resize((max(1, round(c.width * f)), max(1, round(c.height * f))), Image.LANCZOS)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(c, ((size - c.width) // 2, (size - c.height) // 2), c)
    return out


em, wht = scissors(EM), scissors(WHT)

for dens, px in {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}.items():
    d_ = f"{RES}/mipmap-{dens}"
    os.makedirs(d_, exist_ok=True)
    fit(em, round(px * 108 / 48), 0.56).save(f"{d_}/ic_launcher_foreground.png")
    big = px * 4
    base = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    m = Image.new("L", (big, big), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, big - 1, big - 1], radius=int(big * 0.22), fill=255)
    base.paste(Image.new("RGBA", (big, big), BG), (0, 0), m)
    base.alpha_composite(fit(em, big, 0.62))
    base.resize((px, px), Image.LANCZOS).save(f"{d_}/ic_launcher.png")
    rb = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    rm = Image.new("L", (big, big), 0)
    ImageDraw.Draw(rm).ellipse([0, 0, big - 1, big - 1], fill=255)
    rb.paste(Image.new("RGBA", (big, big), BG), (0, 0), rm)
    rb.alpha_composite(fit(em, big, 0.56))
    rb.resize((px, px), Image.LANCZOS).save(f"{d_}/ic_launcher_round.png")

for dens, px in {"mdpi": 24, "hdpi": 36, "xhdpi": 48, "xxhdpi": 72, "xxxhdpi": 96}.items():
    os.makedirs(f"{RES}/drawable-{dens}", exist_ok=True)
    fit(wht, px * 8, 0.92).resize((px, px), Image.LANCZOS).save(f"{RES}/drawable-{dens}/ic_stat_notify.png")

for f in glob.glob(f"{RES}/drawable*/splash.png"):
    w, h = Image.open(f).size
    im = Image.new("RGBA", (w, h), BG)
    side = int(min(w, h) * 0.32)
    im.alpha_composite(fit(em, side, 1.0), ((w - side) // 2, (h - side) // 2))
    im.convert("RGB").save(f)

with open(f"{RES}/values/ic_launcher_background.xml", "w") as fh:
    fh.write('''<?xml version="1.0" encoding="utf-8"?>
<resources>
    <color name="ic_launcher_background">#080C09</color>
    <color name="splash_background">#080C09</color>
    <color name="notify_accent">#3DDC84</color>
</resources>
''')

# manifest: default FCM notification icon + colour
mp = "android/app/src/main/AndroidManifest.xml"
s = open(mp).read()
if "default_notification_icon" not in s:
    meta = '''
        <meta-data
            android:name="com.google.firebase.messaging.default_notification_icon"
            android:resource="@drawable/ic_stat_notify" />
        <meta-data
            android:name="com.google.firebase.messaging.default_notification_color"
            android:resource="@color/notify_accent" />

        <activity'''
    assert "\n        <activity" in s, "activity tag not found in manifest"
    s = s.replace("\n        <activity", meta, 1)
    open(mp, "w").write(s)

# splash background colour
sp = f"{RES}/values/styles.xml"
s = open(sp).read()
if "windowSplashScreenBackground" not in s:
    old = '<item name="android:background">@drawable/splash</item>'
    assert old in s, "splash style line not found"
    s = s.replace(old, old + '\n        <item name="windowSplashScreenBackground">@color/splash_background</item>')
    open(sp, "w").write(s)

# full-screen: draw under the camera cut-out + dark window background (no white flashes)
if "windowLayoutInDisplayCutoutMode" not in open(sp).read():
    s = open(sp).read()
    old = '<item name="android:background">@null</item>'
    assert s.count(old) == 1, "NoActionBar style line not found"
    s = s.replace(old, old + """
        <item name="android:windowLayoutInDisplayCutoutMode">shortEdges</item>
        <item name="android:windowBackground">@color/splash_background</item>""")
    open(sp, "w").write(s)

# Firebase push config (optional)
if os.path.exists("google-services.json"):
    shutil.copy("google-services.json", "android/app/google-services.json")
    print("google-services.json copied")
print("setup_android: done")

"""Runs in CI right after `npx cap add android`:
builds the app icon / splash from mascot.png, makes the notification icon, patches the manifest and
styles (full screen, camera cut-out), and copies google-services.json (if you added it)."""
import glob, math, os, re, shutil
from PIL import Image, ImageDraw, ImageFilter

RES = "android/app/src/main/res"
BG_DARK = (8, 12, 9, 255)
GLOW = (61, 220, 132)
MASCOT = Image.open("mascot.png").convert("RGBA")


def gradient_bg(size):
    """Dark-green radial background like the app's header."""
    g = Image.radial_gradient("L").resize((size, size), Image.BICUBIC)   # 0 centre -> 255 edge
    inner = Image.new("RGBA", (size, size), (26, 112, 62, 255))
    outer = Image.new("RGBA", (size, size), (6, 34, 19, 255))
    return Image.composite(outer, inner, g)


def mascot_layer(size, h_ratio, glow=True):
    """Transparent size x size canvas with the mascot centred (height = size*h_ratio) and a soft green glow."""
    h = max(1, round(size * h_ratio))
    w = max(1, round(MASCOT.width * h / MASCOT.height))
    m = MASCOT.resize((w, h), Image.LANCZOS)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    pos = ((size - w) // 2, (size - h) // 2)
    if glow:
        a = Image.new("L", (size, size), 0)
        a.paste(m.split()[3], pos)
        a = a.filter(ImageFilter.GaussianBlur(max(1, size * 0.02)))
        a = a.point(lambda v: int(v * 0.7))
        out.paste(Image.new("RGBA", (size, size), GLOW + (255,)), (0, 0), a)
    out.alpha_composite(m, pos)
    return out


def icon_square(size, h_ratio, radius=0.22):
    big = size * 4
    base = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, big - 1, big - 1], radius=int(big * radius), fill=255)
    base.paste(gradient_bg(big), (0, 0), mask)
    base.alpha_composite(mascot_layer(big, h_ratio))
    return base.resize((size, size), Image.LANCZOS)


def icon_round(size, h_ratio):
    big = size * 4
    base = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, big - 1, big - 1], fill=255)
    base.paste(gradient_bg(big), (0, 0), mask)
    base.alpha_composite(mascot_layer(big, h_ratio))
    return base.resize((size, size), Image.LANCZOS)


# ---- launcher icons (adaptive + legacy) ----
for dens, px in {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}.items():
    d_ = f"{RES}/mipmap-{dens}"
    os.makedirs(d_, exist_ok=True)
    full = round(px * 108 / 48)
    mascot_layer(full * 2, 0.54).resize((full, full), Image.LANCZOS).save(f"{d_}/ic_launcher_foreground.png")
    gradient_bg(full).save(f"{d_}/ic_launcher_background.png")
    icon_square(px, 0.80).save(f"{d_}/ic_launcher.png")
    icon_round(px, 0.74).save(f"{d_}/ic_launcher_round.png")

for xml in ("ic_launcher.xml", "ic_launcher_round.xml"):
    p_ = f"{RES}/mipmap-anydpi-v26/{xml}"
    if os.path.exists(p_):
        t = open(p_).read()
        if "@color/ic_launcher_background" in t:
            open(p_, "w").write(t.replace("@color/ic_launcher_background", "@mipmap/ic_launcher_background"))

# ---- notification small icon: white scissors silhouette (must be single colour) ----
S, K = 2000, 2.0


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


wht = scissors((255, 255, 255, 255))
for dens, px in {"mdpi": 24, "hdpi": 36, "xhdpi": 48, "xxhdpi": 72, "xxxhdpi": 96}.items():
    os.makedirs(f"{RES}/drawable-{dens}", exist_ok=True)
    fit(wht, px * 8, 0.92).resize((px, px), Image.LANCZOS).save(f"{RES}/drawable-{dens}/ic_stat_notify.png")

# ---- splash (Android < 12) ----
for f in glob.glob(f"{RES}/drawable*/splash.png"):
    w, h = Image.open(f).size
    im = Image.new("RGBA", (w, h), BG_DARK)
    side = int(min(w, h) * 0.5)
    im.alpha_composite(mascot_layer(side, 0.86), ((w - side) // 2, (h - side) // 2))
    im.convert("RGB").save(f)

with open(f"{RES}/values/ic_launcher_background.xml", "w") as fh:
    fh.write('''<?xml version="1.0" encoding="utf-8"?>
<resources>
    <color name="ic_launcher_background">#0A2A16</color>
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
        <meta-data
            android:name="com.google.firebase.messaging.default_notification_channel_id"
            android:value="turns" />

        <activity'''
    assert "\n        <activity" in s, "activity tag not found in manifest"
    s = s.replace("\n        <activity", meta, 1)
    open(mp, "w").write(s)

# Android 13+: runtime notification permission must be declared or the system never shows the prompt
s = open(mp).read()
if "POST_NOTIFICATIONS" not in s:
    s = s.replace("</manifest>", '    <uses-permission android:name="android.permission.POST_NOTIFICATIONS" />\n</manifest>', 1)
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

# smoothness: many phones keep apps that are not whitelisted at 60 Hz even though Chrome gets 120 Hz.
# MainActivity asks Android for the highest refresh rate at the current resolution (safe: wrapped in try/catch,
# and the patch is skipped if MainActivity was customised).
HRR_IMPORTS = """import android.os.Build;
import android.os.Bundle;
import android.view.Display;
import android.view.Window;
import android.view.WindowManager;
"""
HRR_CLASS = """public class MainActivity extends BridgeActivity {
    @Override
    public void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        requestHighRefreshRate();
    }

    @Override
    public void onResume() {
        super.onResume();
        requestHighRefreshRate();
    }

    private void requestHighRefreshRate() {
        try {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.M) return;
            Window window = getWindow();
            Display display = getWindowManager().getDefaultDisplay();
            Display.Mode current = display.getMode();
            Display.Mode best = current;
            for (Display.Mode m : display.getSupportedModes()) {
                if (m.getPhysicalWidth() == current.getPhysicalWidth()
                        && m.getPhysicalHeight() == current.getPhysicalHeight()
                        && m.getRefreshRate() > best.getRefreshRate()) {
                    best = m;
                }
            }
            WindowManager.LayoutParams lp = window.getAttributes();
            lp.preferredDisplayModeId = best.getModeId();
            window.setAttributes(lp);
        } catch (Throwable ignored) {
        }
    }
}"""
try:
    for mf in glob.glob("android/app/src/main/java/**/MainActivity.java", recursive=True):
        src = open(mf, encoding="utf-8").read()
        if "requestHighRefreshRate" in src:
            continue
        m = re.search(r"public\s+class\s+MainActivity\s+extends\s+BridgeActivity\s*\{\s*\}", src)
        if not m:
            print("MainActivity has custom code - high refresh rate patch skipped")
            continue
        src = src[:m.start()] + HRR_CLASS + src[m.end():]
        src = re.sub(r"(^package\s+[\w.]+;[^\n]*\n)", lambda x: x.group(1) + "\n" + HRR_IMPORTS, src, count=1, flags=re.M)
        open(mf, "w", encoding="utf-8").write(src)
        print("MainActivity patched: high refresh rate requested")
except Exception as e:
    print("MainActivity patch skipped:", e)

# Firebase push config (optional)
if os.path.exists("google-services.json"):
    shutil.copy("google-services.json", "android/app/google-services.json")
    print("google-services.json copied")
print("setup_android: done")

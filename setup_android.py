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

# ---- native helper plugin: battery whitelist + OEM autostart screens (keeps FCM alive after swipe on aggressive ROMs) ----
BT_PLUGIN = """package __PKG__;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.content.ComponentName;
import android.content.ContentResolver;
import android.media.AudioAttributes;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.PowerManager;
import android.provider.Settings;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

@CapacitorPlugin(name = "BTNative")
public class BTNativePlugin extends Plugin {

    private static final String[][] AUTOSTART = {
        {"com.miui.securitycenter", "com.miui.permcenter.autostart.AutoStartManagementActivity"},
        {"com.coloros.safecenter", "com.coloros.safecenter.permission.startup.StartupAppListActivity"},
        {"com.coloros.safecenter", "com.coloros.safecenter.startupapp.StartupAppListActivity"},
        {"com.oppo.safe", "com.oppo.safe.permission.startup.StartupAppListActivity"},
        {"com.vivo.permissionmanager", "com.vivo.permissionmanager.activity.BgStartUpManagerActivity"},
        {"com.iqoo.secure", "com.iqoo.secure.ui.phoneoptimize.AddWhiteListActivity"},
        {"com.huawei.systemmanager", "com.huawei.systemmanager.startupmgr.ui.StartupNormalAppListActivity"},
        {"com.huawei.systemmanager", "com.huawei.systemmanager.optimize.process.ProtectActivity"},
        {"com.oneplus.security", "com.oneplus.security.chainlaunch.view.ChainLaunchAppListActivity"},
        {"com.samsung.android.lool", "com.samsung.android.sm.ui.battery.BatteryActivity"},
        {"com.asus.mobilemanager", "com.asus.mobilemanager.autostart.AutoStartActivity"}
    };

    private void openDetails() {
        try {
            Intent i = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + getContext().getPackageName()));
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            getContext().startActivity(i);
        } catch (Throwable ignored) {
        }
    }

    private static final String RING_CH = "turn_ring_v2";

    @PluginMethod
    public void createRingChannel(PluginCall call) {
        try {
            if (Build.VERSION.SDK_INT >= 26) {
                NotificationManager nm = (NotificationManager) getContext().getSystemService(Context.NOTIFICATION_SERVICE);
                // القناة القديمة قد تكون أُنشئت بإعدادات خاطئة أو كُتم صوتها، ولا يمكن تعديلها برمجياً: نحذفها
                try {
                    nm.deleteNotificationChannel("turn_ring");
                } catch (Throwable ignored) {
                }
                String pkg = getContext().getPackageName();
                int resId = getContext().getResources().getIdentifier("ring", "raw", pkg);
                Uri snd = resId != 0
                        ? Uri.parse(ContentResolver.SCHEME_ANDROID_RESOURCE + "://" + pkg + "/" + resId)
                        : Settings.System.DEFAULT_NOTIFICATION_URI;
                AudioAttributes aa = new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_ALARM)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                        .build();
                NotificationChannel ch = new NotificationChannel(RING_CH, "دورك - رنين", NotificationManager.IMPORTANCE_HIGH);
                ch.setDescription("رنين عالٍ عندما يحين دورك");
                ch.setSound(snd, aa);
                ch.enableVibration(true);
                ch.setVibrationPattern(new long[]{0, 900, 400, 900, 400, 900, 400, 900, 400, 900, 400, 900, 400, 900});
                ch.enableLights(true);
                ch.setLightColor(0xFF3DDC84);
                ch.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
                try {
                    ch.setBypassDnd(true);
                } catch (Throwable ignored) {
                }
                nm.createNotificationChannel(ch);
            }
        } catch (Throwable ignored) {
        }
        call.resolve();
    }

    // حالة قناة الرنين: هل صوتها مكتوم أو أهميتها منخفضة أو الإشعارات معطّلة للتطبيق؟
    @PluginMethod
    public void ringChannelStatus(PluginCall call) {
        JSObject r = new JSObject();
        r.put("importance", -1);
        r.put("silent", false);
        r.put("appEnabled", true);
        try {
            NotificationManager nm = (NotificationManager) getContext().getSystemService(Context.NOTIFICATION_SERVICE);
            if (Build.VERSION.SDK_INT >= 24) {
                r.put("appEnabled", nm.areNotificationsEnabled());
            }
            if (Build.VERSION.SDK_INT >= 26) {
                NotificationChannel ch = nm.getNotificationChannel(RING_CH);
                if (ch != null) {
                    r.put("importance", ch.getImportance());
                    r.put("silent", ch.getSound() == null);
                }
            }
        } catch (Throwable ignored) {
        }
        call.resolve(r);
    }

    // يفتح إعدادات قناة الرنين مباشرة ليفعّل الزبون الصوت/النوافذ المنبثقة
    @PluginMethod
    public void openRingChannelSettings(PluginCall call) {
        try {
            Intent i;
            if (Build.VERSION.SDK_INT >= 26) {
                i = new Intent(Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS);
                i.putExtra(Settings.EXTRA_APP_PACKAGE, getContext().getPackageName());
                i.putExtra(Settings.EXTRA_CHANNEL_ID, RING_CH);
            } else {
                i = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + getContext().getPackageName()));
            }
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            getContext().startActivity(i);
        } catch (Throwable t) {
            openDetails();
        }
        call.resolve();
    }

    @PluginMethod
    public void isIgnoringBattery(PluginCall call) {
        boolean v = true;
        try {
            if (Build.VERSION.SDK_INT >= 23) {
                PowerManager pm = (PowerManager) getContext().getSystemService(Context.POWER_SERVICE);
                v = pm != null && pm.isIgnoringBatteryOptimizations(getContext().getPackageName());
            }
        } catch (Throwable ignored) {
        }
        JSObject r = new JSObject();
        r.put("value", v);
        call.resolve(r);
    }

    @PluginMethod
    public void requestIgnoreBattery(PluginCall call) {
        try {
            Intent i = new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + getContext().getPackageName()));
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            getContext().startActivity(i);
        } catch (Throwable t) {
            openDetails();
        }
        call.resolve();
    }

    @PluginMethod
    public void openAutoStart(PluginCall call) {
        boolean opened = false;
        for (String[] c : AUTOSTART) {
            try {
                Intent i = new Intent();
                i.setComponent(new ComponentName(c[0], c[1]));
                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                getContext().startActivity(i);
                opened = true;
                break;
            } catch (Throwable ignored) {
            }
        }
        if (!opened) openDetails();
        JSObject r = new JSObject();
        r.put("opened", opened);
        r.put("maker", Build.MANUFACTURER);
        call.resolve(r);
    }

    @PluginMethod
    public void openAppSettings(PluginCall call) {
        openDetails();
        call.resolve();
    }

    // الودجت: يحفظ آخر حالة للدور ثم يحدّث كل نسخ الودجت على الشاشة الرئيسية
    @PluginMethod
    public void updateWidget(PluginCall call) {
        Context c = getContext();
        c.getSharedPreferences("bt_widget", Context.MODE_PRIVATE).edit()
            .putString("count", call.getString("count", "0"))
            .putString("line", call.getString("line", ""))
            .apply();
        BTWidget.refresh(c);
        call.resolve();
    }
}
"""
try:
    for mf in glob.glob("android/app/src/main/java/**/MainActivity.java", recursive=True):
        src = open(mf, encoding="utf-8").read()
        pkg = re.search(r"^package\s+([\w.]+);", src, re.M).group(1)
        if "BTNativePlugin" not in src:
            if "super.onCreate(savedInstanceState);" not in src:
                print("MainActivity has no onCreate - BTNative plugin skipped")
                continue
            src = src.replace("super.onCreate(savedInstanceState);",
                              "registerPlugin(BTNativePlugin.class);\n        super.onCreate(savedInstanceState);", 1)
            open(mf, "w", encoding="utf-8").write(src)
        open(os.path.join(os.path.dirname(mf), "BTNativePlugin.java"), "w", encoding="utf-8").write(BT_PLUGIN.replace("__PKG__", pkg))
        print("BTNativePlugin added to package", pkg)
except Exception as e:
    print("BTNative plugin skipped:", e)

# permission to ask the user to exempt the app from battery optimisation (sideloaded APK only)
s2 = open(mp).read()
if "REQUEST_IGNORE_BATTERY_OPTIMIZATIONS" not in s2:
    s2 = s2.replace("</manifest>", '    <uses-permission android:name="android.permission.REQUEST_IGNORE_BATTERY_OPTIMIZATIONS" />\n</manifest>', 1)
    open(mp, "w").write(s2)

# ---- ringtone for "your turn" (generated here, no extra file to upload): ~30 s phone-style ring ----
import struct, wave
os.makedirs(f"{RES}/raw", exist_ok=True)
RATE, DUR = 16000, 30
samples = []
for n in range(RATE * DUR):
    t = n / RATE
    ph = t % 1.5                                   # one "ring" cycle = 1.5 s: three beeps then rest
    v = 0.0
    for k in range(3):
        a = k * 0.36
        if a <= ph < a + 0.24:
            x = ph - a
            env = min(1.0, x / 0.01, (0.24 - x) / 0.03)
            v = env * (0.6 * math.sin(2 * math.pi * 1175 * t) + 0.4 * math.sin(2 * math.pi * 1568 * t))
    samples.append(int(max(-1, min(1, v * 0.95)) * 32767))
with wave.open(f"{RES}/raw/ring.wav", "wb") as wf:
    wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(RATE)
    wf.writeframes(struct.pack("<%dh" % len(samples), *samples))
print("ring.wav created")

# ---- home-screen widget: waiting count + current customer (fed by the app via BTNative.updateWidget) ----
W_JAVA = """package __PKG__;

import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.widget.RemoteViews;

public class BTWidget extends AppWidgetProvider {
    @Override
    public void onUpdate(Context c, AppWidgetManager m, int[] ids) {
        for (int id : ids) m.updateAppWidget(id, build(c));
    }

    static RemoteViews build(Context c) {
        SharedPreferences p = c.getSharedPreferences("bt_widget", Context.MODE_PRIVATE);
        RemoteViews v = new RemoteViews(c.getPackageName(), R.layout.bt_widget);
        v.setTextViewText(R.id.w_count, p.getString("count", "0"));
        v.setTextViewText(R.id.w_line, p.getString("line", ""));
        Intent i = new Intent(c, MainActivity.class);
        v.setOnClickPendingIntent(R.id.w_root, PendingIntent.getActivity(c, 0, i,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE));
        return v;
    }

    static void refresh(Context c) {
        AppWidgetManager m = AppWidgetManager.getInstance(c);
        for (int id : m.getAppWidgetIds(new ComponentName(c, BTWidget.class))) m.updateAppWidget(id, build(c));
    }
}
"""
W_LAYOUT = """<?xml version="1.0" encoding="utf-8"?>
<LinearLayout xmlns:android="http://schemas.android.com/apk/res/android"
    android:id="@+id/w_root" android:layout_width="match_parent" android:layout_height="match_parent"
    android:orientation="vertical" android:gravity="center" android:padding="12dp"
    android:background="@drawable/bt_widget_bg">
    <TextView android:id="@+id/w_count" android:layout_width="wrap_content" android:layout_height="wrap_content"
        android:text="0" android:textColor="#E3F56B" android:textSize="36sp" android:textStyle="bold" />
    <TextView android:layout_width="wrap_content" android:layout_height="wrap_content"
        android:text="في الانتظار" android:textColor="#B3FFFFFF" android:textSize="13sp" />
    <TextView android:id="@+id/w_line" android:layout_width="wrap_content" android:layout_height="wrap_content"
        android:layout_marginTop="6dp" android:textColor="#FFFFFF" android:textSize="14sp"
        android:maxLines="1" android:ellipsize="end" />
</LinearLayout>
"""
W_BG = """<?xml version="1.0" encoding="utf-8"?>
<shape xmlns:android="http://schemas.android.com/apk/res/android" android:shape="rectangle">
    <gradient android:startColor="#E6232D16" android:endColor="#E60A0F0B" android:angle="270" />
    <corners android:radius="26dp" />
    <stroke android:width="1dp" android:color="#55E3F56B" />
</shape>
"""
W_INFO = """<?xml version="1.0" encoding="utf-8"?>
<appwidget-provider xmlns:android="http://schemas.android.com/apk/res/android"
    android:minWidth="110dp" android:minHeight="110dp"
    android:targetCellWidth="2" android:targetCellHeight="2"
    android:resizeMode="horizontal|vertical" android:updatePeriodMillis="0"
    android:initialLayout="@layout/bt_widget" android:previewLayout="@layout/bt_widget"
    android:widgetCategory="home_screen" />
"""
W_RECEIVER = """    <receiver android:name=".BTWidget" android:exported="false" android:label="@string/app_name">
            <intent-filter>
                <action android:name="android.appwidget.action.APPWIDGET_UPDATE" />
            </intent-filter>
            <meta-data android:name="android.appwidget.provider" android:resource="@xml/bt_widget_info" />
        </receiver>
    </application>"""
try:
    for mf in glob.glob("android/app/src/main/java/**/MainActivity.java", recursive=True):
        pkg = re.search(r"^package\s+([\w.]+);", open(mf, encoding="utf-8").read(), re.M).group(1)
        open(os.path.join(os.path.dirname(mf), "BTWidget.java"), "w", encoding="utf-8").write(W_JAVA.replace("__PKG__", pkg))
    for d, name, body in (("layout", "bt_widget.xml", W_LAYOUT), ("drawable", "bt_widget_bg.xml", W_BG), ("xml", "bt_widget_info.xml", W_INFO)):
        os.makedirs(f"{RES}/{d}", exist_ok=True)
        open(f"{RES}/{d}/{name}", "w", encoding="utf-8").write(body)
    s3 = open(mp, encoding="utf-8").read()
    if "BTWidget" not in s3:
        open(mp, "w", encoding="utf-8").write(s3.replace("</application>", W_RECEIVER, 1))
    print("home-screen widget added")
except Exception as e:
    print("widget skipped:", e)

# Firebase push config (optional)
if os.path.exists("google-services.json"):
    shutil.copy("google-services.json", "android/app/google-services.json")
    print("google-services.json copied")
print("setup_android: done")

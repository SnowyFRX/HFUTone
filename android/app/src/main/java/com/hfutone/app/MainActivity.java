package com.hfutone.app;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.content.ContentValues;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.PowerManager;
import android.provider.MediaStore;
import android.provider.Settings;
import android.util.Base64;
import android.util.Log;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.ValueCallback;
import android.webkit.WebBackForwardList;
import android.webkit.WebChromeClient;
import android.webkit.WebHistoryItem;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.OutputStream;
import java.lang.ref.WeakReference;
import java.nio.charset.StandardCharsets;

/**
 * 原生外壳。
 *
 * 职责只有三件：把 apk 里 assets/web 解压到应用私有目录、拉起内嵌 Python 跑桌面版
 * 那套 HTTP 服务、用 WebView 打开本地地址。业务逻辑与界面全部复用桌面版源码，
 * 这样两边功能始终一致，也避免把 5000 行 Python 重写成 Java。
 *
 * 解压 + 起服务这一步抽在 {@link Boot} 里：KeepAliveService 在进程被回收后
 * 单独重启时也要走同一套逻辑，否则界面不出现、HTTP 服务也没起，签到守护就是断的。
 */
public class MainActivity extends Activity {
    private static final String TAG = "HFUTone";
    public static final String EXTRA_JUMP_TAB = "hfutone_jump_tab";
    public static final String EXTRA_JUMP_PLATFORM = "hfutone_jump_platform";
    private static final String EXTRA_JUMP_TOKEN = "hfutone_jump_token";
    private static final String PREF_JUMP_TOKEN = "jump_token";
    private static volatile String cachedJumpToken = null;
    private static volatile long lastRenderRecreateAt = 0L;
    private WebView web;
    private View splashView;
    private volatile boolean pageLoaded = false;
    private volatile boolean clearHistoryOnLoad = true;
    private volatile String loadedBootUrl = "";
    private volatile boolean booting = false;
    private volatile String pendingJumpTab = "";
    private volatile String pendingJumpPlatform = "";

    private static boolean isLocalAppUrl(String url) {
        return url != null
                && (url.startsWith("http://127.0.0.1") || url.startsWith("http://localhost"));
    }

    /** 二维码/人脸弹层「选图片」的回调：WebView 不会自己拉文件选择器，得在这儿接住。 */
    private ValueCallback<Uri[]> filePathCallback;
    private static final int REQ_PICK_IMAGE = 0x51;

    /** 人脸现场捕获的摄像头权限回调：WebView getUserMedia 触发时动态申请 CAMERA。 */
    private PermissionRequest pendingWebPermission;
    private static final int REQ_CAMERA = 1002;

    /**
     * 电池白名单。
     *
     * 前台服务只能保证「系统愿意留你」时不被杀，国产 ROM 的省电策略照样能清掉整个
     * 进程，签到守护就此静默失效——用户还以为它在跑。这里在首次冷启动弹一次系统
     * 对话框；被拒后不再纠缠（记在 SharedPreferences），用户可随时去系统设置里改。
     */
    private void ensureBatteryWhitelist() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.M) { return; }
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        if (pm == null || pm.isIgnoringBatteryOptimizations(getPackageName())) { return; }
        SharedPreferences sp = getSharedPreferences("hfutone", MODE_PRIVATE);
        if (sp.getBoolean("battery_asked", false)) { return; }
        sp.edit().putBoolean("battery_asked", true).apply();
        // 别把用户直接扔进系统设置：先用自己的弹窗说清楚要干什么，他点了才跳
        web.postDelayed(this::showBatteryDialog, 900);
    }

    private void showBatteryDialog() {
        if (isFinishing()) { return; }
        new AlertDialog.Builder(this)
                .setTitle("让签到守护活过息屏")
                .setMessage("系统在息屏后会清理后台进程，签到守护会静默停止，你不会收到任何提示。\n\n"
                        + "把 HFUTone 排除出电池优化能明显降低被清理的概率。点「去设置」后系统会问一次，选「允许」。")
                .setPositiveButton("去设置", (d, w) -> openBatterySettings())
                .setNegativeButton("以后再说", null)
                .show();
    }

    /** 跳到本应用「签到提醒」通道的通知设置页。

     Android 没有"请求悬浮通知"的 API：heads-up 开关归系统设置，应用只能把
     用户送到那一页，开不开由他自己点。这里用 ACTION_CHANNEL_NOTIFICATION_SETTINGS
     直达具体通道，省得他从应用通知列表里翻。
     */
    private void openChannelSettings() {
        try {
            Intent i = new Intent(Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS);
            i.putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName());
            i.putExtra(Settings.EXTRA_CHANNEL_ID, "hfutone_event_v2");
            startActivity(i);
        } catch (Throwable t) {
            // 个别 ROM 不认 channel 级 Intent，退回应用级通知设置
            Log.w(TAG, "通道设置页打不开：" + t);
            try {
                Intent i = new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS);
                i.putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName());
                startActivity(i);
            } catch (Throwable ignored) {
                // 打不开就算了，不能因此崩
            }
        }
    }

    /** 跳系统设置让用户把本应用从电池优化里排除。首次自动弹，设置页也能手动点。 */
    private void openBatterySettings() {
        try {
            Intent i = new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS);
            i.setData(Uri.parse("package:" + getPackageName()));
            startActivity(i);
            Log.i(TAG, "已请求忽略电池优化");
        } catch (Exception e) {
            // 部分 ROM 阉了这个 Action，退回到列表页让用户自己找
            Log.w(TAG, "电池优化对话框打不开：" + e);
            try {
                startActivity(new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS));
            } catch (Exception ignored) {
                // 打不开就算了，不能因此挡住界面
            }
        }
    }

    /** 跳各品牌的「自启动管理」页；找不到就退到应用详情页。 */
    private void openAutoStartSettings() {
        String[][] targets = {
                {"com.miui.securitycenter", "com.miui.permcenter.autostart.AutoStartManagementActivity"},
                {"com.huawei.systemmanager", "com.huawei.systemmanager.startupmgr.ui.StartupNormalAppListActivity"},
                {"com.huawei.systemmanager", "com.huawei.systemmanager.optimize.process.ProtectActivity"},
                {"com.hihonor.systemmanager", "com.hihonor.systemmanager.startupmgr.ui.StartupNormalAppListActivity"},
                {"com.coloros.safecenter", "com.coloros.safecenter.permission.startup.StartupAppListActivity"},
                {"com.coloros.safecenter", "com.coloros.safecenter.startupapp.StartupAppListActivity"},
                {"com.oppo.safe", "com.oppo.safe.permission.startup.StartupAppListActivity"},
                {"com.vivo.permissionmanager", "com.vivo.permissionmanager.activity.BgStartUpManagerActivity"},
                {"com.iqoo.secure", "com.iqoo.secure.ui.phoneoptimize.AddWhiteListActivity"},
                {"com.letv.android.letvsafe", "com.letv.android.letvsafe.AutobootManageActivity"},
                {"com.samsung.android.lool", "com.samsung.android.sm.ui.battery.BatteryActivity"},
        };
        for (String[] t : targets) {
            try {
                Intent i = new Intent();
                i.setComponent(new android.content.ComponentName(t[0], t[1]));
                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                startActivity(i);
                Log.i(TAG, "已打开自启动管理：" + t[0]);
                return;
            } catch (Exception ignored) {
                // 这个品牌没有该页，继续试下一个
            }
        }
        try {
            Intent i = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    Uri.parse("package:" + getPackageName()));
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(i);
        } catch (Exception ignored) {
            // 打不开就算了
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == REQ_PICK_IMAGE) {
            Uri[] picked = null;
            if (resultCode == RESULT_OK && data != null) {
                if (data.getData() != null) {
                    picked = new Uri[]{data.getData()};
                } else if (data.getClipData() != null) {
                    int n = data.getClipData().getItemCount();
                    picked = new Uri[n];
                    for (int i = 0; i < n; i++) {
                        picked[i] = data.getClipData().getItemAt(i).getUri();
                    }
                }
            }
            if (filePathCallback != null) {
                filePathCallback.onReceiveValue(picked);
                filePathCallback = null;
            }
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        if (requestCode == 1001) {
            boolean ok = grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED;
            if (ok) {
                KeepAliveService.repostOngoing();
            } else {
                KeepAliveService.pollNow();
            }
            if (web != null && pageLoaded) {
                web.evaluateJavascript(
                        "window.HFUTRefreshPerms && window.HFUTRefreshPerms()", null);
            }
            return;
        }
        if (requestCode == REQ_CAMERA && pendingWebPermission != null) {
            PermissionRequest req = pendingWebPermission;
            pendingWebPermission = null;
            boolean ok = grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED;
            if (ok) {
                req.grant(req.getResources());
            } else {
                req.deny();
            }
            return;
        }
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        // Android 13+ 通知是运行时权限：不申请的话常驻胶囊和签到横幅都不会出现
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1001);
        }

        web = new WebView(this);
        // 防止 Android 15 / 国产 ROM 全面屏下 WebView 顶进状态栏把顶栏文字裁掉一半；
        // 同时将状态栏与导航栏统一设为与暖纸底色一致的 @color/paper_bg 浅底深字。
        int paperBg = Build.VERSION.SDK_INT >= Build.VERSION_CODES.M
                ? getColor(R.color.paper_bg)
                : getResources().getColor(R.color.paper_bg);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
            getWindow().setStatusBarColor(paperBg);
            getWindow().setNavigationBarColor(paperBg);
            int flags = getWindow().getDecorView().getSystemUiVisibility();
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                flags |= View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                flags |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
            }
            getWindow().getDecorView().setSystemUiVisibility(flags);
        }
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setCacheMode(WebSettings.LOAD_NO_CACHE);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        // WebView 默认白底：Python 起服务的那几百毫秒会先闪一屏纯白。
        // 设成页面自己的暖纸米色，冷启动看起来是一体的。
        web.setBackgroundColor(paperBg);
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onPermissionRequest(final PermissionRequest request) {
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        String[] res = request.getResources();
                        boolean wantVideo = false;
                        for (String r : res) {
                            if (PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(r)) {
                                wantVideo = true;
                                break;
                            }
                        }
                        if (!wantVideo) {
                            request.deny();
                            return;
                        }
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M
                                && checkSelfPermission(Manifest.permission.CAMERA)
                                != PackageManager.PERMISSION_GRANTED) {
                            if (pendingWebPermission != null) {
                                pendingWebPermission.deny();
                            }
                            pendingWebPermission = request;
                            requestPermissions(new String[]{Manifest.permission.CAMERA}, REQ_CAMERA);
                        } else {
                            request.grant(res);
                        }
                    }
                });
            }

            /**
             * 二维码/人脸弹层里的「选图片」：不实现这个回调，<input type=file> 点了
             * 一点反应都没有（安卓 WebView 的默认行为）。
             */
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                             WebChromeClient.FileChooserParams params) {
                if (filePathCallback != null) {
                    filePathCallback.onReceiveValue(null);
                }
                filePathCallback = callback;
                try {
                    Intent intent = new Intent(Intent.ACTION_GET_CONTENT);
                    intent.addCategory(Intent.CATEGORY_OPENABLE);
                    intent.setType("image/*");
                    startActivityForResult(Intent.createChooser(intent, "选择图片"),
                                           REQ_PICK_IMAGE);
                    return true;
                } catch (Exception e) {
                    Log.w(TAG, "拉起图片选择器失败：" + e);
                    filePathCallback = null;
                    return false;
                }
            }
        });

        web.setWebViewClient(new WebViewClient() {
            /**
             * 页面里的 http(s) 链接（比如设置里的「腾讯坐标拾取器」）一律交给系统浏览器。
             * 默认行为是在 WebView 里导航过去 —— 那会把整个 App 页面顶掉，只能杀掉重进。
             */
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, String url) {
                if (isLocalAppUrl(url)) {
                    return false;
                }
                if (url != null && url.startsWith("hfutone://retry-boot")) {
                    startBootThread();
                    return true;
                }
                // 设置页的「关闭电池优化」走这个内部 scheme，不经过系统浏览器
                if (url != null && url.startsWith("hfutone://battery")) {
                    openBatterySettings();
                    return true;
                }
                // 设置页的「允许悬浮提醒」：跳「显示在其他应用上层」授权页
                if (url != null && url.startsWith("hfutone://overlay")) {
                    OverlayAlert.requestPermission(MainActivity.this);
                    return true;
                }
                // 「通知设置」：直达本应用「签到提醒」通道页，用户在那里开悬浮通知。
                // 通道 id 与 KeepAliveService.EVENT_CHANNEL 保持一致。
                if (url != null && url.startsWith("hfutone://notify")) {
                    openChannelSettings();
                    return true;
                }
                // 「自启动管理」：跳各品牌的自启动/后台管理页（国产 ROM 必开一次）
                if (url != null && url.startsWith("hfutone://autostart")) {
                    openAutoStartSettings();
                    return true;
                }
                // 应用内更新：安装已下载的 APK（hfutone://install-apk?file=HFUTone-x.y.z.apk）
                if (url != null && url.startsWith("hfutone://install-apk")) {
                    installDownloadedApk(Uri.parse(url).getQueryParameter("file"));
                    return true;
                }
                // 签到战报：通过 MediaStore 写入系统相册（Android 10+ 免存储权限）
                if (url != null && url.startsWith("hfutone://save-image")) {
                    saveReportImageToGallery(Uri.parse(url).getQueryParameter("file"));
                    return true;
                }
                if (url != null && (url.startsWith("http://") || url.startsWith("https://"))) {
                    try {
                        Intent it = new Intent(Intent.ACTION_VIEW, android.net.Uri.parse(url));
                        it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                        startActivity(it);
                        return true;
                    } catch (Exception ignored) {
                        // 没装浏览器：让 WebView 自己兜着
                    }
                }
                return false;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                super.onPageFinished(view, url);
                if (isLocalAppUrl(url)) {
                    pageLoaded = true;
                    hideLoadingSplash();
                    if (clearHistoryOnLoad) {
                        clearHistoryOnLoad = false;
                        view.clearHistory();
                    }
                    view.evaluateJavascript(
                            "window.HFUTRefreshPerms && window.HFUTRefreshPerms()", null);
                    dispatchPendingJump();
                }
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest req, WebResourceError err) {
                super.onReceivedError(view, req, err);
                if (req == null || !req.isForMainFrame()) { return; }
                pageLoaded = false;
                String desc = err != null && err.getDescription() != null
                        ? String.valueOf(err.getDescription())
                        : "页面加载失败";
                showBootErrorPage("本地页面连接失败", desc + "\nURL: " + req.getUrl());
            }

            @Override
            public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                pageLoaded = false;
                Log.e(TAG, "WebView 渲染进程退出，重建 Activity 恢复页面");
                long now = System.currentTimeMillis();
                if (now - lastRenderRecreateAt > 5000L && !isFinishing()) {
                    lastRenderRecreateAt = now;
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            if (!isFinishing()) {
                                Toast.makeText(MainActivity.this,
                                        "页面渲染进程已重置，正在恢复…", Toast.LENGTH_SHORT).show();
                                recreate();
                            }
                        }
                    });
                }
                return true;
            }
        });
        web.addJavascriptInterface(new NativeBridge(this), "HFUTAndroid");
        // 原生启动遮罩叠加在 WebView 上，避免向 WebView 历史栈写入 about:blank（否则按返回键会退回启动提示页）
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#F7F4ED"));
        root.setFitsSystemWindows(true);
        root.addView(web, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        splashView = buildSplashView();
        root.addView(splashView, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(root);

        // 先显示暖纸面启动页，避免 Python 启动或首次解压期间白屏无反馈
        showLoadingSplash();

        // 电池白名单提示改由前端在首次引导结束/老用户跳过后通过 HFUTAndroid.maybePromptBatteryWhitelist() 触发，
        // 避免冷启动时与 7 步开局引导或紧急公告弹窗叠在一起。

        // debug 包才开 WebView 调试：桌面 chrome://inspect 能直接看到页面控制台，
        // 前端布局/接口问题不用每次 adb logcat 猜。release 包保持关闭。
        if ((getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0) {
            WebView.setWebContentsDebuggingEnabled(true);
        }

        // 前台服务：保证退到后台后 Python 服务与自动签到继续活着
        Intent svc = new Intent(this, KeepAliveService.class);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            startForegroundService(svc);
        } else {
            startService(svc);
        }

        captureJumpIntent(getIntent());
        startBootThread();
    }

    private View buildSplashView() {
        float density = getResources().getDisplayMetrics().density;
        int pad = Math.round(24 * density);
        int gap = Math.round(10 * density);

        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setBackgroundColor(Color.parseColor("#F7F4ED"));
        box.setPadding(pad, pad, pad, pad);
        box.setClickable(true);
        box.setFocusable(true);

        TextView title = new TextView(this);
        title.setText("HFUTone");
        title.setTextColor(Color.parseColor("#1C1C1C"));
        title.setTextSize(TypedValue.COMPLEX_UNIT_SP, 22);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setGravity(Gravity.CENTER);
        box.addView(title);

        TextView sub = new TextView(this);
        sub.setText("正在启动本地服务与界面…");
        sub.setTextColor(Color.parseColor("#8A8578"));
        sub.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        sub.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams subLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        subLp.topMargin = gap;
        box.addView(sub, subLp);
        return box;
    }

    private void showLoadingSplash() {
        runOnUiThread(new Runnable() {
            @Override
            public void run() {
                if (splashView != null) {
                    splashView.setVisibility(View.VISIBLE);
                }
            }
        });
    }

    private void hideLoadingSplash() {
        runOnUiThread(new Runnable() {
            @Override
            public void run() {
                if (splashView != null) {
                    splashView.setVisibility(View.GONE);
                }
            }
        });
    }

    private void loadLocalApp(final String url) {
        if (web == null || url == null || url.isEmpty()) { return; }
        pageLoaded = false;
        loadedBootUrl = url;
        web.loadUrl(url);
    }

    private void showBootErrorPage(final String heading, final String detail) {
        if (web == null || isFinishing()) { return; }
        final String safeH = String.valueOf(heading).replace("&", "&amp;").replace("<", "&lt;");
        final String safeD = String.valueOf(detail).replace("&", "&amp;").replace("<", "&lt;");
        runOnUiThread(new Runnable() {
            @Override
            public void run() {
                if (web == null || isFinishing()) { return; }
                pageLoaded = false;
                clearHistoryOnLoad = true;
                hideLoadingSplash();
                String html = "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                        + "<body style='margin:0;padding:24px;background:#F7F4ED;color:#1C1C1C;font-family:sans-serif'>"
                        + "<h3 style='margin:0 0 12px;color:#B23C3C'>" + safeH + "</h3>"
                        + "<a href='hfutone://retry-boot' style='display:inline-block;padding:10px 18px;background:#1C1C1C;"
                        + "color:#FCFBF8;border-radius:8px;text-decoration:none;font-size:14px;margin-bottom:14px'>重新加载</a>"
                        + "<pre style='white-space:pre-wrap;word-break:break-word;background:#EFECE4;padding:12px;"
                        + "border-radius:8px;font-size:11.5px;line-height:1.5;color:#3D3D3A'>" + safeD + "</pre></body>";
                web.loadDataWithBaseURL("hfutone://boot-error/", html, "text/html", "utf-8", null);
            }
        });
    }

    private void appendBootCrashLog(Throwable t) {
        try {
            File dir = getExternalFilesDir(null);
            if (dir == null) { dir = getFilesDir(); }
            if (dir != null) {
                File f = new File(dir, "crash.log");
                String msg = "=== BootError " + System.currentTimeMillis() + "\n"
                        + Log.getStackTraceString(t) + "\n";
                try (FileOutputStream out = new FileOutputStream(f, true)) {
                    out.write(msg.getBytes(StandardCharsets.UTF_8));
                }
            }
        } catch (Throwable ignored) {}
    }

    private void startBootThread() {
        if (booting) { return; }
        booting = true;
        clearHistoryOnLoad = true;
        showLoadingSplash();
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    Boot.ensure(MainActivity.this);
                    final String url = Boot.url();
                    if (url == null || url.isEmpty()) {
                        throw new IllegalStateException("本地服务端口为空");
                    }
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            loadLocalApp(url);
                        }
                    });
                } catch (Throwable t) {
                    Log.e(TAG, "启动失败", t);
                    appendBootCrashLog(t);
                    showBootErrorPage("启动失败", Log.getStackTraceString(t));
                } finally {
                    booting = false;
                }
            }
        }, "hfutone-boot").start();
    }

    /** 将私有 config/reports/ 下的战报 PNG 通过 MediaStore 写入系统相册（Pictures/HFUTone）。 */
    private void saveReportImageToGallery(String fileName) {
        if (fileName == null || !fileName.matches("^HFUTone-[0-9A-Za-z._-]+\\.png$")) {
            Toast.makeText(this, "图片文件名无效", Toast.LENGTH_SHORT).show();
            return;
        }
        File src = new File(new File(getFilesDir(), "config/reports"), fileName);
        if (!src.isFile()) {
            Toast.makeText(this, "找不到待保存的战报图片", Toast.LENGTH_SHORT).show();
            return;
        }
        try {
            ContentValues cv = new ContentValues();
            cv.put(MediaStore.Images.Media.DISPLAY_NAME, fileName);
            cv.put(MediaStore.Images.Media.MIME_TYPE, "image/png");
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                cv.put(MediaStore.Images.Media.RELATIVE_PATH,
                        Environment.DIRECTORY_PICTURES + "/HFUTone");
                cv.put(MediaStore.Images.Media.IS_PENDING, 1);
            }
            Uri uri = getContentResolver().insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, cv);
            if (uri == null) {
                Toast.makeText(this, "写入相册失败", Toast.LENGTH_SHORT).show();
                return;
            }
            try (FileInputStream in = new FileInputStream(src);
                 OutputStream out = getContentResolver().openOutputStream(uri)) {
                if (out == null) {
                    throw new java.io.IOException("openOutputStream null");
                }
                byte[] buf = new byte[16384];
                int n;
                while ((n = in.read(buf)) > 0) {
                    out.write(buf, 0, n);
                }
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                ContentValues done = new ContentValues();
                done.put(MediaStore.Images.Media.IS_PENDING, 0);
                getContentResolver().update(uri, done, null, null);
            }
            Toast.makeText(this, "战报已保存到系统相册（Pictures/HFUTone）", Toast.LENGTH_SHORT).show();
        } catch (Exception e) {
            Log.w(TAG, "写入相册失败：" + e);
            Toast.makeText(this, "保存到相册失败：" + e.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    /** 拉起系统安装器安装已下载的新版 APK。 */
    private void installDownloadedApk(String fileName) {
        if (!UpdateApkProvider.isSafeName(fileName)) {
            Toast.makeText(this, "安装包文件名无效", Toast.LENGTH_SHORT).show();
            return;
        }
        File apk = UpdateApkProvider.resolveApk(this, fileName);
        if (apk == null || !apk.isFile()) {
            Toast.makeText(this, "安装包不存在，请重新下载", Toast.LENGTH_SHORT).show();
            return;
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                && !getPackageManager().canRequestPackageInstalls()) {
            Toast.makeText(this, "请先允许「安装未知应用」，授权后返回再点安装",
                           Toast.LENGTH_LONG).show();
            try {
                Intent perm = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:" + getPackageName()));
                startActivity(perm);
            } catch (Exception e) {
                Log.w(TAG, "打开未知来源授权页失败：" + e);
            }
            return;
        }
        try {
            Uri uri = UpdateApkProvider.uriFor(fileName);
            Intent it = new Intent(Intent.ACTION_VIEW);
            it.setDataAndType(uri, "application/vnd.android.package-archive");
            it.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(it);
        } catch (Exception e) {
            Log.w(TAG, "拉起系统安装器失败：" + e);
            Toast.makeText(this, "无法拉起系统安装器：" + e.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    private static String getOrCreateJumpToken(android.content.Context ctx) {
        String cached = cachedJumpToken;
        if (cached != null && !cached.isEmpty()) { return cached; }
        synchronized (MainActivity.class) {
            if (cachedJumpToken != null && !cachedJumpToken.isEmpty()) {
                return cachedJumpToken;
            }
            SharedPreferences sp = ctx.getApplicationContext()
                    .getSharedPreferences("hfutone", MODE_PRIVATE);
            String tok = sp.getString(PREF_JUMP_TOKEN, "");
            if (tok == null || tok.isEmpty()) {
                tok = java.util.UUID.randomUUID().toString();
                sp.edit().putString(PREF_JUMP_TOKEN, tok).apply();
            }
            cachedJumpToken = tok;
            return tok;
        }
    }

    /** 统一为内部通知/悬浮横幅构造带私有签名 token 的跳转 Extra，拒绝外部应用伪造。 */
    public static void attachJumpExtras(android.content.Context ctx, Intent intent,
                                        String tab, String platform) {
        if (ctx == null || intent == null || tab == null || tab.isEmpty()) { return; }
        intent.putExtra(EXTRA_JUMP_TAB, tab);
        if (platform != null && !platform.isEmpty()) {
            intent.putExtra(EXTRA_JUMP_PLATFORM, platform);
        }
        intent.putExtra(EXTRA_JUMP_TOKEN, getOrCreateJumpToken(ctx));
    }

    private void captureJumpIntent(Intent intent) {
        if (intent == null) { return; }
        String tab = intent.getStringExtra(EXTRA_JUMP_TAB);
        String plat = intent.getStringExtra(EXTRA_JUMP_PLATFORM);
        String tok = intent.getStringExtra(EXTRA_JUMP_TOKEN);
        intent.removeExtra(EXTRA_JUMP_TAB);
        intent.removeExtra(EXTRA_JUMP_PLATFORM);
        intent.removeExtra(EXTRA_JUMP_TOKEN);
        if (tab == null || tab.isEmpty()) { return; }
        String expected = getOrCreateJumpToken(this);
        if (!expected.equals(tok)) {
            Log.w(TAG, "忽略未通过校验的外部跳转 Intent");
            return;
        }
        pendingJumpTab = tab;
        pendingJumpPlatform = plat != null ? plat : "";
        dispatchPendingJump();
    }

    private void dispatchPendingJump() {
        if (!pageLoaded || web == null) { return; }
        final String rawTab = pendingJumpTab;
        final String rawPlat = pendingJumpPlatform;
        if (rawTab == null || rawTab.isEmpty()) { return; }
        pendingJumpTab = "";
        pendingJumpPlatform = "";
        final String safeTab = ("classroom".equals(rawTab) || "jw".equals(rawTab)
                || "guard".equals(rawTab) || "settings".equals(rawTab)) ? rawTab : "classroom";
        final String safePlat = ("cx".equals(rawPlat) || "ykt".equals(rawPlat)) ? rawPlat : "";
        runOnUiThread(new Runnable() {
            @Override
            public void run() {
                if (web != null && pageLoaded) {
                    web.evaluateJavascript(
                            "window.HFUTMobileJump && window.HFUTMobileJump('"
                                    + safeTab + "','" + safePlat + "')",
                            null);
                }
            }
        });
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        captureJumpIntent(intent);
    }

    @Override
    protected void onResume() {
        super.onResume();
        KeepAliveService.postLifecycle(Boolean.TRUE, null);
        KeepAliveService.pollNow();
        if (web != null) {
            if (pageLoaded) {
                web.evaluateJavascript(
                        "window.HFUTRefreshPerms && window.HFUTRefreshPerms()", null);
            } else if (!booting) {
                String u = Boot.url();
                if (!u.isEmpty() && loadedBootUrl.isEmpty()) {
                    loadLocalApp(u);
                }
            }
        }
    }

    /** 只读权限自检与即时唤醒桥：仅向本地页面暴露系统权限布尔值，不收外部输入。 */
    public static final class NativeBridge {
        private final WeakReference<MainActivity> actRef;

        NativeBridge(MainActivity act) {
            this.actRef = new WeakReference<>(act);
        }

        /**
         * 把 WebView 抓的一帧（base64 JPEG）在本地解成二维码文本。
         *
         * 扫码面板每 200ms 调一次；解码全在本地（ZXing），不联网。
         * 返回 JSON 数组字符串，解不出就是 "[]"。
         */
        @JavascriptInterface
        public String decodeQrFrame(String base64Image) {
            try {
                if (base64Image == null || base64Image.isEmpty()) { return "[]"; }
                byte[] bytes = Base64.decode(base64Image, Base64.DEFAULT);
                String[] texts = QrDecode.decode(bytes);
                JSONArray arr = new JSONArray();
                if (texts != null) {
                    for (String t : texts) {
                        if (t != null && !t.isEmpty()) { arr.put(t); }
                    }
                }
                return arr.toString();
            } catch (Throwable t) {
                Log.w("HFUTone", "decodeQrFrame failed", t);
                return "[]";
            }
        }

        @JavascriptInterface
        public String getPermissionState() {
            JSONObject o = new JSONObject();
            MainActivity act = actRef.get();
            if (act == null) { return o.toString(); }
            try {
                boolean notifyOn = true;
                boolean postOk = true;
                boolean evHigh = true;
                boolean stVis = true;
                NotificationManager nm = (NotificationManager) act.getSystemService(NOTIFICATION_SERVICE);
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N && nm != null) {
                    notifyOn = nm.areNotificationsEnabled();
                }
                if (Build.VERSION.SDK_INT >= 33) {
                    postOk = act.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                            == PackageManager.PERMISSION_GRANTED;
                }
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && nm != null) {
                    NotificationChannel ev = nm.getNotificationChannel("hfutone_event_v2");
                    if (ev != null) {
                        evHigh = ev.getImportance() >= NotificationManager.IMPORTANCE_HIGH;
                    }
                    NotificationChannel st = nm.getNotificationChannel("hfutone_status_v2");
                    if (st != null) {
                        stVis = st.getImportance() >= NotificationManager.IMPORTANCE_LOW;
                    }
                }
                boolean overlayOk = OverlayAlert.canShow(act);
                boolean batteryOk = true;
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                    PowerManager pm = (PowerManager) act.getSystemService(POWER_SERVICE);
                    batteryOk = pm != null && pm.isIgnoringBatteryOptimizations(act.getPackageName());
                }
                o.put("notificationsEnabled", notifyOn);
                o.put("postNotificationsGranted", postOk);
                o.put("overlayGranted", overlayOk);
                o.put("batteryIgnored", batteryOk);
                o.put("eventChannelHigh", evHigh);
                o.put("statusChannelVisible", stVis);
            } catch (Throwable ignored) {
                // 不因权限检测抛给 WebView
            }
            return o.toString();
        }

        @JavascriptInterface
        public void pollNow() {
            KeepAliveService.pollNow();
        }

        @JavascriptInterface
        public void maybePromptBatteryWhitelist() {
            MainActivity act = actRef.get();
            if (act == null || act.isFinishing()) { return; }
            act.runOnUiThread(act::ensureBatteryWhitelist);
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        KeepAliveService.postLifecycle(Boolean.FALSE, null);
    }

    private boolean canGoBackToLocalPage(WebView view) {
        if (view == null || !view.canGoBack()) { return false; }
        WebBackForwardList list = view.copyBackForwardList();
        if (list == null) { return false; }
        int prevIdx = list.getCurrentIndex() - 1;
        if (prevIdx < 0) { return false; }
        WebHistoryItem prev = list.getItemAtIndex(prevIdx);
        return prev != null && isLocalAppUrl(prev.getUrl());
    }

    @Override
    public void onBackPressed() {
        if (web == null || !pageLoaded
                || (splashView != null && splashView.getVisibility() == View.VISIBLE)) {
            moveTaskToBack(true);
            return;
        }
        web.evaluateJavascript(
                "(function(){try{return window.HFUTBack?!!window.HFUTBack():false;}catch(e){return false;}})()",
                new ValueCallback<String>() {
                    @Override
                    public void onReceiveValue(String value) {
                        if ("true".equals(value)) {
                            return;
                        }
                        if (canGoBackToLocalPage(web)) {
                            web.goBack();
                            return;
                        }
                        // 已在主界面：退到后台保活，不直接销毁页面
                        moveTaskToBack(true);
                    }
                });
    }

    @Override
    protected void onDestroy() {
        if (pendingWebPermission != null) {
            try { pendingWebPermission.deny(); } catch (Throwable ignored) {}
            pendingWebPermission = null;
        }
        // 刻意不 shutdown Python：Activity 退出只是界面没了，签到守护还要继续跑
        // （KeepAliveService 常驻前台，HTTP 服务与两条监控线程都在这个进程里）。
        // 真要停，只能由用户划掉最近任务或系统回收进程。
        super.onDestroy();
    }
}
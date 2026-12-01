package com.hfutone.app;

import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.Settings;
import android.util.Log;
import android.view.Gravity;
import android.view.LayoutInflater;
import android.view.View;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.TextView;

/**
 * 签到事件的「灵动岛」顶部悬浮横幅。
 *
 * 亮屏时从状态栏下方滑入，点它直接回到 App；同时由 KeepAliveService 保留
 * 通知栏记录与震动提醒，息屏或没看屏幕也不会漏签。
 */
public class OverlayAlert {
    private static final String TAG = "HFUTone";
    private static final long SHOW_MS_NORMAL = 4500;
    private static final long SHOW_MS_URGENT = 8000;

    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final Runnable AUTO_HIDE = new Runnable() {
        @Override
        public void run() {
            hide();
        }
    };

    private static WindowManager wm;
    private static View view;

    /** 有没有悬浮窗权限。API 23 之前默认有。 */
    public static boolean canShow(Context ctx) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.M) { return true; }
        return Settings.canDrawOverlays(ctx);
    }

    /** 跳到「显示在其他应用上层」的授权页。 */
    public static void requestPermission(Context ctx) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.M) { return; }
        try {
            Intent i = new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION);
            i.setData(android.net.Uri.parse("package:" + ctx.getPackageName()));
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            ctx.startActivity(i);
        } catch (Throwable t) {
            Log.w(TAG, "悬浮窗授权页打不开：" + t);
        }
    }

    /** 弹一条悬浮横幅。息屏或无权限时返回 false（仍由通知栏兜底提醒）。 */
    public static boolean show(Context ctx, String titleText, String detailText,
                               String timeText, boolean urgent) {
        if (!canShow(ctx)) { return false; }
        Context app = ctx.getApplicationContext();
        // 息屏时不白弹 4 秒悬浮窗（亮屏早就消失了），直接交由通知栏留痕
        try {
            PowerManager pm = (PowerManager) app.getSystemService(Context.POWER_SERVICE);
            if (pm != null && !pm.isInteractive()) {
                return false;
            }
        } catch (Throwable ignored) {
            // 读取屏幕状态失败不阻断弹出
        }

        try {
            if (wm == null) {
                wm = (WindowManager) app.getSystemService(Context.WINDOW_SERVICE);
            }
            if (wm == null) { return false; }
            hide();

            // 用外层 FrameLayout 给左右 12dp 边距，避免 lp.x + MATCH_PARENT 把右侧挤出屏幕
            FrameLayout wrap = new FrameLayout(app);
            int padH = dp(app, 12);
            wrap.setPadding(padH, 0, padH, 0);

            LayoutInflater inf = LayoutInflater.from(app);
            View card = inf.inflate(R.layout.notify_alert, wrap, false);
            TextView title = card.findViewById(R.id.alert_title);
            TextView name = card.findViewById(R.id.alert_name);
            TextView time = card.findViewById(R.id.alert_time);
            if (title != null) {
                title.setText(titleText != null ? titleText : "签到提醒");
                title.setTextColor(Color.parseColor(urgent ? "#E89275" : "#FCFBF8"));
            }
            if (name != null) { name.setText(detailText != null ? detailText : ""); }
            if (time != null) { time.setText(timeText != null ? timeText : ""); }
            wrap.addView(card);

            int type = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                    ? WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
                    : WindowManager.LayoutParams.TYPE_PHONE;
            // 不加 FLAG_LAYOUT_IN_SCREEN：自动落在状态栏/挖孔下方，不再与顶部图标重叠
            WindowManager.LayoutParams lp = new WindowManager.LayoutParams(
                    WindowManager.LayoutParams.MATCH_PARENT,
                    WindowManager.LayoutParams.WRAP_CONTENT,
                    type,
                    WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                            | WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
                    PixelFormat.TRANSLUCENT);
            lp.gravity = Gravity.TOP;
            lp.y = dp(app, 10);

            card.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View x) {
                    hide();
                    openApp(app);
                }
            });

            // 轻微滑入动效
            card.setAlpha(0f);
            card.setTranslationY(-dp(app, 16));
            wm.addView(wrap, lp);
            view = wrap;
            card.animate().alpha(1f).translationY(0f).setDuration(220).start();

            MAIN.removeCallbacks(AUTO_HIDE);
            MAIN.postDelayed(AUTO_HIDE, urgent ? SHOW_MS_URGENT : SHOW_MS_NORMAL);
            return true;
        } catch (Throwable t) {
            Log.w(TAG, "悬浮横幅失败：" + t);
            hide();
            return false;
        }
    }

    private static void openApp(Context app) {
        Intent open = new Intent(app, MainActivity.class);
        open.setFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP
                | Intent.FLAG_ACTIVITY_SINGLE_TOP
                | Intent.FLAG_ACTIVITY_NEW_TASK);
        try {
            int piFlag = Build.VERSION.SDK_INT >= Build.VERSION_CODES.M
                    ? PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
                    : PendingIntent.FLAG_UPDATE_CURRENT;
            PendingIntent.getActivity(app, 2, open, piFlag).send();
        } catch (Throwable t) {
            try {
                app.startActivity(open);
            } catch (Throwable t2) {
                Log.w(TAG, "从横幅打开 App 失败：" + t2);
            }
        }
    }

    /** 收掉当前这条并取消残留定时器，防止旧定时器误杀新横幅。 */
    public static void hide() {
        MAIN.removeCallbacks(AUTO_HIDE);
        View v = view;
        view = null;
        if (v == null || wm == null) { return; }
        try {
            wm.removeView(v);
        } catch (Throwable ignored) {
            // 已经被系统收掉了
        }
    }

    private static int dp(Context ctx, int v) {
        float d = ctx.getResources().getDisplayMetrics().density;
        return Math.round(v * d);
    }
}
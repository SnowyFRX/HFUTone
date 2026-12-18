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
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.os.VibratorManager;
import android.provider.Settings;
import android.util.Log;
import android.view.Gravity;
import android.view.LayoutInflater;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.TextView;

import java.util.ArrayDeque;

/**
 * 签到与提醒事件的「灵动岛」顶部悬浮横幅。
 *
 * 亮屏时从状态栏下方滑入，支持点按直达 App、上滑立即关闭，支持多事件排队顺序展示
 * （不会在连签或课表+签到同时到达时互相顶掉）；同时 KeepAliveService 保留通知栏记录，
 * 息屏或无悬浮权限时自动退回高优先级系统横幅，绝不漏提醒。
 */
public class OverlayAlert {
    private static final String TAG = "HFUTone";

    public static final int LEVEL_OK = 0;
    public static final int LEVEL_NOTICE = 1;
    public static final int LEVEL_URGENT = 2;

    private static final long SHOW_MS_NORMAL = 4500;
    private static final long SHOW_MS_NOTICE = 6000;
    private static final long SHOW_MS_URGENT = 8500;
    private static final int MAX_QUEUE = 6;

    private static final class AlertItem {
        final Context app;
        final String title;
        final String detail;
        final String time;
        final int level;
        final boolean vibrate;
        final String targetPlatform;

        AlertItem(Context app, String title, String detail, String time, int level,
                  boolean vibrate, String targetPlatform) {
            this.app = app;
            this.title = title;
            this.detail = detail;
            this.time = time;
            this.level = level;
            this.vibrate = vibrate;
            this.targetPlatform = targetPlatform != null ? targetPlatform : "";
        }
    }

    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final ArrayDeque<AlertItem> QUEUE = new ArrayDeque<>();
    private static final Runnable AUTO_HIDE = new Runnable() {
        @Override
        public void run() {
            dismissCurrent(true);
        }
    };

    private static WindowManager wm;
    private static View view;
    private static int currentGeneration = 0;

    /** 有没有悬浮窗权限。API 23 之前默认有。 */
    public static boolean canShow(Context ctx) {
        if (ctx == null) { return false; }
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.M) { return true; }
        return Settings.canDrawOverlays(ctx);
    }

    /** 跳到「显示在其他应用上层」的授权页。 */
    public static void requestPermission(Context ctx) {
        if (ctx == null || Build.VERSION.SDK_INT < Build.VERSION_CODES.M) { return; }
        try {
            Intent i = new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION);
            i.setData(android.net.Uri.parse("package:" + ctx.getPackageName()));
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            ctx.startActivity(i);
        } catch (Throwable t) {
            Log.w(TAG, "悬浮窗授权页打不开：" + t);
        }
    }

    /** 兼容旧签名的五参入口。 */
    public static boolean show(Context ctx, String titleText, String detailText,
                               String timeText, boolean urgent) {
        return show(ctx, titleText, detailText, timeText,
                urgent ? LEVEL_URGENT : LEVEL_OK, urgent);
    }

    /**
     * 弹一条顶部悬浮横幅（支持排队与震动）。
     * 息屏或无权限时返回 false（由调用方转为系统高优横幅提醒）。
     */
    public static boolean show(Context ctx, String titleText, String detailText,
                               String timeText, int level, boolean vibrate) {
        return show(ctx, titleText, detailText, timeText, level, vibrate, "");
    }

    /**
     * 弹一条顶部悬浮横幅（支持排队、震动与点击直达指定平台子标签）。
     * targetPlatform 传 "cx" / "ykt" 时点击横幅直接切到课堂页对应子标签。
     */
    public static boolean show(Context ctx, String titleText, String detailText,
                               String timeText, int level, boolean vibrate,
                               String targetPlatform) {
        if (ctx == null || !canShow(ctx)) { return false; }
        final Context app = ctx.getApplicationContext();
        // 息屏时不白弹几秒悬浮窗（亮屏早就消失了），直接交由系统横幅与通知栏留痕
        try {
            PowerManager pm = (PowerManager) app.getSystemService(Context.POWER_SERVICE);
            if (pm != null && !pm.isInteractive()) {
                return false;
            }
        } catch (Throwable ignored) {
            // 读取屏幕状态失败不阻断弹出
        }

        final AlertItem item = new AlertItem(
                app, titleText, detailText, timeText, level, vibrate, targetPlatform);
        if (Looper.myLooper() == Looper.getMainLooper()) {
            return enqueueOrDisplay(item);
        }
        MAIN.post(new Runnable() {
            @Override
            public void run() {
                enqueueOrDisplay(item);
            }
        });
        return true;
    }

    private static boolean enqueueOrDisplay(AlertItem item) {
        if (view != null) {
            if (QUEUE.size() >= MAX_QUEUE) {
                QUEUE.pollFirst();
            }
            QUEUE.addLast(item);
            return true;
        }
        return displayNow(item);
    }

    private static boolean displayNow(final AlertItem item) {
        final Context app = item.app;
        try {
            if (wm == null) {
                wm = (WindowManager) app.getSystemService(Context.WINDOW_SERVICE);
            }
            if (wm == null) { return false; }

            // 用外层 FrameLayout 给左右 12dp 边距，避免 lp.x + MATCH_PARENT 把右侧挤出屏幕
            FrameLayout wrap = new FrameLayout(app);
            int padH = dp(app, 12);
            wrap.setPadding(padH, 0, padH, 0);

            LayoutInflater inf = LayoutInflater.from(app);
            final View card = inf.inflate(R.layout.notify_alert, wrap, false);
            ImageView bar = card.findViewById(R.id.alert_bar);
            TextView title = card.findViewById(R.id.alert_title);
            TextView name = card.findViewById(R.id.alert_name);
            TextView time = card.findViewById(R.id.alert_time);

            int barRes = R.drawable.alert_bar;
            int titleColorRes = R.color.alert_ok;
            if (item.level == LEVEL_URGENT) {
                barRes = R.drawable.alert_bar_urgent;
                titleColorRes = R.color.alert_urgent;
            } else if (item.level == LEVEL_NOTICE) {
                barRes = R.drawable.alert_bar_notice;
                titleColorRes = R.color.alert_notice;
            }
            int titleColor = Build.VERSION.SDK_INT >= Build.VERSION_CODES.M
                    ? app.getColor(titleColorRes)
                    : app.getResources().getColor(titleColorRes);
            if (bar != null) {
                bar.setImageResource(barRes);
            }
            String titleStr = item.title != null ? item.title : "签到提醒";
            String detailStr = item.detail != null ? item.detail : "";
            if (title != null) {
                title.setText(titleStr);
                title.setTextColor(titleColor);
            }
            if (name != null) {
                name.setText(detailStr);
            }
            if (time != null) {
                time.setText(item.time != null ? item.time : "");
            }
            card.setContentDescription(titleStr + (detailStr.isEmpty() ? "" : ("：" + detailStr)) + "，轻点打开应用");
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

            final int gen = ++currentGeneration;
            final long durationMs = durationForLevel(item.level);
            final float dismissThreshold = dp(app, 24);
            final float tapSlop = dp(app, 16);
            final float fadeRange = dp(app, 72);

            card.setOnTouchListener(new View.OnTouchListener() {
                private float downRawX;
                private float downRawY;

                @Override
                public boolean onTouch(View v, MotionEvent ev) {
                    int act = ev.getActionMasked();
                    if (act == MotionEvent.ACTION_DOWN) {
                        downRawX = ev.getRawX();
                        downRawY = ev.getRawY();
                        MAIN.removeCallbacks(AUTO_HIDE);
                        return true;
                    }
                    if (act == MotionEvent.ACTION_MOVE) {
                        float dy = ev.getRawY() - downRawY;
                        if (dy < 0f) {
                            card.setTranslationY(dy);
                            card.setAlpha(Math.max(0.25f, 1f + dy / fadeRange));
                        } else {
                            card.setTranslationY(0f);
                            card.setAlpha(1f);
                        }
                        return true;
                    }
                    if (act == MotionEvent.ACTION_UP) {
                        float dx = ev.getRawX() - downRawX;
                        float dy = ev.getRawY() - downRawY;
                        if (dy < -dismissThreshold) {
                            card.animate().alpha(0f).translationY(-dp(app, 48)).setDuration(150)
                                    .withEndAction(new Runnable() {
                                        @Override
                                        public void run() {
                                            if (gen == currentGeneration) {
                                                dismissCurrent(true);
                                            }
                                        }
                                    }).start();
                            return true;
                        }
                        if (Math.abs(dx) < tapSlop && Math.abs(dy) < tapSlop) {
                            java.util.Iterator<AlertItem> it = QUEUE.iterator();
                            while (it.hasNext()) {
                                if (it.next().level != LEVEL_URGENT) {
                                    it.remove();
                                }
                            }
                            dismissCurrent(!QUEUE.isEmpty());
                            openApp(app, item.targetPlatform);
                            return true;
                        }
                        card.animate().alpha(1f).translationY(0f).setDuration(160).start();
                        MAIN.removeCallbacks(AUTO_HIDE);
                        MAIN.postDelayed(AUTO_HIDE, durationMs);
                        return true;
                    }
                    if (act == MotionEvent.ACTION_CANCEL) {
                        card.animate().alpha(1f).translationY(0f).setDuration(140).start();
                        MAIN.removeCallbacks(AUTO_HIDE);
                        MAIN.postDelayed(AUTO_HIDE, durationMs);
                        return true;
                    }
                    return false;
                }
            });

            // 轻微滑入动效
            card.setAlpha(0f);
            card.setTranslationY(-dp(app, 18));
            wm.addView(wrap, lp);
            view = wrap;
            card.animate().alpha(1f).translationY(0f).setDuration(220).start();

            if (item.vibrate) {
                triggerVibrate(app, item.level);
            }

            MAIN.removeCallbacks(AUTO_HIDE);
            MAIN.postDelayed(AUTO_HIDE, durationMs);
            return true;
        } catch (Throwable t) {
            Log.w(TAG, "悬浮横幅失败：" + t);
            dismissCurrent(false);
            return false;
        }
    }

    private static long durationForLevel(int level) {
        if (level == LEVEL_URGENT) { return SHOW_MS_URGENT; }
        if (level == LEVEL_NOTICE) { return SHOW_MS_NOTICE; }
        return SHOW_MS_NORMAL;
    }

    @SuppressWarnings("deprecation")
    private static void triggerVibrate(Context app, int level) {
        try {
            Vibrator vib = null;
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                VibratorManager vm = (VibratorManager) app.getSystemService(Context.VIBRATOR_MANAGER_SERVICE);
                if (vm != null) { vib = vm.getDefaultVibrator(); }
            } else {
                vib = (Vibrator) app.getSystemService(Context.VIBRATOR_SERVICE);
            }
            if (vib == null || !vib.hasVibrator()) { return; }

            long[] pattern = level == LEVEL_URGENT
                    ? new long[]{0, 110, 80, 140}
                    : new long[]{0, 90};
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                vib.vibrate(VibrationEffect.createWaveform(pattern, -1));
            } else {
                vib.vibrate(pattern, -1);
            }
        } catch (Throwable ignored) {
            // 震动权限/硬件受限不影响悬浮窗显示
        }
    }

    private static void openApp(Context app, String targetPlatform) {
        Intent open = new Intent(app, MainActivity.class);
        open.setFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP
                | Intent.FLAG_ACTIVITY_SINGLE_TOP
                | Intent.FLAG_ACTIVITY_NEW_TASK);
        if (targetPlatform != null && !targetPlatform.isEmpty()) {
            MainActivity.attachJumpExtras(app, open, "classroom", targetPlatform);
        }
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

    private static void dismissCurrent(boolean playNext) {
        MAIN.removeCallbacks(AUTO_HIDE);
        View v = view;
        view = null;
        if (v != null && wm != null) {
            try {
                wm.removeViewImmediate(v);
            } catch (Throwable t) {
                try {
                    wm.removeView(v);
                } catch (Throwable ignored) {
                    // 已经被系统收掉了
                }
            }
        }
        if (playNext && !QUEUE.isEmpty()) {
            AlertItem next = QUEUE.pollFirst();
            if (next != null) {
                displayNow(next);
            }
        }
    }

    /** 收掉当前横幅与排队任务，并取消定时器。 */
    public static void hide() {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            QUEUE.clear();
            dismissCurrent(false);
        } else {
            MAIN.post(new Runnable() {
                @Override
                public void run() {
                    QUEUE.clear();
                    dismissCurrent(false);
                }
            });
        }
    }

    private static int dp(Context ctx, int v) {
        float d = ctx.getResources().getDisplayMetrics().density;
        return Math.round(v * d);
    }
}

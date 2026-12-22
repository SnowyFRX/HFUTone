package com.hfutone.app;

import android.app.AlarmManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ServiceInfo;
import android.graphics.Color;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.util.Log;
import android.widget.RemoteViews;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Calendar;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.atomic.AtomicLong;

/**
 * 前台保活服务。
 *
 * 为什么必须有：签到的时间窗只有开课那几分钟，用户此时基本不会盯着这个 App
 * （在微信里等验证码、或者在别的页面）。没有前台服务时，App 退到后台就可能被
 * 系统回收，Python 里的 HTTP 服务、12 秒一轮的自动推流、签到状态全部停摆。
 *
 * 前台服务类型用 specialUse 而不是 dataSync：Android 14 起 dataSync 类型的
 * 前台服务在 24 小时内累计只能跑 6 小时，超时系统直接 onTimeout 停服务——
 * 这正好卡在"上半天的课"。specialUse 没有这个时长限制，声明用途即可。
 *
 * 服务还要负责"自愈"：进程被系统回收后 START_STICKY 会把服务重新拉起来，
 * 这时候没有 Activity，界面不会出现，但签到守护必须活着，所以这里重新
 * 走一遍 {@link Boot#ensure} 把 Python 的 HTTP 服务重新起起来。
 *
 * 通知栏做成一条「胶囊」（RemoteViews），后台时一眼看到守护状态：
 * 圆点是 IM 在线与否，主行是守护开关，副行是兜底间隔，右侧是已签/待办数。
 * 数据从本地 HTTP 服务读，20 秒一轮，失败了也不出声。
 */
public class KeepAliveService extends Service {
    private static final String TAG = "HFUTone";
    /**
     * 通道 id 带 v2 后缀是有原因的：通知通道的「重要性」一旦创建就不能改，
     * 旧版用 IMPORTANCE_LOW 建过一次，那条通道会被系统塞进「更多通知」折叠区，
     * 悬浮通知也默认关掉。只能换个 id 重建，让设置回到默认。
     */
    private static final String CHANNEL = "hfutone_status_v2";
    private static final String EVENT_CHANNEL = "hfutone_event_v2";
    /** 亮屏已弹悬浮窗时的静默留痕通道：只在通知栏保留记录，不再重复弹系统横幅 */
    private static final String EVENT_SILENT_CHANNEL = "hfutone_event_silent_v1";
    private static final int NOTIFY_ID = 1;
    /** 事件横幅用独立的 id 段，绝不能和常驻那条撞 */
    private static final int EVENT_ID_BASE = 100;
    /**
     * 三档自适应本地轮询间隔（只走 127.0.0.1，不碰蜂窝射频）：
     *   - 亮屏 + 守护运行中：5 秒（保证界面与胶囊同步）
     *   - 息屏 + 守护运行中：45 秒（后端有新签到/盯流事件会直接事件驱动调 pollNow() 秒级推送，平时大幅压低息屏 CPU 唤醒）
     *   - 夜间休眠 / 守护未开启：60 秒（几乎零唤醒）
     */
    private static final long TICK_ACTIVE_MS = 5000;
    private static final long TICK_SCREEN_OFF_MS = 45000;
    private static final long TICK_IDLE_MS = 60000;
    private static final long MAX_BURST_LOCK_MS = 360000;
    private static final long MAX_CONNECT_LOCK_MS = 30000;
    /** 上课窗口单次申请 25 分钟保活锁，由 45s 本地 tick + 10 分钟闹钟双重续约（即使遭遇 15 分钟 Doze 限流仍早于锁到期） */
    private static final long CLASS_GUARD_LOCK_MS = 1500000;
    private static final String ACTION_ALARM_WAKE = "com.hfutone.app.ACTION_ALARM_WAKE";
    private static final int ALARM_REQ_CODE = 2001;

    private static volatile KeepAliveService instance;
    private static volatile boolean appForeground = false;
    private static volatile boolean netOnline = true;
    /** 单线程串行上报前后台/网络状态，确保 onLost 与 onAvailable 严格按序送达后端不乱序覆盖 */
    private static final ExecutorService LIFECYCLE_EXEC = Executors.newSingleThreadExecutor(new ThreadFactory() {
        @Override
        public Thread newThread(Runnable r) {
            Thread t = new Thread(r, "hfutone-lifecycle");
            t.setDaemon(true);
            return t;
        }
    });
    private static final Object BURST_LOCK = new Object();
    private static final Object CONNECT_LOCK = new Object();
    private static final Object CLASS_LOCK = new Object();
    private final AtomicLong fetchSeq = new AtomicLong(0L);
    private volatile long lastAppliedSeq = 0L;
    private volatile int fetchFailCount = 0;
    private volatile long fetchFailFirstAt = 0L;
    private final java.util.concurrent.atomic.AtomicBoolean rebootingPython =
            new java.util.concurrent.atomic.AtomicBoolean(false);
    private volatile long lastRebootAt = 0L;
    private PowerManager.WakeLock burstWakeLock;
    private WifiManager.WifiLock burstWifiLock;
    private Runnable burstReleaseRunnable;
    private PowerManager.WakeLock connectWakeLock;
    private WifiManager.WifiLock connectWifiLock;
    private Runnable connectReleaseRunnable;
    private PowerManager.WakeLock classGuardWakeLock;
    private WifiManager.WifiLock classGuardWifiLock;
    private Runnable classGuardReleaseRunnable;
    private Handler handler;
    private NotificationManager nm;
    private volatile boolean screenOn = true;
    private volatile boolean guardActive = false;
    private volatile boolean sleeping = false;
    private volatile boolean inClassWindow = false;
    private volatile boolean hasSchedule = false;
    private volatile boolean autoQuizPending = false;
    private volatile boolean cxAutoOn = false;
    private volatile boolean imOnline = false;
    private volatile int nextWindowSec = 0;
    private volatile long activeNetId = 0L;
    private BroadcastReceiver screenReceiver;
    private ConnectivityManager.NetworkCallback netCallback;
    /** 上次看到的事件 id；-1 表示还没初始化（第一次只记起点，不补弹历史） */
    private long lastEventId = -1;

    // 胶囊上显示的四个字段，由 fetchState() 刷新
    private String title = "签到守护";
    private String detail = "正在连接…";
    private String tail = "";
    private int dot = R.drawable.island_dot_idle;

    @Override
    public void onCreate() {
        super.onCreate();
        instance = this;
        handler = new Handler(Looper.getMainLooper());
        nm = getSystemService(NotificationManager.class);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationChannel ch = new NotificationChannel(
                    CHANNEL, "签到守护", NotificationManager.IMPORTANCE_DEFAULT);
            // DEFAULT 而不是 LOW：LOW 会被系统收进「更多通知」折叠区，看不见。
            // 声音和振动单独关掉，这样它在主区但不出声。
            ch.setSound(null, null);
            ch.enableVibration(false);
            ch.setShowBadge(false);
            NotificationManager m = getSystemService(NotificationManager.class);
            if (m != null) {
                try {
                    // 清掉旧 id 的通道，免得设置页里留两行
                    m.deleteNotificationChannel("hfutone_status");
                } catch (Throwable ignored) {
                    // 删不掉就算了
                }
                if (m.getNotificationChannel(CHANNEL) == null) {
                    m.createNotificationChannel(ch);
                }
            }

            // 签到成功要弹横幅（heads-up），必须单独一个 HIGH 通道：
            // IMPORTANCE 建完就不能改，所以不能和常驻那条共用。
            NotificationChannel ev = new NotificationChannel(
                    EVENT_CHANNEL, "签到提醒", NotificationManager.IMPORTANCE_HIGH);
            ev.setShowBadge(true);
            ev.enableVibration(true);
            ev.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
            if (m != null) {
                try {
                    m.deleteNotificationChannel("hfutone_event");
                } catch (Throwable ignored) {
                    // 删不掉就算了
                }
                if (m.getNotificationChannel(EVENT_CHANNEL) == null) {
                    m.createNotificationChannel(ev);
                }

                // 静默留痕通道：亮屏已弹自绘悬浮窗时，只往通知栏静默记一条，绝不再叠第二个系统横幅
                NotificationChannel evSilent = new NotificationChannel(
                        EVENT_SILENT_CHANNEL, "签到记录（静默）", NotificationManager.IMPORTANCE_LOW);
                evSilent.setSound(null, null);
                evSilent.enableVibration(false);
                evSilent.setShowBadge(false);
                if (m.getNotificationChannel(EVENT_SILENT_CHANNEL) == null) {
                    m.createNotificationChannel(evSilent);
                }
            }
        }
        initPowerObservers();
    }

    /** 监听亮屏/息屏与网络通断，事件驱动自适应省电，无轮询开销。 */
    private void initPowerObservers() {
        try {
            PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
            if (pm != null) {
                screenOn = pm.isInteractive();
            }
        } catch (Throwable ignored) {}

        screenReceiver = new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent intent) {
                if (intent == null) { return; }
                String act = intent.getAction();
                if (Intent.ACTION_SCREEN_ON.equals(act)) {
                    screenOn = true;
                    cancelWakeAlarm();
                    syncClassGuardLock();
                    fetchState();
                    scheduleTick();
                } else if (Intent.ACTION_SCREEN_OFF.equals(act)) {
                    screenOn = false;
                    syncClassGuardLock();
                    scheduleTick();
                    scheduleWakeAlarm();
                }
            }
        };
        try {
            IntentFilter f = new IntentFilter();
            f.addAction(Intent.ACTION_SCREEN_ON);
            f.addAction(Intent.ACTION_SCREEN_OFF);
            registerReceiver(screenReceiver, f);
        } catch (Throwable t) {
            Log.w(TAG, "注册亮息屏监听失败：" + t);
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
            try {
                final ConnectivityManager cm = (ConnectivityManager) getSystemService(CONNECTIVITY_SERVICE);
                if (cm != null) {
                    netCallback = new ConnectivityManager.NetworkCallback() {
                        @Override
                        public void onAvailable(Network network) {
                            long nid = 0L;
                            if (network != null) {
                                nid = Build.VERSION.SDK_INT >= Build.VERSION_CODES.M
                                        ? network.getNetworkHandle()
                                        : network.hashCode();
                            }
                            boolean switched = (activeNetId != 0L && nid != 0L && activeNetId != nid) || !netOnline;
                            if (nid != 0L) { activeNetId = nid; }
                            netOnline = true;
                            if (switched) {
                                acquireConnectLocksInternal(20000L);
                            }
                            postLifecycle(null, Boolean.TRUE, switched, switched);
                        }
                        @Override
                        public void onLost(Network network) {
                            boolean stillOnline = false;
                            try {
                                Network active = cm.getActiveNetwork();
                                NetworkCapabilities caps = active == null ? null : cm.getNetworkCapabilities(active);
                                stillOnline = caps != null && caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET);
                            } catch (Throwable ignored) {}
                            if (!stillOnline) {
                                netOnline = false;
                                postLifecycle(null, Boolean.FALSE, false, false);
                            }
                        }
                    };
                    cm.registerDefaultNetworkCallback(netCallback);
                }
            } catch (Throwable t) {
                Log.w(TAG, "注册网络监听失败：" + t);
            }
        }
    }

    /**
     * 按需作用域突发保活锁（供 Python LiveQrWatcher 通过 Chaquopy 直接调用）：
     *   - active=true：仅在后台实时盯 PPT 直播流截码期间短暂持有 PARTIAL_WAKE_LOCK + 低延迟 WifiLock，
     *     强制带硬超时上限（<= 360s），即使异常也不会永久锁电；
     *   - active=false：签上或停止瞬间立即 0ms 释放，平时待机 100% 零锁持有。
     */
    public static void setBurstWork(final boolean active, final long maxDurationMs) {
        final KeepAliveService svc = instance;
        if (svc == null) { return; }
        if (active) {
            long safeMs = Math.max(10000L, Math.min(maxDurationMs > 0 ? maxDurationMs : 180000L, MAX_BURST_LOCK_MS));
            svc.acquireBurstLocksInternal(safeMs);
        } else {
            svc.releaseBurstLocksInternal();
        }
        pollNow();
    }

    private void acquireBurstLocksInternal(final long timeoutMs) {
        synchronized (BURST_LOCK) {
            try {
                if (burstWakeLock == null) {
                    PowerManager pm = (PowerManager) getApplicationContext().getSystemService(POWER_SERVICE);
                    if (pm != null) {
                        burstWakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "HFUTone:LiveQrBurst");
                        burstWakeLock.setReferenceCounted(false);
                    }
                }
                if (burstWakeLock != null) {
                    burstWakeLock.acquire(timeoutMs);
                }
            } catch (Throwable t) {
                Log.w(TAG, "申请突发 WakeLock 失败：" + t);
            }

            try {
                if (burstWifiLock == null) {
                    WifiManager wm = (WifiManager) getApplicationContext().getSystemService(WIFI_SERVICE);
                    if (wm != null) {
                        int mode = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q
                                ? WifiManager.WIFI_MODE_FULL_LOW_LATENCY
                                : WifiManager.WIFI_MODE_FULL_HIGH_PERF;
                        burstWifiLock = wm.createWifiLock(mode, "HFUTone:LiveQrWifi");
                        burstWifiLock.setReferenceCounted(false);
                    }
                }
                if (burstWifiLock != null && !burstWifiLock.isHeld()) {
                    burstWifiLock.acquire();
                }
            } catch (Throwable t) {
                Log.w(TAG, "申请突发 WifiLock 失败：" + t);
            }

            if (handler != null) {
                if (burstReleaseRunnable != null) {
                    handler.removeCallbacks(burstReleaseRunnable);
                }
                burstReleaseRunnable = new Runnable() {
                    @Override
                    public void run() {
                        releaseBurstLocksInternal();
                    }
                };
                handler.postDelayed(burstReleaseRunnable, timeoutMs);
            }
        }
    }

    private void releaseBurstLocksInternal() {
        synchronized (BURST_LOCK) {
            if (handler != null && burstReleaseRunnable != null) {
                handler.removeCallbacks(burstReleaseRunnable);
                burstReleaseRunnable = null;
            }
            try {
                if (burstWakeLock != null && burstWakeLock.isHeld()) {
                    burstWakeLock.release();
                }
            } catch (Throwable ignored) {}
            try {
                if (burstWifiLock != null && burstWifiLock.isHeld()) {
                    burstWifiLock.release();
                }
            } catch (Throwable ignored) {}
        }
    }

    /** 立即触发一次本地状态拉取，保证测试通知、后台秒签或盯流状态切换后秒级生效。 */
    public static void pollNow() {
        final KeepAliveService svc = instance;
        if (svc == null || svc.handler == null) { return; }
        svc.handler.post(new Runnable() {
            @Override
            public void run() {
                svc.fetchState();
                svc.scheduleTick();
            }
        });
    }

    /** 权限刚获批时重发一次常驻胶囊（Android 13+ 授予 POST_NOTIFICATIONS 后立即显现）。 */
    public static void repostOngoing() {
        final KeepAliveService svc = instance;
        if (svc == null || svc.handler == null) { return; }
        svc.handler.post(new Runnable() {
            @Override
            public void run() {
                if (svc.nm != null) {
                    try {
                        svc.nm.notify(NOTIFY_ID, svc.buildNotification());
                    } catch (Throwable t) {
                        Log.w(TAG, "重发常驻通知失败：" + t);
                    }
                }
                svc.fetchState();
            }
        });
    }

    /**
     * IM 建连/重连短暂保活锁（供 Python BackendIMClient 与 Alarm/网络切换调用）：
     * 仅在登录/握手/Provision 几秒窗口内持锁（硬上限 30s），连上瞬间立即释放，
     * 防止用户点开 App 立刻息屏或早上 07:00 醒来建连时被 Android Doze 中途冻结。
     */
    public static void setConnectWakeLock(final boolean active, final long maxDurationMs) {
        final KeepAliveService svc = instance;
        if (svc == null) { return; }
        if (active) {
            long safeMs = Math.max(5000L, Math.min(maxDurationMs > 0 ? maxDurationMs : 25000L, MAX_CONNECT_LOCK_MS));
            svc.acquireConnectLocksInternal(safeMs);
        } else {
            svc.releaseConnectLocksInternal();
        }
    }

    private void acquireConnectLocksInternal(final long timeoutMs) {
        synchronized (CONNECT_LOCK) {
            try {
                if (connectWakeLock == null) {
                    PowerManager pm = (PowerManager) getApplicationContext().getSystemService(POWER_SERVICE);
                    if (pm != null) {
                        connectWakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "HFUTone:ImConnect");
                        connectWakeLock.setReferenceCounted(false);
                    }
                }
                if (connectWakeLock != null) {
                    connectWakeLock.acquire(timeoutMs);
                }
            } catch (Throwable t) {
                Log.w(TAG, "申请建连 WakeLock 失败：" + t);
            }
            try {
                if (connectWifiLock == null) {
                    WifiManager wm = (WifiManager) getApplicationContext().getSystemService(WIFI_SERVICE);
                    if (wm != null) {
                        int mode = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q
                                ? WifiManager.WIFI_MODE_FULL_LOW_LATENCY
                                : WifiManager.WIFI_MODE_FULL_HIGH_PERF;
                        connectWifiLock = wm.createWifiLock(mode, "HFUTone:ImConnectWifi");
                        connectWifiLock.setReferenceCounted(false);
                    }
                }
                if (connectWifiLock != null && !connectWifiLock.isHeld()) {
                    connectWifiLock.acquire();
                }
            } catch (Throwable t) {
                Log.w(TAG, "申请建连 WifiLock 失败：" + t);
            }
            if (handler != null) {
                if (connectReleaseRunnable != null) {
                    handler.removeCallbacks(connectReleaseRunnable);
                }
                connectReleaseRunnable = new Runnable() {
                    @Override
                    public void run() {
                        releaseConnectLocksInternal();
                    }
                };
                handler.postDelayed(connectReleaseRunnable, timeoutMs);
            }
        }
    }

    private void releaseConnectLocksInternal() {
        synchronized (CONNECT_LOCK) {
            if (handler != null && connectReleaseRunnable != null) {
                handler.removeCallbacks(connectReleaseRunnable);
                connectReleaseRunnable = null;
            }
            try {
                if (connectWakeLock != null && connectWakeLock.isHeld()) {
                    connectWakeLock.release();
                }
            } catch (Throwable ignored) {}
            try {
                if (connectWifiLock != null && connectWifiLock.isHeld()) {
                    connectWifiLock.release();
                }
            } catch (Throwable ignored) {}
        }
    }

    /**
     * 上课窗口 / 待提交随堂练习期间的限时息屏保活锁：
     * 仅在息屏 + 非夜间休眠 + (处于课表上课窗口 或 有待交随堂练习) 时按 25 分钟滑动持有，
     * 下课、亮屏或关守护瞬间立即释放；夜晚睡眠与课间空闲完全零锁持有。
     */
    private void syncClassGuardLock() {
        boolean need = !screenOn && guardActive && !sleeping && (inClassWindow || autoQuizPending);
        synchronized (CLASS_LOCK) {
            if (!need) {
                releaseClassGuardLocked();
                return;
            }
            try {
                if (classGuardWakeLock == null) {
                    PowerManager pm = (PowerManager) getApplicationContext().getSystemService(POWER_SERVICE);
                    if (pm != null) {
                        classGuardWakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "HFUTone:ClassGuard");
                        classGuardWakeLock.setReferenceCounted(false);
                    }
                }
                if (classGuardWakeLock != null) {
                    classGuardWakeLock.acquire(CLASS_GUARD_LOCK_MS);
                }
            } catch (Throwable t) {
                Log.w(TAG, "申请上课窗口 WakeLock 失败：" + t);
            }
            try {
                if (classGuardWifiLock == null) {
                    WifiManager wm = (WifiManager) getApplicationContext().getSystemService(WIFI_SERVICE);
                    if (wm != null) {
                        int mode = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q
                                ? WifiManager.WIFI_MODE_FULL_LOW_LATENCY
                                : WifiManager.WIFI_MODE_FULL_HIGH_PERF;
                        classGuardWifiLock = wm.createWifiLock(mode, "HFUTone:ClassGuardWifi");
                        classGuardWifiLock.setReferenceCounted(false);
                    }
                }
                if (classGuardWifiLock != null && !classGuardWifiLock.isHeld()) {
                    classGuardWifiLock.acquire();
                }
            } catch (Throwable t) {
                Log.w(TAG, "申请上课窗口 WifiLock 失败：" + t);
            }
            if (handler != null) {
                if (classGuardReleaseRunnable != null) {
                    handler.removeCallbacks(classGuardReleaseRunnable);
                }
                classGuardReleaseRunnable = new Runnable() {
                    @Override
                    public void run() {
                        synchronized (CLASS_LOCK) {
                            releaseClassGuardLocked();
                        }
                    }
                };
                handler.postDelayed(classGuardReleaseRunnable, CLASS_GUARD_LOCK_MS);
            }
        }
    }

    private void releaseClassGuardLocked() {
        if (handler != null && classGuardReleaseRunnable != null) {
            handler.removeCallbacks(classGuardReleaseRunnable);
            classGuardReleaseRunnable = null;
        }
        try {
            if (classGuardWakeLock != null && classGuardWakeLock.isHeld()) {
                classGuardWakeLock.release();
            }
        } catch (Throwable ignored) {}
        try {
            if (classGuardWifiLock != null && classGuardWifiLock.isHeld()) {
                classGuardWifiLock.release();
            }
        } catch (Throwable ignored) {}
    }

    private PendingIntent wakeAlarmPendingIntent() {
        Intent it = new Intent(this, KeepAliveService.class);
        it.setAction(ACTION_ALARM_WAKE);
        int flags = Build.VERSION.SDK_INT >= Build.VERSION_CODES.M
                ? PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
                : PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            return PendingIntent.getForegroundService(this, ALARM_REQ_CODE, it, flags);
        }
        return PendingIntent.getService(this, ALARM_REQ_CODE, it, flags);
    }

    private long millisUntilMorningWake() {
        Calendar now = Calendar.getInstance();
        Calendar wake = (Calendar) now.clone();
        wake.set(Calendar.HOUR_OF_DAY, 7);
        wake.set(Calendar.MINUTE, 0);
        wake.set(Calendar.SECOND, 5);
        wake.set(Calendar.MILLISECOND, 0);
        if (!wake.after(now)) {
            wake.add(Calendar.DAY_OF_YEAR, 1);
        }
        long diff = wake.getTimeInMillis() - now.getTimeInMillis();
        return Math.max(60_000L, diff);
    }

    /**
     * Doze 穿透唤醒闹钟（Handler.postDelayed 在深度休眠下会停摆，AlarmManager 是唯一可靠硬件唤醒源）：
     *   - 亮屏或未开守护：取消闹钟（0 开销）；
     *   - 夜间休眠（23:30–07:00）：全夜仅定 1 次 07:00:05 精准闹钟，整夜零唤醒省电、早七准时苏醒连 IM；
     *   - 上课窗口 / 待交随堂题：每 10 分钟兜底续约 25 分钟保活锁（期间 CPU 在线由 45s tick 持续续约）；
     *   - 白天 IM 未连上：90 秒拉起自愈重连；
     *   - 白天课间空闲：卡准下节课开课窗口（如 07:45）或每 5 分钟轻检一次。
     */
    private void scheduleWakeAlarm() {
        if (screenOn || !guardActive) {
            cancelWakeAlarm();
            return;
        }
        long delayMs;
        if (sleeping) {
            delayMs = millisUntilMorningWake();
        } else if (inClassWindow || autoQuizPending) {
            delayMs = 600_000L;
        } else if (cxAutoOn && !imOnline) {
            delayMs = 90_000L;
        } else if (hasSchedule && nextWindowSec > 0) {
            delayMs = Math.max(30_000L, Math.min(nextWindowSec * 1000L, 300_000L));
        } else {
            delayMs = 180_000L;
        }
        armAlarm(delayMs);
    }

    /** 以 elapsedRealtime 注册一次性唤醒闹钟（同一 PendingIntent 自动覆盖旧闹钟）。 */
    private void armAlarm(long delayMs) {
        try {
            AlarmManager am = (AlarmManager) getSystemService(ALARM_SERVICE);
            if (am == null) { return; }
            PendingIntent pi = wakeAlarmPendingIntent();
            long triggerAt = SystemClock.elapsedRealtime() + delayMs;
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                if (am.canScheduleExactAlarms()) {
                    am.setExactAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, triggerAt, pi);
                } else {
                    am.setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, triggerAt, pi);
                }
            } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                am.setExactAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, triggerAt, pi);
            } else {
                am.set(AlarmManager.ELAPSED_REALTIME_WAKEUP, triggerAt, pi);
            }
        } catch (Throwable t) {
            Log.w(TAG, "注册息屏唤醒闹钟失败（尝试降级为非精准闹钟）：" + t);
            // 精准闹钟权限被 ROM/用户撤销（SecurityException）时，降级用非精准闹钟，宁可晚几分钟也不能整条闹钟链消失
            try {
                AlarmManager am2 = (AlarmManager) getSystemService(ALARM_SERVICE);
                if (am2 != null) {
                    long triggerAt2 = SystemClock.elapsedRealtime() + delayMs;
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                        am2.setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, triggerAt2, wakeAlarmPendingIntent());
                    } else {
                        am2.set(AlarmManager.ELAPSED_REALTIME_WAKEUP, triggerAt2, wakeAlarmPendingIntent());
                    }
                }
            } catch (Throwable t2) {
                Log.w(TAG, "降级闹钟仍失败：" + t2);
            }
        }
    }

    private void cancelWakeAlarm() {
        try {
            AlarmManager am = (AlarmManager) getSystemService(ALARM_SERVICE);
            if (am != null) {
                am.cancel(wakeAlarmPendingIntent());
            }
        } catch (Throwable ignored) {}
    }

    /** Python 服务冷启动完成后由 MainActivity 与 ensurePython 调用：补发启动期间可能丢失的前后台与联网状态，并立即拉取胶囊状态。 */
    public static void onPythonReady() {
        postLifecycle(appForeground, netOnline, false, true);
        pollNow();
    }

    /** 串行异步向本地 Python 服务上报前后台与网络通断状态（单线程队列保序）。 */
    public static void postLifecycle(final Boolean foreground, final Boolean online) {
        postLifecycle(foreground, online, false, false);
    }

    public static void postLifecycle(final Boolean foreground, final Boolean online,
                                     final boolean networkChanged, final boolean wake) {
        if (foreground != null) { appForeground = foreground; }
        if (online != null) { netOnline = online; }
        final String base = Boot.url();
        if (base.isEmpty()) { return; }
        LIFECYCLE_EXEC.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    JSONObject body = new JSONObject();
                    if (foreground != null) { body.put("foreground", foreground); }
                    if (online != null) { body.put("online", online); }
                    if (networkChanged) { body.put("networkChanged", true); }
                    if (wake) { body.put("wake", true); }
                    HttpURLConnection c = (HttpURLConnection) new URL(base + "api/app/lifecycle").openConnection();
                    c.setConnectTimeout(2000);
                    c.setReadTimeout(3000);
                    c.setRequestMethod("POST");
                    c.setDoOutput(true);
                    c.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                    byte[] data = body.toString().getBytes(StandardCharsets.UTF_8);
                    try (OutputStream out = c.getOutputStream()) {
                        out.write(data);
                    }
                    c.getResponseCode();
                    c.disconnect();
                } catch (Throwable ignored) {
                    // 后端还没就绪或正在重启时忽略
                }
            }
        });
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        Notification fg = null;
        try {
            fg = buildNotification();
        } catch (Throwable t) {
            Log.w(TAG, "构建常驻通知失败，使用兜底通知：" + t);
            fg = buildMinimalNotification();
        }
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                // API 34 起三参版本要求类型与 manifest 里的 foregroundServiceType 一致
                startForeground(NOTIFY_ID, fg, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
            } else {
                startForeground(NOTIFY_ID, fg);
            }
        } catch (Throwable t) {
            Log.e(TAG, "startForeground 异常：" + t);
        }

        boolean isAlarmWake = intent != null && ACTION_ALARM_WAKE.equals(intent.getAction());
        if (isAlarmWake) {
            // Doze 闹钟唤醒：先给 20s 建连锁，确保 Python 苏醒后有足够 CPU+网络窗口拉起 IM / 交题
            acquireConnectLocksInternal(20000L);
            // 闹钟是一次性的：先无条件续一个 120s 兜底闹钟，防止本次状态读取失败（Python 未就绪/冷启动）导致闹钟链断裂；
            // 读取成功后 applyState 会按真实状态覆盖它。
            if (!screenOn) { armAlarm(120_000L); }
            if (Boot.url().isEmpty()) {
                ensurePython();
            } else {
                postLifecycle(null, null, false, true);
                fetchState();
            }
        } else {
            ensurePython();
        }
        scheduleTick();
        // 被系统杀掉后自动重建，保证上课期间不静默退出
        return START_STICKY;
    }

    private int resColor(int colorRes) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            return getColor(colorRes);
        }
        //noinspection deprecation
        return getResources().getColor(colorRes);
    }

    private Notification buildMinimalNotification() {
        Notification.Builder b = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                ? new Notification.Builder(this, CHANNEL)
                : new Notification.Builder(this);
        //noinspection deprecation
        return b.setSmallIcon(R.drawable.ic_stat_notify)
                .setContentTitle(title)
                .setContentText(detail)
                .setOngoing(true)
                .build();
    }

    /** 胶囊本体。折叠态高度固定，四个元素必须都在一行内。 */
    private Notification buildNotification() {
        Notification.Builder b;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            b = new Notification.Builder(this, CHANNEL);
        } else {
            //noinspection deprecation
            b = new Notification.Builder(this);
        }

        Intent open = new Intent(this, MainActivity.class);
        // singleTask 已在 manifest 声明，这里只要把它带到前台；用 NEW_TASK 另起
        // 任务在部分 ROM 上点通知会直接崩。
        open.setFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        int piFlag = Build.VERSION.SDK_INT >= Build.VERSION_CODES.M
                ? PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
                : PendingIntent.FLAG_UPDATE_CURRENT;
        PendingIntent pi = PendingIntent.getActivity(this, 0, open, piFlag);

        //noinspection deprecation
        b.setSmallIcon(R.drawable.ic_stat_notify)
                .setContentTitle(title)
                .setContentText(detail)
                .setContentIntent(pi)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setShowWhen(false)
                // 归类成「服务」类，别让系统把它塞进「其他通知」
                .setCategory(Notification.CATEGORY_SERVICE)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setPriority(Notification.PRIORITY_LOW);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            b.setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE);
        }

        try {
            RemoteViews v = new RemoteViews(getPackageName(), R.layout.notify_island);
            v.setTextViewText(R.id.island_title, title);
            v.setTextViewText(R.id.island_detail, detail);
            v.setTextViewText(R.id.island_tail, tail);
            v.setImageViewResource(R.id.island_dot, dot);
            // 不给子控件单独绑 PendingIntent：整条通知已经有 setContentIntent，
            // 子控件再绑一次在某些 ROM 上会在点击时崩。
            b.setCustomContentView(v);
            b.setCustomBigContentView(v);
        } catch (Throwable t) {
            // 个别 ROM 拦自定义布局，退回系统默认样式，别让服务起不来
            Log.w(TAG, "胶囊布局不可用，用默认通知：" + t);
            b.setStyle(new Notification.BigTextStyle().bigText(detail));
        }
        return b.build();
    }

    /**
     * 从本地 HTTP 服务读一次守护状态，刷新胶囊。
     *
     * 请求走 127.0.0.1，不经过网络；失败什么都不做——通知栏不该因为一次读失败
     * 就变成错误状态，用户会以为守护挂了。
     */
    private void fetchState() {
        final String base = Boot.url();
        if (base.isEmpty()) { return; }
        final long seq = fetchSeq.incrementAndGet();
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    String body = httpGet(base + "api/autosign/state");
                    JSONObject o = new JSONObject(body);
                    fetchFailCount = 0;
                    fetchFailFirstAt = 0L;
                    applyState(o, seq);
                } catch (Throwable t) {
                    int fails = ++fetchFailCount;
                    if (fetchFailFirstAt == 0L) { fetchFailFirstAt = SystemClock.elapsedRealtime(); }
                    Log.w(TAG, "读守护状态失败（第 " + fails + " 次）：" + t);
                    // 息屏下闹钟链不能因读取失败而中断
                    if (!screenOn) { armAlarm(120_000L); }
                    // 既要连续 3 次失败，又要持续 >= 60s 才判定假死：避免 Python 瞬时繁忙（直播解码/GIL 争用）被误杀重启
                    if (fails >= 3 && (SystemClock.elapsedRealtime() - fetchFailFirstAt) >= 60_000L) {
                        handleLocalServerUnresponsive();
                    }
                }
            }
        }, "hfutone-island").start();
    }

    /** 连续 3 次无法访问本地 Python 服务时：立即更新胶囊异常提示，并按 120s 冷却自愈重启 HTTP 服务。 */
    private void handleLocalServerUnresponsive() {
        if (handler != null && nm != null) {
            handler.post(new Runnable() {
                @Override
                public void run() {
                    title = "签到守护异常";
                    detail = "本地服务无响应，正在自动恢复…";
                    tail = "";
                    dot = R.drawable.island_dot_err;
                    try {
                        nm.notify(NOTIFY_ID, buildNotification());
                    } catch (Throwable ignored) {}
                }
            });
        }
        if (!rebootingPython.compareAndSet(false, true)) {
            return;
        }
        long now = SystemClock.elapsedRealtime();
        if (lastRebootAt > 0L && (now - lastRebootAt) < 120_000L) {
            rebootingPython.set(false);
            return;
        }
        lastRebootAt = now;
        acquireConnectLocksInternal(25000L);
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    Boot.reboot(getApplicationContext());
                    fetchFailCount = 0;
                    fetchFailFirstAt = 0L;
                    Log.i(TAG, "守护服务自愈重启成功 " + Boot.url());
                    onPythonReady();
                } catch (Throwable t) {
                    Log.e(TAG, "守护服务自愈重启失败", t);
                } finally {
                    rebootingPython.set(false);
                }
            }
        }, "hfutone-service-reboot").start();
    }

    /** 把状态拼成一行文案。字段见 src/autosign.py 的 status_payload()。 */
    private synchronized void applyState(JSONObject o, final long seq) {
        if (seq < lastAppliedSeq) { return; }
        lastAppliedSeq = seq;
        boolean running = o.optBoolean("running", false);
        boolean cx = o.optBoolean("cxAutoSign", false);
        boolean cxQuiz = o.optBoolean("cxAutoQuiz", false);
        boolean ykt = o.optBoolean("yktAutoSign", false);
        boolean im = o.optBoolean("imConnected", false);
        String imState = o.optString("imState", "").trim();
        String imDetail = o.optString("imDetail", "").trim();
        boolean isSleep = o.optBoolean("sleeping", false);
        boolean remindersActive = o.optBoolean("remindersActive", false);
        boolean inWin = o.optBoolean("inWindow", false);
        boolean hasSch = o.optBoolean("hasSchedule", false);
        boolean quizPend = o.optBoolean("autoQuizPending", false);
        int nextWin = o.optInt("nextWindowSec", 0);
        String schedLabel = o.optString("scheduleLabel", "").trim();
        JSONObject st = o.optJSONObject("stats");
        int signed = st == null ? 0 : st.optInt("signed", 0);
        int need = st == null ? 0 : st.optInt("needAction", 0);
        JSONObject lq = o.optJSONObject("liveQr");
        int lqActive = lq == null ? 0 : lq.optInt("activeCount", 0);
        JSONArray lqList = lq == null ? null : lq.optJSONArray("list");
        JSONObject lqFirst = (lqList != null && lqList.length() > 0) ? lqList.optJSONObject(0) : null;

        boolean cxGuard = cx || cxQuiz;
        guardActive = running && (cxGuard || ykt || remindersActive);
        sleeping = isSleep;
        inClassWindow = inWin;
        hasSchedule = hasSch;
        autoQuizPending = quizPend;
        cxAutoOn = cxGuard;
        imOnline = im;
        nextWindowSec = nextWin;
        syncClassGuardLock();
        scheduleWakeAlarm();

        final String imLabel;
        final int imDot;
        if (im) {
            imLabel = "IM 在线";
            imDot = R.drawable.island_dot_ok;
        } else if ("paused".equals(imState)) {
            imLabel = imDetail.isEmpty() ? "后台暂停" : imDetail;
            imDot = R.drawable.island_dot_idle;
        } else if ("idle".equals(imState)) {
            imLabel = imDetail.isEmpty() ? "学习通未登录" : imDetail;
            imDot = R.drawable.island_dot_idle;
        } else {
            imLabel = "IM 重连中";
            imDot = R.drawable.island_dot_err;
        }

        final String t;
        final String d;
        final String tl;
        final int dt;
        if (running && lqActive > 0) {
            String cName = lqFirst == null ? "" : lqFirst.optString("course", "").trim();
            String pLabel = lqFirst == null ? "课堂" : lqFirst.optString("label", "课堂").trim();
            int frames = lqFirst == null ? 0 : lqFirst.optInt("frames", 0);
            t = "签到守护 · 直播截码中";
            d = "正在盯" + (cName.isEmpty() ? pLabel : ("「" + cName + "」"))
                    + " PPT 画面" + (frames > 0 ? (" · 已扫 " + frames + " 帧") : "");
            tl = "自动识码";
            dt = R.drawable.island_dot_ok;
        } else if (running && isSleep && (cxGuard || ykt || remindersActive)) {
            t = "签到守护 · 夜间休眠";
            d = "23:30–07:00 暂停心跳省电 · 早上自动恢复";
            tl = signed > 0 ? ("已签 " + signed) : "";
            dt = R.drawable.island_dot_idle;
        } else if (running && (cxGuard || ykt)) {
            t = schedLabel.isEmpty() ? "签到守护中" : ("签到守护中 · " + schedLabel);
            if (cxGuard && ykt) {
                d = "学习通 + 雨课堂 · " + imLabel;
            } else if (cx) {
                d = "学习通守护 · " + imLabel;
            } else if (cxQuiz) {
                d = "随堂练习守护 · " + imLabel;
            } else {
                d = "雨课堂守护中" + (schedLabel.isEmpty() ? " · 自动监测课堂" : (" · " + schedLabel));
            }
            tl = need > 0 ? (need + " 待办") : (signed > 0 ? ("已签 " + signed) : "");
            // 仅开启雨课堂时不走学习通 IM，不应误亮红点；IM 正常暂停/未登录用中性灰点
            dt = cxGuard ? imDot : R.drawable.island_dot_ok;
        } else if (running && remindersActive) {
            t = "课表与考前提醒中";
            d = "本地离线守护 · 按教务课表准时提醒";
            tl = "";
            dt = R.drawable.island_dot_ok;
        } else {
            t = "签到守护待命";
            d = "前往「设置 → 签到」开启自动签到";
            tl = "";
            dt = R.drawable.island_dot_idle;
        }

        if (handler == null || nm == null) { return; }
        // 事件数组是倒序的（最新在前），在主线程里一起处理，省得两处抢
        final JSONArray evs = o.optJSONArray("events");
        // 字段在主线程写，后台线程只负责算——省得读到半更新的状态
        handler.post(new Runnable() {
            @Override
            public void run() {
                boolean changed = !t.equals(title) || !d.equals(detail)
                        || !tl.equals(tail) || dt != dot;
                if (changed) {
                    title = t;
                    detail = d;
                    tail = tl;
                    dot = dt;
                    try {
                        nm.notify(NOTIFY_ID, buildNotification());
                    } catch (Throwable ex) {
                        Log.w(TAG, "刷新通知失败：" + ex);
                    }
                }
                checkEvents(evs);
            }
        });
    }

    /**
     * 扫一遍事件，有新的"签到成功"就弹横幅。
     *
     * 第一次读到事件表时只记下最大的 id 当起点——否则冷启动会把历史签到
     * 全部弹一遍，像刷屏。
     */
    private void checkEvents(JSONArray evs) {
        if (lastEventId < 0) {
            if (evs != null && evs.length() > 0) {
                JSONObject newest = evs.optJSONObject(0);
                lastEventId = newest == null ? 0 : newest.optLong("id", 0);
            } else {
                lastEventId = 0;
            }
            return;
        }
        if (evs == null || evs.length() == 0) { return; }
        // 倒序遍历：从最旧的往后走，保证连签几条时横幅按时间顺序弹
        for (int i = evs.length() - 1; i >= 0; i--) {
            JSONObject e = evs.optJSONObject(i);
            if (e == null) { continue; }
            long id = e.optLong("id", 0);
            if (id <= lastEventId) { continue; }
            lastEventId = id;
            String status = e.optString("status");
            if ("signed".equals(status)) {
                alertEvent("已自动签到", e, OverlayAlert.LEVEL_OK);
            } else if ("answered".equals(status)) {
                String ansTitle = "cx".equals(e.optString("platform"))
                        ? (e.optString("trigger", "").contains("AI") ? "学习通 AI 已作答" : "学习通已自动交题")
                        : "AI 已自动作答";
                alertEvent(ansTitle, e, OverlayAlert.LEVEL_OK);
            } else if ("need_action".equals(status)) {
                // 验证码/手势/签到码/二维码/位置/人脸：明确用醒目标题提醒用户手动处理
                alertEvent("需要手动处理", e, OverlayAlert.LEVEL_URGENT);
            } else if ("notice".equals(status)) {
                alertEvent(resolveNoticeTitle(e), e, OverlayAlert.LEVEL_NOTICE);
            }
        }
    }

    /** 与后端 autosign._resolve_notice_title 一致：精准区分上课/考前/随堂题/手动签到/测试。 */
    private static String resolveNoticeTitle(JSONObject e) {
        String tr = e.optString("trigger", "");
        String nm = e.optString("name", "");
        String dt = e.optString("detail", "");
        if (tr.contains("课表")) { return "上课提醒"; }
        if (tr.contains("考试")) { return "考前提醒"; }
        if (tr.contains("测试")) { return "通知测试"; }
        if (tr.contains("按课程") || dt.contains("手动签到") || dt.contains("仅提醒")) {
            return "手动签到提醒";
        }
        if (tr.contains("AI") || tr.contains("随堂") || nm.contains("新题") || dt.contains("新题")
                || dt.contains("主观题") || dt.contains("简答") || dt.contains("作答")) {
            return "随堂题提醒";
        }
        return "课堂提醒";
    }

    /**
     * 事件提醒：亮屏且有悬浮窗权限时优先弹顶部灵动岛悬浮横幅（含排队与短震），同时在
     * 通知栏静默留痕；若息屏、无悬浮权限或显式指定 banner 测试模式，则直接弹高优系统横幅。
     */
    private void alertEvent(String title, JSONObject e, int level) {
        if (nm == null) { return; }
        String name = e.optString("name", "签到");
        String detail = e.optString("detail", "");
        String timeStr = e.optString("time", "");
        String who = name + (detail.isEmpty() ? "" : " · " + detail);
        String notifyMode = e.optString("notifyMode", "all");

        String jumpPlatform = "";
        if (level == OverlayAlert.LEVEL_URGENT || "随堂题提醒".equals(title)) {
            String plat = e.optString("platform", "");
            if ("cx".equals(plat) || "ykt".equals(plat)) {
                jumpPlatform = plat;
            }
        }

        boolean forceBanner = "banner".equals(notifyMode);
        boolean overlayShown = false;
        if (!forceBanner) {
            boolean vibrateOverlay = (level != OverlayAlert.LEVEL_OK);
            overlayShown = OverlayAlert.show(
                    this, title, who, timeStr, level, vibrateOverlay, jumpPlatform);
        }

        Notification.Builder b;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            b = new Notification.Builder(this, overlayShown ? EVENT_SILENT_CHANNEL : EVENT_CHANNEL);
        } else {
            //noinspection deprecation
            b = new Notification.Builder(this);
        }

        Intent open = new Intent(this, MainActivity.class);
        // singleTask 已在 manifest 声明，这里只要把它带到前台；用 NEW_TASK 另起
        // 任务在部分 ROM 上点通知会直接崩。
        open.setFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        if (!jumpPlatform.isEmpty()) {
            MainActivity.attachJumpExtras(this, open, "classroom", jumpPlatform);
        }
        int piFlag = Build.VERSION.SDK_INT >= Build.VERSION_CODES.M
                ? PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
                : PendingIntent.FLAG_UPDATE_CURRENT;
        int nid = EVENT_ID_BASE + (int) (Math.abs(e.optLong("id", 0)) % 900);
        PendingIntent pi = PendingIntent.getActivity(this, nid, open, piFlag);

        String cat = level == OverlayAlert.LEVEL_URGENT
                ? Notification.CATEGORY_ALARM
                : (level == OverlayAlert.LEVEL_NOTICE
                    ? Notification.CATEGORY_REMINDER
                    : Notification.CATEGORY_STATUS);

        //noinspection deprecation
        b.setSmallIcon(R.drawable.ic_stat_notify)
                .setContentTitle(title)
                .setContentText(who)
                .setContentIntent(pi)
                .setAutoCancel(true)
                .setCategory(cat)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setWhen(System.currentTimeMillis())
                .setShowWhen(true);
        if (overlayShown) {
            //noinspection deprecation
            b.setPriority(Notification.PRIORITY_LOW);
        } else {
            //noinspection deprecation
            b.setPriority(Notification.PRIORITY_HIGH)
                    .setDefaults(Notification.DEFAULT_ALL);
        }

        // 横幅也用自定义布局，和常驻胶囊同一套视觉：深底、粗标题、灰副行、等宽时间
        try {
            RemoteViews v = new RemoteViews(getPackageName(), R.layout.notify_alert);
            int barRes = level == OverlayAlert.LEVEL_URGENT
                    ? R.drawable.alert_bar_urgent
                    : (level == OverlayAlert.LEVEL_NOTICE
                        ? R.drawable.alert_bar_notice
                        : R.drawable.alert_bar);
            int titleColor = level == OverlayAlert.LEVEL_URGENT
                    ? resColor(R.color.alert_urgent)
                    : (level == OverlayAlert.LEVEL_NOTICE
                        ? resColor(R.color.alert_notice)
                        : resColor(R.color.alert_ok));
            v.setImageViewResource(R.id.alert_bar, barRes);
            v.setTextColor(R.id.alert_title, titleColor);
            v.setTextViewText(R.id.alert_title, title);
            v.setTextViewText(R.id.alert_name, who);
            v.setTextViewText(R.id.alert_time, timeStr);
            b.setCustomContentView(v);
            b.setCustomBigContentView(v);
        } catch (Throwable t) {
            Log.w(TAG, "横幅布局不可用，用默认样式：" + t);
            b.setStyle(new Notification.BigTextStyle().bigText(who));
        }

        try {
            nm.notify(nid, b.build());
        } catch (Throwable t) {
            Log.w(TAG, "弹签到横幅失败：" + t);
        }
    }

    private long currentTickMs() {
        if (sleeping || !guardActive) { return TICK_IDLE_MS; }
        return screenOn ? TICK_ACTIVE_MS : TICK_SCREEN_OFF_MS;
    }

    private void scheduleTick() {
        if (handler == null) { return; }
        handler.removeCallbacks(ticker);
        handler.postDelayed(ticker, currentTickMs());
    }

    private final Runnable ticker = new Runnable() {
        @Override
        public void run() {
            fetchState();
            scheduleTick();
        }
    };

    /** 最小的 GET，只要一个字符串回来。连不上就抛，由调用方吞掉。 */
    private static String httpGet(String url) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(3000);
        c.setReadTimeout(5000);
        c.setRequestMethod("GET");
        try {
            InputStream in = c.getInputStream();
            ByteArrayOutputStream buf = new ByteArrayOutputStream();
            byte[] chunk = new byte[4096];
            int n;
            while ((n = in.read(chunk)) > 0) { buf.write(chunk, 0, n); }
            in.close();
            return buf.toString(StandardCharsets.UTF_8.name());
        } finally {
            c.disconnect();
        }
    }

    /** 进程重建后（没有 Activity）也要把 HTTP 服务起起来，否则签到守护是断的。 */
    private void ensurePython() {
        // 冷启动给 25s 短暂建连锁：即使用户点开 App 后 1 秒立刻息屏，也能完整走完 Python 启动与 IM 首连
        acquireConnectLocksInternal(25000L);
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    Boot.ensure(getApplicationContext());
                    Log.i(TAG, "守护服务：Python 服务就绪 " + Boot.url());
                    onPythonReady();
                } catch (Throwable t) {
                    Log.e(TAG, "守护服务：Python 启动失败", t);
                }
            }
        }, "hfutone-service-boot").start();
    }

    @Override
    public void onDestroy() {
        if (instance == this) { instance = null; }
        cancelWakeAlarm();
        releaseBurstLocksInternal();
        releaseConnectLocksInternal();
        synchronized (CLASS_LOCK) {
            releaseClassGuardLocked();
        }
        if (handler != null) {
            handler.removeCallbacksAndMessages(null);
        }
        if (screenReceiver != null) {
            try { unregisterReceiver(screenReceiver); } catch (Throwable ignored) {}
            screenReceiver = null;
        }
        if (netCallback != null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
            try {
                ConnectivityManager cm = (ConnectivityManager) getSystemService(CONNECTIVITY_SERVICE);
                if (cm != null) { cm.unregisterNetworkCallback(netCallback); }
            } catch (Throwable ignored) {}
            netCallback = null;
        }
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
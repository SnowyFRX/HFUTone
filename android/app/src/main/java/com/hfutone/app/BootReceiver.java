package com.hfutone.app;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Build;

/**
 * 开机 / 应用更新后自动拉起签到守护前台服务。
 *
 * 国产 ROM（MIUI/HyperOS、EMUI/MagicOS、ColorOS、OriginOS、One UI）默认会拦截
 * 第三方应用自启动，所以这里只是把标准路径打通；用户还需在系统「自启动管理」
 * 里允许一次（设置 → 其他 → 自启动管理 有直达入口）。
 */
public class BootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        String action = intent == null ? "" : intent.getAction();
        if (!Intent.ACTION_BOOT_COMPLETED.equals(action)
                && !Intent.ACTION_MY_PACKAGE_REPLACED.equals(action)
                && !"android.intent.action.QUICKBOOT_POWERON".equals(action)
                && !"com.htc.intent.action.QUICKBOOT_POWERON".equals(action)) {
            return;
        }
        Intent svc = new Intent(context, KeepAliveService.class);
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(svc);
            } else {
                context.startService(svc);
            }
        } catch (Exception ignored) {
            // 被 ROM 拦截时静默失败，用户手动打开 App 仍会启动守护
        }
    }
}
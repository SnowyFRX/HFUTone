package com.hfutone.app;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.media.MediaMetadataRetriever;

import com.google.zxing.BarcodeFormat;
import com.google.zxing.BinaryBitmap;
import com.google.zxing.DecodeHintType;
import com.google.zxing.MultiFormatReader;
import com.google.zxing.RGBLuminanceSource;
import com.google.zxing.Result;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.multi.GenericMultipleBarcodeReader;
import com.google.zxing.multi.MultipleBarcodeReader;

import java.util.ArrayList;
import java.util.EnumMap;
import java.util.EnumSet;
import java.util.List;
import java.util.Map;

/**
 * 从一张图片里解二维码 —— 给 Chaquopy 里的 yktqr._decode_android 用。
 *
 * 为什么要有它：安卓端没装 OpenCV（APK 里既没有 cv2 也没有 numpy），yktqr
 * 在那边只能回「本机缺少图片二维码解码库」，把「截图里读签到码」这条路堵死。
 * 安卓是 Chaquopy：Python 与 Java 同进程，Python 里 jclass(...).decode(buf)
 * 就能走到这里，不需要另外起进程、也不需要相机会话。
 *
 * 只依赖 android.graphics（系统自带）和 com.google.zxing:core；不引 ZXing 的
 * android 那套 IntentIntegrator/Activity —— 我们不解相机的实时流，只解现成的图。
 *
 * 入口只有一个：
 *     String[] codes = QrDecode.decode(imageBytes);
 * 打不开图 / 解不出来 / 内存不够 / 任何异常，都返回空数组，绝不把异常漏给 Python：
 * 这条路在签到流程正中间，一次抛异常就能把整个取码步骤打断。
 */
public final class QrDecode {

    /** 手机原图动辄 4000px 以上，直接按像素数组解会吃掉上百 MB。长边先压到这里。 */
    private static final int MAX_SIDE = 1600;

    /** inSampleSize 只是粗压，压到目标的 2 倍以内就交给 createScaledBitmap 精确缩放。 */
    private static final int SAMPLE_TARGET = MAX_SIDE * 2;

    private QrDecode() {
    }

    /**
     * 解一张图里的所有二维码。
     *
     * @param imageBytes JPEG/PNG/WebP 原始字节（Chaquopy 会把 Python 的 bytes 转成 byte[]）
     * @return 解出来的文本，多码时都在；没有码或出错时返回长度为 0 的数组
     */
    public static String[] decode(byte[] imageBytes) {
        if (imageBytes == null || imageBytes.length == 0) {
            return new String[0];
        }
        Bitmap bitmap = null;
        try {
            bitmap = loadScaled(imageBytes);
            if (bitmap == null) {
                return new String[0];
            }
            return decodeBitmap(bitmap);
        } catch (Throwable t) {
            // 连 OutOfMemoryError 一起吞：宁可回「这张图没解出码」，
            // 也不能让一次粘贴图片把签到守护整个带崩。
            return new String[0];
        } finally {
            if (bitmap != null && !bitmap.isRecycled()) {
                bitmap.recycle();
            }
        }
    }

    /**
     * 从本地视频分片（如 HLS .ts）用系统原生 MediaMetadataRetriever 硬解抽关键帧并解二维码。
     * 供安卓端后台自动截码（无需打开 WebView <video>，也不需要 ffmpeg）。
     */
    public static String[] decodeVideoFile(String filePath) {
        if (filePath == null || filePath.isEmpty()) {
            return new String[0];
        }
        MediaMetadataRetriever mmr = null;
        try {
            mmr = new MediaMetadataRetriever();
            mmr.setDataSource(filePath);
            long durUs = 0L;
            try {
                String d = mmr.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION);
                if (d != null && !d.isEmpty()) {
                    durUs = Long.parseLong(d) * 1000L;
                }
            } catch (Throwable ignored) {}

            // 片尾优先用 OPTION_CLOSEST（捕获分片中段切出的二维码），片头用 OPTION_CLOSEST_SYNC 兜底
            long[][] probes = durUs > 600_000L
                    ? new long[][]{
                        { durUs - 200_000L, MediaMetadataRetriever.OPTION_CLOSEST },
                        { 0L, MediaMetadataRetriever.OPTION_CLOSEST_SYNC }
                    }
                    : new long[][]{
                        { 2_000_000L, MediaMetadataRetriever.OPTION_CLOSEST },
                        { 0L, MediaMetadataRetriever.OPTION_CLOSEST_SYNC }
                    };

            for (long[] probe : probes) {
                long t = Math.max(0L, probe[0]);
                int opt = (int) probe[1];
                Bitmap raw = null;
                Bitmap soft = null;
                Bitmap scaled = null;
                try {
                    raw = mmr.getFrameAtTime(t, opt);
                    if (raw == null) {
                        raw = mmr.getFrameAtTime(t, MediaMetadataRetriever.OPTION_CLOSEST_SYNC);
                    }
                    if (raw == null) {
                        raw = mmr.getFrameAtTime(t);
                    }
                    if (raw == null) {
                        continue;
                    }
                    // 防止部分机型返回 HARDWARE/RGB_565 位图导致 getPixels 抛 IllegalStateException
                    Bitmap usable = raw;
                    if (raw.getConfig() != Bitmap.Config.ARGB_8888) {
                        soft = raw.copy(Bitmap.Config.ARGB_8888, false);
                        if (soft == null) {
                            continue;
                        }
                        usable = soft;
                    }
                    Bitmap target = usable;
                    int w = usable.getWidth();
                    int h = usable.getHeight();
                    int side = Math.max(w, h);
                    if (side > MAX_SIDE) {
                        float f = (float) MAX_SIDE / side;
                        scaled = Bitmap.createScaledBitmap(
                                usable, Math.max(1, Math.round(w * f)), Math.max(1, Math.round(h * f)), true);
                        target = scaled;
                    }
                    String[] res = decodeBitmap(target);
                    if (res != null && res.length > 0) {
                        return res;
                    }
                } catch (Throwable ignored) {
                    // 单帧失败继续试下一帧
                } finally {
                    if (scaled != null && scaled != soft && scaled != raw && !scaled.isRecycled()) {
                        scaled.recycle();
                    }
                    if (soft != null && soft != raw && !soft.isRecycled()) {
                        soft.recycle();
                    }
                    if (raw != null && !raw.isRecycled()) {
                        raw.recycle();
                    }
                }
            }
            return new String[0];
        } catch (Throwable t) {
            return new String[0];
        } finally {
            if (mmr != null) {
                try { mmr.release(); } catch (Throwable ignored) {}
            }
        }
    }

    /**
     * 解码 + 压图。压两轮：
     * 1) 先只读尺寸（inJustDecodeBounds，不解像素），按 inSampleSize 翻倍粗压；
     * 2) 再按精确比例缩到长边 MAX_SIDE。
     * 二维码解码不怕分辨率小，怕的是 int[] 像素数组太大 —— 4000x3000 是 48MB。
     */
    private static Bitmap loadScaled(byte[] imageBytes) {
        BitmapFactory.Options bounds = new BitmapFactory.Options();
        bounds.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(imageBytes, 0, imageBytes.length, bounds);
        int srcW = bounds.outWidth;
        int srcH = bounds.outHeight;
        if (srcW <= 0 || srcH <= 0) {
            return null;                        // 不是图片，或格式不认
        }

        BitmapFactory.Options opts = new BitmapFactory.Options();
        opts.inPreferredConfig = Bitmap.Config.ARGB_8888;
        int sample = 1;
        int longSide = Math.max(srcW, srcH);
        while (longSide / (sample * 2) >= SAMPLE_TARGET) {
            sample *= 2;
        }
        opts.inSampleSize = sample;
        Bitmap bmp = BitmapFactory.decodeByteArray(imageBytes, 0, imageBytes.length, opts);
        if (bmp == null) {
            return null;
        }

        int curW = bmp.getWidth();
        int curH = bmp.getHeight();
        int side = Math.max(curW, curH);
        if (side > MAX_SIDE) {
            float f = (float) MAX_SIDE / side;
            int dstW = Math.max(1, Math.round(curW * f));
            int dstH = Math.max(1, Math.round(curH * f));
            Bitmap small = Bitmap.createScaledBitmap(bmp, dstW, dstH, true);
            if (small != bmp) {
                bmp.recycle();
                bmp = small;
            }
        }
        return bmp;
    }

    private static String[] decodeBitmap(Bitmap bitmap) {
        int w = bitmap.getWidth();
        int h = bitmap.getHeight();
        if (w <= 0 || h <= 0) {
            return new String[0];
        }
        int[] pixels = new int[w * h];
        bitmap.getPixels(pixels, 0, w, 0, 0, w, h);

        Map<DecodeHintType, Object> hints = new EnumMap<>(DecodeHintType.class);
        // TRY_HARDER：截图里的码常常小、糊、被缩放，多花一点时间能换来出码
        hints.put(DecodeHintType.TRY_HARDER, Boolean.TRUE);
        // 只认二维码：图里可能还有条形码或文档码，放开只会多出误判的字符串
        hints.put(DecodeHintType.POSSIBLE_FORMATS, EnumSet.of(BarcodeFormat.QR_CODE));
        hints.put(DecodeHintType.CHARACTER_SET, "UTF-8");

        List<String> out = new ArrayList<>();

        // 一张图里可能并排好几张码（截图里既有签到码又有公众号码）：
        // GenericMultipleBarcodeReader 会把图切成区域递归再读。
        try {
            RGBLuminanceSource source = new RGBLuminanceSource(w, h, pixels);
            BinaryBitmap binary = new BinaryBitmap(new HybridBinarizer(source));
            MultiFormatReader reader = new MultiFormatReader();
            reader.setHints(hints);
            MultipleBarcodeReader multi = new GenericMultipleBarcodeReader(reader);
            Result[] results = multi.decodeMultiple(binary);
            if (results != null) {
                for (Result r : results) {
                    add(out, r);
                }
            }
        } catch (Throwable ignored) {
            // 切区域偶尔会把唯一的码切坏，下面还有整图兜底
        }

        if (out.isEmpty()) {
            try {
                RGBLuminanceSource source = new RGBLuminanceSource(w, h, pixels);
                BinaryBitmap binary = new BinaryBitmap(new HybridBinarizer(source));
                MultiFormatReader reader = new MultiFormatReader();
                reader.setHints(hints);
                add(out, reader.decodeWithState(binary));
            } catch (Throwable ignored) {
                // NotFoundException 是常态：这张图里就是没有码
            }
        }

        return out.isEmpty() ? new String[0] : out.toArray(new String[0]);
    }

    private static void add(List<String> out, Result r) {
        if (r == null) {
            return;
        }
        String text = r.getText();
        if (text != null && !text.isEmpty() && !out.contains(text)) {
            out.add(text);
        }
    }
}
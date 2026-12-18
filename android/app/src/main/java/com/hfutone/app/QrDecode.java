package com.hfutone.app;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Rect;
import android.media.Image;
import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaFormat;
import android.media.MediaMetadataRetriever;

import com.google.zxing.BarcodeFormat;
import com.google.zxing.BinaryBitmap;
import com.google.zxing.DecodeHintType;
import com.google.zxing.LuminanceSource;
import com.google.zxing.MultiFormatReader;
import com.google.zxing.PlanarYUVLuminanceSource;
import com.google.zxing.RGBLuminanceSource;
import com.google.zxing.Result;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.multi.GenericMultipleBarcodeReader;
import com.google.zxing.multi.MultipleBarcodeReader;

import java.nio.ByteBuffer;
import java.util.ArrayList;
import java.util.Arrays;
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

    /** 单次盯流会话内的热复用硬件 H.264 解码器，省去每帧重复初始化 DSP 的 50~80ms 开销与功耗峰值；盯流结束即释放。 */
    private static final Object CODEC_LOCK = new Object();
    private static MediaCodec sCachedCodec;
    private static byte[] sCachedSps;
    private static byte[] sCachedPps;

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

            // 片尾优先用 OPTION_CLOSEST（捕获分片末段切出的最新动态码）；
            // 长分片（>4s）额外加抽片中点，降低错过 5 秒动态码刷新窗口的概率；片头用 SYNC 兜底。
            long[][] probes;
            if (durUs > 4_000_000L) {
                probes = new long[][]{
                    { durUs - 200_000L, MediaMetadataRetriever.OPTION_CLOSEST },
                    { durUs / 2L, MediaMetadataRetriever.OPTION_CLOSEST },
                    { 0L, MediaMetadataRetriever.OPTION_CLOSEST_SYNC }
                };
            } else if (durUs > 600_000L) {
                probes = new long[][]{
                    { durUs - 200_000L, MediaMetadataRetriever.OPTION_CLOSEST },
                    { 0L, MediaMetadataRetriever.OPTION_CLOSEST_SYNC }
                };
            } else {
                probes = new long[][]{
                    { 2_000_000L, MediaMetadataRetriever.OPTION_CLOSEST },
                    { 0L, MediaMetadataRetriever.OPTION_CLOSEST_SYNC }
                };
            }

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

    /** 释放盯流会话复用的硬件 H.264 解码器，盯流一结束立刻归还系统 DSP 资源（0 常驻占用）。 */
    public static void releaseH264Session() {
        synchronized (CODEC_LOCK) {
            releaseCachedCodecLocked();
        }
    }

    private static void releaseCachedCodecLocked() {
        if (sCachedCodec != null) {
            try { sCachedCodec.stop(); } catch (Throwable ignored) {}
            try { sCachedCodec.release(); } catch (Throwable ignored) {}
            sCachedCodec = null;
        }
        sCachedSps = null;
        sCachedPps = null;
    }

    private static MediaCodec obtainCodecLocked(byte[] sps, byte[] pps, int width, int height, boolean forceFresh)
            throws Exception {
        if (!forceFresh && sCachedCodec != null
                && Arrays.equals(sps, sCachedSps) && Arrays.equals(pps, sCachedPps)) {
            try {
                sCachedCodec.flush();
                return sCachedCodec;
            } catch (Throwable ignored) {
                releaseCachedCodecLocked();
            }
        } else {
            releaseCachedCodecLocked();
        }
        int initW = width > 0 ? width : 1920;
        int initH = height > 0 ? height : 1080;
        MediaFormat format = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, initW, initH);
        format.setByteBuffer("csd-0", ByteBuffer.wrap(sps));
        format.setByteBuffer("csd-1", ByteBuffer.wrap(pps));
        format.setInteger(
                MediaFormat.KEY_COLOR_FORMAT,
                MediaCodecInfo.CodecCapabilities.COLOR_FormatYUV420Flexible);
        MediaCodec codec = MediaCodec.createDecoderByType(MediaFormat.MIMETYPE_VIDEO_AVC);
        codec.configure(format, null, null, 0);
        codec.start();
        sCachedCodec = codec;
        sCachedSps = sps.clone();
        sCachedPps = pps.clone();
        return codec;
    }

    /**
     * 无头硬件解码单帧 H.264 IDR 关键帧（来自纯 Python RTMP 直连），直接读取 Y 亮度面送 ZXing 识码。
     *
     * 返回约定：
     *   - 非 null 且 length > 0：成功解码画面并识别到二维码；
     *   - 非 null 且 length == 0：成功解码画面，当前帧内没有二维码；
     *   - null：硬件解码器不可用或未能出帧，Python 侧应立即回退 HLS .ts 兜底通路。
     */
    public static String[] decodeH264Keyframe(
            byte[] sps, byte[] pps, byte[] idrAnnexB, int width, int height) {
        if (sps == null || sps.length == 0
                || pps == null || pps.length == 0
                || idrAnnexB == null || idrAnnexB.length == 0) {
            return null;
        }
        synchronized (CODEC_LOCK) {
            for (int attempt = 0; attempt < 2; attempt++) {
                String[] res = decodeWithCachedCodecLocked(sps, pps, idrAnnexB, width, height, attempt > 0);
                if (res != null) {
                    return res;
                }
                // 首次复用失败时销毁重建再试一次，仍失败才返回 null 回退 HLS
                releaseCachedCodecLocked();
            }
            return null;
        }
    }

    private static String[] decodeWithCachedCodecLocked(
            byte[] sps, byte[] pps, byte[] idrAnnexB, int width, int height, boolean forceFresh) {
        try {
            MediaCodec codec = obtainCodecLocked(sps, pps, width, height, forceFresh);
            // 内联拼接 Annex-B SPS + PPS + IDR：兼容联发科/三星/麒麟等芯片在 EOS + flush() 后的复用解码
            byte[] accessUnit = new byte[sps.length + pps.length + idrAnnexB.length];
            System.arraycopy(sps, 0, accessUnit, 0, sps.length);
            System.arraycopy(pps, 0, accessUnit, sps.length, pps.length);
            System.arraycopy(idrAnnexB, 0, accessUnit, sps.length + pps.length, idrAnnexB.length);

            boolean idrQueued = false;
            boolean eosQueued = false;
            MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
            long deadlineNs = System.nanoTime() + 1_400_000_000L;

            while (System.nanoTime() < deadlineNs) {
                if (!idrQueued) {
                    int inIdx = codec.dequeueInputBuffer(40_000L);
                    if (inIdx >= 0) {
                        ByteBuffer inBuf = codec.getInputBuffer(inIdx);
                        if (inBuf != null && inBuf.capacity() >= accessUnit.length) {
                            inBuf.clear();
                            inBuf.put(accessUnit);
                            codec.queueInputBuffer(
                                    inIdx, 0, accessUnit.length, 0L, MediaCodec.BUFFER_FLAG_KEY_FRAME);
                            idrQueued = true;
                        } else {
                            return null;
                        }
                    }
                } else if (!eosQueued) {
                    int inIdx = codec.dequeueInputBuffer(20_000L);
                    if (inIdx >= 0) {
                        codec.queueInputBuffer(
                                inIdx, 0, 0, 0L, MediaCodec.BUFFER_FLAG_END_OF_STREAM);
                        eosQueued = true;
                    }
                }

                int outIdx = codec.dequeueOutputBuffer(info, 40_000L);
                if (outIdx >= 0) {
                    boolean hasFrame = info.size > 0;
                    Image img = null;
                    PlanarYUVLuminanceSource yuv = null;
                    try {
                        if (hasFrame) {
                            img = codec.getOutputImage(outIdx);
                            if (img != null) {
                                yuv = extractYPlane(img);
                            }
                        }
                    } finally {
                        if (img != null) {
                            try { img.close(); } catch (Throwable ignored) {}
                        }
                        try { codec.releaseOutputBuffer(outIdx, false); } catch (Throwable ignored) {}
                    }
                    if (yuv != null) {
                        return decodeLuminance(yuv);
                    }
                    if ((info.flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0) {
                        break;
                    }
                }
            }
            return null;
        } catch (Throwable t) {
            return null;
        }
    }

    private static PlanarYUVLuminanceSource extractYPlane(Image img) {
        Image.Plane[] planes = img.getPlanes();
        if (planes == null || planes.length == 0) {
            return null;
        }
        Image.Plane yPlane = planes[0];
        ByteBuffer buf = yPlane.getBuffer();
        if (buf == null) {
            return null;
        }
        Rect crop = img.getCropRect();
        int left = crop != null ? Math.max(0, crop.left) : 0;
        int top = crop != null ? Math.max(0, crop.top) : 0;
        int cw = crop != null ? crop.width() : img.getWidth();
        int ch = crop != null ? crop.height() : img.getHeight();
        if (cw <= 0 || ch <= 0) {
            return null;
        }
        int rowStride = yPlane.getRowStride();
        int pixelStride = yPlane.getPixelStride();
        int step = 1;
        while (Math.max(cw / step, ch / step) > MAX_SIDE) {
            step *= 2;
        }
        int dw = Math.max(1, cw / step);
        int dh = Math.max(1, ch / step);
        byte[] out = new byte[dw * dh];
        int limit = buf.limit();
        for (int y = 0; y < dh; y++) {
            int srcRow = (top + y * step) * rowStride + left * pixelStride;
            int dstRow = y * dw;
            if (step == 1 && pixelStride == 1 && srcRow + dw <= limit) {
                buf.position(srcRow);
                buf.get(out, dstRow, dw);
            } else {
                for (int x = 0; x < dw; x++) {
                    int idx = srcRow + x * step * pixelStride;
                    out[dstRow + x] = (idx >= 0 && idx < limit) ? buf.get(idx) : 0;
                }
            }
        }
        return new PlanarYUVLuminanceSource(out, dw, dh, 0, 0, dw, dh, false);
    }

    private static String[] decodeBitmap(Bitmap bitmap) {
        int w = bitmap.getWidth();
        int h = bitmap.getHeight();
        if (w <= 0 || h <= 0) {
            return new String[0];
        }
        int[] pixels = new int[w * h];
        bitmap.getPixels(pixels, 0, w, 0, 0, w, h);
        return decodeLuminance(new RGBLuminanceSource(w, h, pixels));
    }

    private static String[] decodeLuminance(LuminanceSource source) {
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
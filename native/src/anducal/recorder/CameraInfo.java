// What the cameras offer: shown on the "Camera info" screen and used to pick the mode.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.recorder;

import android.graphics.ImageFormat;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CameraMetadata;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.util.Range;
import android.util.Rational;
import android.util.Size;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

final class CameraInfo {

    // one high-speed choice: a fixed frame rate and the smallest size that has it
    static final class Mode {
        final String cameraId;
        final int fps;
        final Size size;
        Mode(String id, int fps, Size size) { cameraId = id; this.fps = fps; this.size = size; }
        @Override public String toString() { return fps + " fps, " + size.getWidth() + "x" + size.getHeight(); }
    }

    static boolean hasCap(CameraCharacteristics c, int cap) {
        int[] caps = c.get(CameraCharacteristics.REQUEST_AVAILABLE_CAPABILITIES);
        if (caps == null) return false;
        for (int x : caps) if (x == cap) return true;
        return false;
    }

    // fixed-rate high-speed modes of the first back camera that has them, highest rate first
    static List<Mode> highSpeedModes(CameraManager cm) throws CameraAccessException {
        List<Mode> out = new ArrayList<>();
        for (String id : cm.getCameraIdList()) {
            CameraCharacteristics c = cm.getCameraCharacteristics(id);
            Integer facing = c.get(CameraCharacteristics.LENS_FACING);
            if (facing == null || facing != CameraMetadata.LENS_FACING_BACK) continue;
            if (!hasCap(c, CameraMetadata.REQUEST_AVAILABLE_CAPABILITIES_CONSTRAINED_HIGH_SPEED_VIDEO)) continue;
            StreamConfigurationMap map = c.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
            if (map == null) continue;
            List<Integer> rates = new ArrayList<>();
            for (Range<Integer> r : map.getHighSpeedVideoFpsRanges())
                if (r.getLower().equals(r.getUpper()) && !rates.contains(r.getUpper())) rates.add(r.getUpper());
            rates.sort((a, b) -> b - a);
            for (int fps : rates) {
                Size best = null;
                for (Size s : map.getHighSpeedVideoSizesFor(new Range<>(fps, fps)))
                    if (best == null || (long) s.getWidth() * s.getHeight() < (long) best.getWidth() * best.getHeight())
                        best = s;
                if (best != null) out.add(new Mode(id, fps, best));
            }
            if (!out.isEmpty()) return out;
        }
        return out;
    }

    static String describe(CameraManager cm) {
        StringBuilder sb = new StringBuilder();
        try {
            for (String id : cm.getCameraIdList()) {
                CameraCharacteristics c = cm.getCameraCharacteristics(id);
                Integer facing = c.get(CameraCharacteristics.LENS_FACING);
                sb.append("Camera ").append(id).append(": ")
                  .append(facing == null ? "?" : facing == CameraMetadata.LENS_FACING_BACK ? "back"
                          : facing == CameraMetadata.LENS_FACING_FRONT ? "front" : "external").append('\n');
                Integer level = c.get(CameraCharacteristics.INFO_SUPPORTED_HARDWARE_LEVEL);
                sb.append("  hardware level ").append(level).append('\n');
                int[] caps = c.get(CameraCharacteristics.REQUEST_AVAILABLE_CAPABILITIES);
                sb.append("  capabilities ").append(Arrays.toString(caps)).append(
                    "  (1 manual sensor, 9 constrained high speed)\n");
                sb.append("  sensor orientation ").append(c.get(CameraCharacteristics.SENSOR_ORIENTATION)).append('\n');
                Range<Long> exp = c.get(CameraCharacteristics.SENSOR_INFO_EXPOSURE_TIME_RANGE);
                if (exp != null) sb.append(String.format(java.util.Locale.ROOT, "  exposure %.4f .. %.0f ms\n",
                    exp.getLower() / 1e6, exp.getUpper() / 1e6));
                sb.append("  ISO ").append(c.get(CameraCharacteristics.SENSOR_INFO_SENSITIVITY_RANGE)).append('\n');
                Range<Integer> ev = c.get(CameraCharacteristics.CONTROL_AE_COMPENSATION_RANGE);
                Rational step = c.get(CameraCharacteristics.CONTROL_AE_COMPENSATION_STEP);
                sb.append("  AE compensation ").append(ev).append(" x ").append(step).append(" EV\n");
                StreamConfigurationMap map = c.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
                if (map == null) continue;
                if (hasCap(c, CameraMetadata.REQUEST_AVAILABLE_CAPABILITIES_CONSTRAINED_HIGH_SPEED_VIDEO)) {
                    for (Range<Integer> r : map.getHighSpeedVideoFpsRanges())
                        sb.append("  high speed ").append(r).append(" fps: ")
                          .append(Arrays.toString(map.getHighSpeedVideoSizesFor(r))).append('\n');
                }
                // the fastest normal (non high-speed) YUV output, smallest sizes
                Size[] yuv = map.getOutputSizes(ImageFormat.YUV_420_888);
                if (yuv != null) {
                    Size[] s = yuv.clone();
                    Arrays.sort(s, (a, b) -> Long.compare((long) a.getWidth() * a.getHeight(), (long) b.getWidth() * b.getHeight()));
                    sb.append("  YUV (normal session), smallest sizes:");
                    for (int i = 0; i < Math.min(4, s.length); i++) {
                        long d = map.getOutputMinFrameDuration(ImageFormat.YUV_420_888, s[i]);
                        sb.append(String.format(java.util.Locale.ROOT, " %dx%d@%.0f", s[i].getWidth(), s[i].getHeight(),
                            d > 0 ? 1e9 / d : 0.0));
                    }
                    sb.append('\n');
                }
                // RAW: formats, sizes with their max rate and stall, levels, CFA
                Integer wl = c.get(CameraCharacteristics.SENSOR_INFO_WHITE_LEVEL);
                android.hardware.camera2.params.BlackLevelPattern bl = c.get(CameraCharacteristics.SENSOR_BLACK_LEVEL_PATTERN);
                Integer cfa = c.get(CameraCharacteristics.SENSOR_INFO_COLOR_FILTER_ARRANGEMENT);
                if (wl != null || bl != null)
                    sb.append("  raw levels: black ").append(bl).append(", white ").append(wl)
                      .append(", CFA ").append(cfa == null ? "?" : CameraController.cfaName(cfa)).append('\n');
                for (int f : new int[] { ImageFormat.RAW10, ImageFormat.RAW12, ImageFormat.RAW_SENSOR }) {
                    Size[] rs;
                    try { rs = map.getOutputSizes(f); } catch (IllegalArgumentException e) { rs = null; }
                    if (rs == null || rs.length == 0) continue;
                    sb.append("  ").append(CameraController.formatName(f)).append(':');
                    for (Size z : rs) {
                        long d = map.getOutputMinFrameDuration(f, z), st = map.getOutputStallDuration(f, z);
                        sb.append(String.format(java.util.Locale.ROOT, " %dx%d@%.0f%s", z.getWidth(), z.getHeight(),
                            d > 0 ? 1e9 / d : 0.0, st > 0 ? String.format(java.util.Locale.ROOT, "(stall %.0f ms)", st / 1e6) : ""));
                    }
                    sb.append('\n');
                }
                Float mf = c.get(CameraCharacteristics.LENS_INFO_MINIMUM_FOCUS_DISTANCE);
                sb.append("  min focus distance ").append(mf).append(" dpt\n");
            }
        } catch (CameraAccessException | RuntimeException e) {
            sb.append("error: ").append(e).append('\n');
        }
        return sb.toString();
    }
}

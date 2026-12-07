// ROI sums of camera images on the CPU: only the ROI rows are read (bulk copies into a row
// buffer), RAW10 / RAW12 / RAW16 are unpacked there. One instance per worker thread.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.recorder;

import android.graphics.ImageFormat;
import android.media.Image;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.ShortBuffer;

final class RoiStats {

    /** RAW: sums per 2x2 CFA position (index (y & 1) * 2 + (x & 1), ROI starts at even x, y),
     *  pixel counts, pixels >= satLevel, raw maximum */
    static final class Raw {
        final long[] sum = new long[4];
        final int[] count = new int[4];
        int sat, total, max;
        int roiX, roiY, roiSide;
    }

    /** YUV: means of Y, U, V (0..255) and the fraction of Y >= 250 */
    static final class Yuv {
        double y, u, v, sat;
    }

    private byte[] row = new byte[0];
    private short[] rowS = new short[0];

    /** centred square ROI: side = frac x short side, aligned to `align` */
    static int[] roi(int w, int h, float frac, int align) {
        int side = (int) (Math.min(w, h) * frac);
        side = Math.max(align, side / align * align);
        int x0 = (w - side) / 2 / align * align;
        int y0 = (h - side) / 2 / 2 * 2;
        return new int[] { x0, y0, side };
    }

    void raw(Image img, float frac, int satLevel, Raw out) {
        java.util.Arrays.fill(out.sum, 0);
        java.util.Arrays.fill(out.count, 0);
        out.sat = 0;
        out.max = 0;
        Image.Plane p = img.getPlanes()[0];
        ByteBuffer buf = p.getBuffer();
        int rs = p.getRowStride();
        int w = img.getWidth(), h = img.getHeight();
        int fmt = img.getFormat();
        int[] r = roi(w, h, frac, 4);
        int x0 = r[0], y0 = r[1], side = r[2];
        out.roiX = x0; out.roiY = y0; out.roiSide = side;
        out.total = side * side;
        int max = 0, sat = 0;
        final int t = satLevel;
        if (fmt == ImageFormat.RAW10) {
            int bx0 = x0 / 4 * 5, nb = side / 4 * 5;
            if (row.length < nb) row = new byte[nb];
            final byte[] a = row;
            for (int y = y0; y < y0 + side; y++) {
                buf.position(y * rs + bx0);
                buf.get(a, 0, nb);
                long s0 = 0, s1 = 0;
                for (int i = 0; i < nb; i += 5) {
                    int lo = a[i + 4] & 0xff;
                    int p0 = ((a[i] & 0xff) << 2) | (lo & 3);
                    int p1 = ((a[i + 1] & 0xff) << 2) | ((lo >> 2) & 3);
                    int p2 = ((a[i + 2] & 0xff) << 2) | ((lo >> 4) & 3);
                    int p3 = ((a[i + 3] & 0xff) << 2) | (lo >> 6);
                    s0 += p0 + p2;
                    s1 += p1 + p3;
                    if (p0 >= t) sat++;
                    if (p1 >= t) sat++;
                    if (p2 >= t) sat++;
                    if (p3 >= t) sat++;
                    int m = Math.max(Math.max(p0, p1), Math.max(p2, p3));
                    if (m > max) max = m;
                }
                int base = (y & 1) * 2;
                out.sum[base] += s0;
                out.sum[base + 1] += s1;
            }
        } else if (fmt == ImageFormat.RAW12) {
            int bx0 = x0 / 2 * 3, nb = side / 2 * 3;
            if (row.length < nb) row = new byte[nb];
            final byte[] a = row;
            for (int y = y0; y < y0 + side; y++) {
                buf.position(y * rs + bx0);
                buf.get(a, 0, nb);
                long s0 = 0, s1 = 0;
                for (int i = 0; i < nb; i += 3) {
                    int lo = a[i + 2] & 0xff;
                    int p0 = ((a[i] & 0xff) << 4) | (lo & 15);
                    int p1 = ((a[i + 1] & 0xff) << 4) | (lo >> 4);
                    s0 += p0;
                    s1 += p1;
                    if (p0 >= t) sat++;
                    if (p1 >= t) sat++;
                    int m = Math.max(p0, p1);
                    if (m > max) max = m;
                }
                int base = (y & 1) * 2;
                out.sum[base] += s0;
                out.sum[base + 1] += s1;
            }
        } else {   // RAW_SENSOR: 16 bit little endian per pixel
            ShortBuffer sb = buf.order(ByteOrder.LITTLE_ENDIAN).asShortBuffer();
            int ps = p.getPixelStride() > 0 ? p.getPixelStride() : 2;
            if (ps != 2) throw new IllegalStateException("RAW_SENSOR pixel stride " + ps);
            if (rowS.length < side) rowS = new short[side];
            final short[] a = rowS;
            for (int y = y0; y < y0 + side; y++) {
                sb.position(y * rs / 2 + x0);
                sb.get(a, 0, side);
                long s0 = 0, s1 = 0;
                for (int i = 0; i < side; i += 2) {
                    int p0 = a[i] & 0xffff, p1 = a[i + 1] & 0xffff;
                    s0 += p0;
                    s1 += p1;
                    if (p0 >= t) sat++;
                    if (p1 >= t) sat++;
                    int m = Math.max(p0, p1);
                    if (m > max) max = m;
                }
                int base = (y & 1) * 2;
                out.sum[base] += s0;
                out.sum[base + 1] += s1;
            }
        }
        for (int k = 0; k < 4; k++) out.count[k] = side * side / 4;
        out.sat = sat;
        out.max = max;
    }

    void yuv(Image img, float frac, Yuv out) {
        int w = img.getWidth(), h = img.getHeight();
        int[] r = roi(w, h, frac, 2);
        int x0 = r[0], y0 = r[1], side = r[2];
        Image.Plane[] pl = img.getPlanes();
        // Y: every pixel of the ROI
        ByteBuffer yb = pl[0].getBuffer();
        int yrs = pl[0].getRowStride(), yps = pl[0].getPixelStride();
        int n = side * yps;
        if (row.length < n) row = new byte[n];
        byte[] a = row;
        long sy = 0;
        int sat = 0;
        for (int y = y0; y < y0 + side; y++) {
            yb.position(y * yrs + x0 * yps);
            yb.get(a, 0, (side - 1) * yps + 1);
            for (int i = 0; i < side; i++) {
                int v = a[i * yps] & 0xff;
                sy += v;
                if (v >= 250) sat++;
            }
        }
        // U, V: half resolution
        long su = 0, sv = 0;
        int cx0 = x0 / 2, cy0 = y0 / 2, cs = side / 2;
        for (int k = 1; k <= 2; k++) {
            ByteBuffer cb = pl[k].getBuffer();
            int crs = pl[k].getRowStride(), cps = pl[k].getPixelStride();
            int cn = (cs - 1) * cps + 1;
            if (row.length < cn) row = new byte[cn];
            a = row;
            long s = 0;
            for (int y = cy0; y < cy0 + cs; y++) {
                cb.position(y * crs + cx0 * cps);
                cb.get(a, 0, cn);
                for (int i = 0; i < cs; i++) s += a[i * cps] & 0xff;
            }
            if (k == 1) su = s; else sv = s;
        }
        double ny = (double) side * side, nc = (double) cs * cs;
        out.y = sy / ny;
        out.u = su / nc;
        out.v = sv / nc;
        out.sat = sat / ny;
    }
}

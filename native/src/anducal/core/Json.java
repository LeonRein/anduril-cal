// A small JSON parser and writer (no org.json: this package also runs on the PC).
// Objects -> LinkedHashMap<String, Object> (order kept), arrays -> ArrayList<Object>,
// numbers -> Long (integers without fraction / exponent that fit) or Double, true/false -> Boolean.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.core;

import java.io.IOException;
import java.io.Writer;
import java.math.BigDecimal;
import java.math.MathContext;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

public final class Json {
    private Json() {}

    // ---------------- parsing ----------------

    public static Object parse(String text) {
        P p = new P(text);
        p.ws();
        Object v = p.value();
        p.ws();
        if (p.i != p.s.length()) throw p.err("trailing characters");
        return v;
    }

    @SuppressWarnings("unchecked")
    public static Map<String, Object> parseObject(String text) {
        Object o = parse(text);
        if (!(o instanceof Map)) throw new IllegalArgumentException("JSON: not an object");
        return (Map<String, Object>) o;
    }

    private static final class P {
        final String s;
        int i;

        P(String s) {
            // a byte order mark is not JSON, but files written by some tools have one
            this.s = s.startsWith("﻿") ? s.substring(1) : s;
        }

        IllegalArgumentException err(String what) {
            return new IllegalArgumentException("JSON: " + what + " at offset " + i);
        }

        void ws() {
            while (i < s.length()) {
                char c = s.charAt(i);
                if (c == ' ' || c == '\t' || c == '\n' || c == '\r') i++;
                else break;
            }
        }

        Object value() {
            if (i >= s.length()) throw err("unexpected end");
            char c = s.charAt(i);
            switch (c) {
                case '{': return object();
                case '[': return array();
                case '"': return string();
                case 't': word("true"); return Boolean.TRUE;
                case 'f': word("false"); return Boolean.FALSE;
                case 'n': word("null"); return null;
                default:
                    if (c == '-' || (c >= '0' && c <= '9')) return number();
                    throw err("unexpected '" + c + "'");
            }
        }

        void word(String w) {
            if (!s.startsWith(w, i)) throw err("expected " + w);
            i += w.length();
        }

        Map<String, Object> object() {
            Map<String, Object> m = new LinkedHashMap<>();
            i++;
            ws();
            if (i < s.length() && s.charAt(i) == '}') { i++; return m; }
            while (true) {
                ws();
                if (i >= s.length() || s.charAt(i) != '"') throw err("expected a key");
                String k = string();
                ws();
                if (i >= s.length() || s.charAt(i) != ':') throw err("expected ':'");
                i++;
                ws();
                m.put(k, value());
                ws();
                if (i >= s.length()) throw err("unexpected end in object");
                char c = s.charAt(i++);
                if (c == '}') return m;
                if (c != ',') throw err("expected ',' or '}'");
            }
        }

        List<Object> array() {
            List<Object> a = new ArrayList<>();
            i++;
            ws();
            if (i < s.length() && s.charAt(i) == ']') { i++; return a; }
            while (true) {
                ws();
                a.add(value());
                ws();
                if (i >= s.length()) throw err("unexpected end in array");
                char c = s.charAt(i++);
                if (c == ']') return a;
                if (c != ',') throw err("expected ',' or ']'");
            }
        }

        String string() {
            i++;   // opening quote
            StringBuilder sb = null;
            int start = i;
            while (true) {
                if (i >= s.length()) throw err("unterminated string");
                char c = s.charAt(i);
                if (c == '"') {
                    String out = sb == null ? s.substring(start, i) : sb.append(s, start, i).toString();
                    i++;
                    return out;
                }
                if (c == '\\') {
                    if (sb == null) sb = new StringBuilder();
                    sb.append(s, start, i);
                    i++;
                    if (i >= s.length()) throw err("bad escape");
                    char e = s.charAt(i++);
                    switch (e) {
                        case '"': sb.append('"'); break;
                        case '\\': sb.append('\\'); break;
                        case '/': sb.append('/'); break;
                        case 'b': sb.append('\b'); break;
                        case 'f': sb.append('\f'); break;
                        case 'n': sb.append('\n'); break;
                        case 'r': sb.append('\r'); break;
                        case 't': sb.append('\t'); break;
                        case 'u':
                            if (i + 4 > s.length()) throw err("bad \\u escape");
                            try {
                                sb.append((char) Integer.parseInt(s.substring(i, i + 4), 16));
                            } catch (NumberFormatException ex) {
                                throw err("bad \\u escape");
                            }
                            i += 4;
                            break;
                        default: throw err("bad escape \\" + e);
                    }
                    start = i;
                    continue;
                }
                if (c < 0x20) throw err("control character in string");
                i++;
            }
        }

        Object number() {
            int start = i;
            boolean integer = true;
            if (s.charAt(i) == '-') i++;
            while (i < s.length()) {
                char c = s.charAt(i);
                if (c >= '0' && c <= '9') i++;
                else if (c == '.' || c == 'e' || c == 'E' || c == '+' || c == '-') { integer = false; i++; }
                else break;
            }
            String t = s.substring(start, i);
            try {
                if (integer && t.length() < 19) return Long.parseLong(t);
                return Double.parseDouble(t);
            } catch (NumberFormatException ex) {
                throw err("bad number " + t);
            }
        }
    }

    // ---------------- typed access (for parsed values) ----------------

    @SuppressWarnings("unchecked")
    public static Map<String, Object> obj(Object o, String what) {
        if (!(o instanceof Map)) throw new IllegalArgumentException(what + ": not an object");
        return (Map<String, Object>) o;
    }

    @SuppressWarnings("unchecked")
    public static List<Object> arr(Object o, String what) {
        if (!(o instanceof List)) throw new IllegalArgumentException(what + ": not an array");
        return (List<Object>) o;
    }

    public static Object req(Map<String, Object> m, String key, String what) {
        if (!m.containsKey(key)) throw new IllegalArgumentException(what + ": missing \"" + key + "\"");
        return m.get(key);
    }

    public static double num(Object o, String what) {
        if (!(o instanceof Number)) throw new IllegalArgumentException(what + ": not a number");
        return ((Number) o).doubleValue();
    }

    public static int integer(Object o, String what) {
        double d = num(o, what);
        if (d != Math.rint(d) || Math.abs(d) > Integer.MAX_VALUE) throw new IllegalArgumentException(what + ": not an integer");
        return (int) d;
    }

    public static String str(Object o, String what) {
        if (!(o instanceof String)) throw new IllegalArgumentException(what + ": not a string");
        return (String) o;
    }

    public static boolean bool(Object o, String what) {
        if (!(o instanceof Boolean)) throw new IllegalArgumentException(what + ": not true/false");
        return (Boolean) o;
    }

    public static double optNum(Map<String, Object> m, String key, double def) {
        Object o = m.get(key);
        return o instanceof Number ? ((Number) o).doubleValue() : def;
    }

    public static String optStr(Map<String, Object> m, String key, String def) {
        Object o = m.get(key);
        return o instanceof String ? (String) o : def;
    }

    // ---------------- writing ----------------

    public static String quote(String s) {
        StringBuilder sb = new StringBuilder(s.length() + 2).append('"');
        for (int k = 0; k < s.length(); k++) {
            char c = s.charAt(k);
            switch (c) {
                case '"': sb.append("\\\""); break;
                case '\\': sb.append("\\\\"); break;
                case '\n': sb.append("\\n"); break;
                case '\r': sb.append("\\r"); break;
                case '\t': sb.append("\\t"); break;
                default:
                    if (c < 0x20) sb.append(String.format(Locale.ROOT, "\\u%04x", (int) c));
                    else sb.append(c);
            }
        }
        return sb.append('"').toString();
    }

    /** a number with up to `digits` significant digits, no trailing zeros; non-finite -> null */
    public static String num(double v, int digits) {
        if (Double.isNaN(v) || Double.isInfinite(v)) return "null";
        if (v == 0) return "0";
        if (v == Math.rint(v) && Math.abs(v) < 1e15) return Long.toString((long) v);
        String s = new BigDecimal(v).round(new MathContext(digits)).stripTrailingZeros().toString();
        return s;   // BigDecimal.toString: plain or "1.5E-7", both valid JSON
    }

    /** a number with a fixed number of decimals (trailing zeros removed) */
    public static String fixed(double v, int decimals) {
        if (Double.isNaN(v) || Double.isInfinite(v)) return "null";
        String s = String.format(Locale.ROOT, "%." + decimals + "f", v);
        if (s.indexOf('.') >= 0) {
            int e = s.length();
            while (s.charAt(e - 1) == '0') e--;
            if (s.charAt(e - 1) == '.') e--;
            s = s.substring(0, e);
        }
        if (s.equals("-0")) s = "0";
        return s;
    }

    /** compact JSON of maps, lists, arrays, strings, numbers, booleans and null */
    public static String write(Object v) {
        StringBuilder sb = new StringBuilder();
        write(sb, v, -1, 0);
        return sb.toString();
    }

    /** indented JSON (indent spaces per level; nested containers with only scalars stay on one line) */
    public static String write(Object v, int indent) {
        StringBuilder sb = new StringBuilder();
        write(sb, v, indent, 0);
        return sb.toString();
    }

    public static void write(Writer w, Object v, int indent) throws IOException {
        w.write(write(v, indent));
    }

    private static boolean scalar(Object v) {
        return !(v instanceof Map) && !(v instanceof Iterable) && !(v != null && v.getClass().isArray()
                && !(v instanceof char[]));
    }

    private static boolean flat(Object v) {
        if (v instanceof Map) {
            for (Object o : ((Map<?, ?>) v).values()) if (!scalar(o)) return false;
            return ((Map<?, ?>) v).size() <= 12;
        }
        if (v instanceof Iterable) {
            for (Object o : (Iterable<?>) v) if (!scalar(o)) return false;
            return true;
        }
        return true;
    }

    private static void nl(StringBuilder sb, int indent, int level) {
        if (indent < 0) return;
        sb.append('\n');
        for (int k = 0; k < indent * level; k++) sb.append(' ');
    }

    private static void write(StringBuilder sb, Object v, int indent, int level) {
        if (v == null) { sb.append("null"); return; }
        if (v instanceof String) { sb.append(quote((String) v)); return; }
        if (v instanceof Boolean) { sb.append(v.toString()); return; }
        if (v instanceof Double || v instanceof Float) { sb.append(num(((Number) v).doubleValue(), 7)); return; }
        if (v instanceof Number) { sb.append(v.toString()); return; }
        if (v instanceof int[]) {
            List<Object> l = new ArrayList<>();
            for (int x : (int[]) v) l.add(x);
            write(sb, l, indent, level);
            return;
        }
        if (v instanceof long[]) {
            List<Object> l = new ArrayList<>();
            for (long x : (long[]) v) l.add(x);
            write(sb, l, indent, level);
            return;
        }
        if (v instanceof double[]) {
            List<Object> l = new ArrayList<>();
            for (double x : (double[]) v) l.add(x);
            write(sb, l, indent, level);
            return;
        }
        if (v instanceof Object[]) {
            List<Object> l = new ArrayList<>();
            for (Object x : (Object[]) v) l.add(x);
            write(sb, l, indent, level);
            return;
        }
        boolean oneLine = indent < 0 || flat(v);
        if (v instanceof Map) {
            sb.append('{');
            boolean first = true;
            for (Map.Entry<?, ?> e : ((Map<?, ?>) v).entrySet()) {
                if (!first) sb.append(oneLine && indent >= 0 ? ", " : ",");
                first = false;
                if (!oneLine) nl(sb, indent, level + 1);
                sb.append(quote(String.valueOf(e.getKey()))).append(indent >= 0 ? ": " : ":");
                write(sb, e.getValue(), indent, level + 1);
            }
            if (!oneLine && !first) nl(sb, indent, level);
            sb.append('}');
            return;
        }
        if (v instanceof Iterable) {
            sb.append('[');
            boolean first = true;
            for (Object o : (Iterable<?>) v) {
                if (!first) sb.append(oneLine && indent >= 0 ? ", " : ",");
                first = false;
                if (!oneLine) nl(sb, indent, level + 1);
                write(sb, o, indent, level + 1);
            }
            if (!oneLine && !first) nl(sb, indent, level);
            sb.append(']');
            return;
        }
        sb.append(quote(v.toString()));
    }

    /** small helper to build ordered maps: Json.map("a", 1, "b", "x") */
    public static Map<String, Object> map(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int k = 0; k + 1 < kv.length; k += 2) m.put(String.valueOf(kv[k]), kv[k + 1]);
        return m;
    }
}

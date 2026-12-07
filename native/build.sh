#!/usr/bin/env bash
# Build the anduril-cal app APK without Gradle: aapt2 (manifest + assets), javac, d8, zipalign, apksigner.
# Needs the Android SDK (platform 36, build-tools) and JDK 17. Signed with the debug key.
# The run files (../runs/*.json) are bundled as assets (assets/runs/, copied here at build time).
# Output: native/build/anduril-cal.apk
# Install: native/build.sh --install   (adb, USB debugging on the phone; stops the running app first)
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
SDK=${ANDROID_HOME:-/opt/android-sdk}
BT=$(ls -d "$SDK"/build-tools/* | sort -V | tail -1)
PLATFORM=$(ls -d "$SDK"/platforms/android-* | sort -V | tail -1)/android.jar
export JAVA_HOME=${JAVA_HOME_17:-/usr/lib/jvm/java-17-openjdk}
export PATH="$JAVA_HOME/bin:$PATH"   # d8 and apksigner need Java 11+
B=$HERE/build
ADB=$SDK/platform-tools/adb

rm -rf "$B"
mkdir -p "$B/classes" "$B/dex"

# bundled run files
rm -rf "$HERE/assets/runs"
mkdir -p "$HERE/assets/runs"
cp "$HERE"/../runs/*.json "$HERE/assets/runs/"

"$BT/aapt2" link -o "$B/base.apk" -I "$PLATFORM" --manifest "$HERE/AndroidManifest.xml" \
    -A "$HERE/assets" --min-sdk-version 29 --target-sdk-version 36

# -source/-target 8 with android.jar as the boot class path (d8 desugars lambdas)
"$JAVA_HOME/bin/javac" -source 8 -target 8 -bootclasspath "$PLATFORM:$BT/core-lambda-stubs.jar" -Xlint:-options \
    -encoding UTF-8 -d "$B/classes" $(find "$HERE/src" -name '*.java')

"$BT/d8" --min-api 29 --lib "$PLATFORM" --output "$B/dex" $(find "$B/classes" -name '*.class')

cp "$B/base.apk" "$B/unsigned.apk"
python3 -c "import sys, zipfile; z = zipfile.ZipFile(sys.argv[1], 'a', zipfile.ZIP_DEFLATED); z.write(sys.argv[2], 'classes.dex'); z.close()" \
    "$B/unsigned.apk" "$B/dex/classes.dex"
"$BT/zipalign" -f 4 "$B/unsigned.apk" "$B/aligned.apk"
"$BT/apksigner" sign --ks "$HOME/.android/debug.keystore" --ks-pass pass:android \
    --key-pass pass:android --ks-key-alias androiddebugkey \
    --out "$B/anduril-cal.apk" "$B/aligned.apk"
echo "built: $B/anduril-cal.apk"

if [ "${1:-}" = "--install" ]; then
    # a running instance keeps the camera; "am start" right after install can fail with camera error 2
    "$ADB" shell am force-stop anducal.recorder || true
    "$ADB" install -r "$B/anduril-cal.apk"
fi

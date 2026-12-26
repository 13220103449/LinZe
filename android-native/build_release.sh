#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

SDK="/Users/fs/Library/Android/sdk"
BT="$SDK/build-tools/36.0.0"
PLATFORM="$SDK/platforms/android-36/android.jar"
KEYSTORE="$HOME/.config/linze/linze-release.keystore"
PASSFILE="$HOME/.config/linze/keystore_pass"

[ -f "$KEYSTORE" ] || { echo "❌ Missing keystore: $KEYSTORE"; exit 1; }
[ -f "$PASSFILE" ] || { echo "❌ Missing passfile: $PASSFILE"; exit 1; }
PASS="$(cat "$PASSFILE")"

rm -rf build dist
mkdir -p build/classes build/dex build/gen dist

# Reuse launcher icons from ../android/res
cp -r ../android/res build/res

"$BT/aapt2" compile --dir build/res -o build/res.zip
"$BT/aapt2" link -o build/base.apk -I "$PLATFORM" --manifest AndroidManifest.xml --java build/gen build/res.zip --auto-add-overlay

find src build/gen -name "*.java" > build/sources.txt
javac -encoding UTF-8 -source 11 -target 11 -classpath "$PLATFORM" -d build/classes @build/sources.txt

"$BT/d8" --lib "$PLATFORM" --output build/dex $(find build/classes -name "*.class")
cp build/base.apk build/unsigned.apk
(cd build/dex && zip -q -r ../unsigned.apk classes.dex)

"$BT/zipalign" -f 4 build/unsigned.apk build/aligned.apk
"$BT/apksigner" sign --ks "$KEYSTORE" --ks-pass "pass:$PASS" --key-pass "pass:$PASS" \
  --out dist/linze-native-v3.10.0.apk build/aligned.apk
"$BT/apksigner" verify --print-certs dist/linze-native-v3.10.0.apk
ls -lh dist/linze-native-v3.10.0.apk
echo "✅ PURE NATIVE APK built: $(pwd)/dist/linze-native-v3.10.0.apk"

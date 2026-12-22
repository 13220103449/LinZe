#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
SDK="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
BT="$SDK/build-tools/36.0.0"
PLATFORM="$SDK/platforms/android-36/android.jar"

OUT="build"
DIST="dist"
rm -rf "$OUT" "$DIST"
mkdir -p "$OUT/compiled" "$OUT/gen" "$OUT/classes" "$OUT/dex" "$DIST"

echo "[1/6] Compiling resources with aapt2..."
"$BT/aapt2" compile --dir res -o "$OUT/compiled/res.zip"

echo "[2/6] Linking APK with aapt2..."
"$BT/aapt2" link \
  -o "$OUT/base.apk" \
  -I "$PLATFORM" \
  --manifest AndroidManifest.xml \
  --java "$OUT/gen" \
  --auto-add-overlay \
  "$OUT/compiled/res.zip"

echo "[3/6] Compiling Java sources..."
javac -source 11 -target 11 -encoding UTF-8 \
  -cp "$PLATFORM" \
  -d "$OUT/classes" \
  $(find src "$OUT/gen" -name "*.java")

echo "[4/6] Converting bytecode to DEX with d8..."
"$BT/d8" --lib "$PLATFORM" --output "$OUT/dex" \
  $(find "$OUT/classes" -name "*.class")

echo "[5/6] Packaging & aligning APK..."
cp "$OUT/base.apk" "$OUT/unsigned.apk"
(cd "$OUT/dex" && zip -q "../unsigned.apk" classes.dex)
"$BT/zipalign" -f 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"

echo "[6/6] Signing debug APK..."
KEYSTORE="$HOME/.android/debug.keystore"
if [ ! -f "$KEYSTORE" ]; then
  mkdir -p "$HOME/.android"
  keytool -genkeypair -v -keystore "$KEYSTORE" -storepass android \
    -alias androiddebugkey -keypass android -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=Android Debug,O=Android,C=US"
fi
"$BT/apksigner" sign \
  --ks "$KEYSTORE" --ks-pass pass:android --key-pass pass:android \
  --out "$DIST/muse-agent.apk" \
  "$OUT/aligned.apk"

ls -lh "$DIST/muse-agent.apk"
echo "✅ Build succeeded: $(pwd)/$DIST/muse-agent.apk"

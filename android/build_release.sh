#!/usr/bin/env bash
set -euo pipefail

# Build a persistent Release-signed APK for LinZe Android v2.3.0
# Keystore is stored safely outside git at ~/.config/linze/linze-release.keystore (chmod 600).
cd "$(dirname "$0")"
SDK="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
BT="$SDK/build-tools/36.0.0"
PLATFORM="$SDK/platforms/android-36/android.jar"

KEY_DIR="$HOME/.config/linze"
KEYSTORE="$KEY_DIR/linze-release.keystore"
PASS_FILE="$KEY_DIR/keystore_pass"
mkdir -p "$KEY_DIR"
chmod 700 "$KEY_DIR"

if [ ! -f "$KEYSTORE" ]; then
  PASS="$(openssl rand -hex 16)"
  printf '%s' "$PASS" > "$PASS_FILE"
  chmod 600 "$PASS_FILE"
  keytool -genkeypair -keystore "$KEYSTORE" -storepass "$PASS" \
    -alias linze_release -keypass "$PASS" -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=LinZe Personal Agent,O=LinZe,C=CN" >/dev/null 2>&1
  chmod 600 "$KEYSTORE"
  echo "🔐 已生成正式 Release 签名证书：${KEYSTORE}（请妥善备份）"
fi
PASS="$(cat "$PASS_FILE")"

OUT="build"
DIST="dist"
rm -rf "$OUT" "$DIST"
mkdir -p "$OUT/compiled" "$OUT/gen" "$OUT/classes" "$OUT/dex" "$DIST"

"$BT/aapt2" compile --dir res -o "$OUT/compiled/res.zip"
"$BT/aapt2" link -o "$OUT/base.apk" -I "$PLATFORM" \
  --manifest AndroidManifest.xml --java "$OUT/gen" --auto-add-overlay "$OUT/compiled/res.zip"
javac -source 11 -target 11 -encoding UTF-8 -cp "$PLATFORM" -d "$OUT/classes" $(find src "$OUT/gen" -name "*.java")
"$BT/d8" --release --lib "$PLATFORM" --output "$OUT/dex" $(find "$OUT/classes" -name "*.class")
cp "$OUT/base.apk" "$OUT/unsigned.apk"
(cd "$OUT/dex" && zip -q "../unsigned.apk" classes.dex)
"$BT/zipalign" -f 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"
"$BT/apksigner" sign --ks "$KEYSTORE" --ks-pass "pass:$PASS" --key-pass "pass:$PASS" \
  --out "$DIST/linze-release.apk" "$OUT/aligned.apk"

"$BT/apksigner" verify --print-certs "$DIST/linze-release.apk" | head -4
ls -lh "$DIST/linze-release.apk"
echo "✅ Release APK built: $(pwd)/$DIST/linze-release.apk"

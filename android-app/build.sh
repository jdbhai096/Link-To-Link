#!/bin/bash
# Link To Link Android v1.1 build: plain javac + d8 + aapt2 + apksigner (no Gradle).
# Skydive-style live: MJPEG /stream, overlay cursor/ripple, voice-ready UI.
# Change 0 of 10 toward v1.2.
set -e
cd "$(dirname "$0")"
export JAVA_HOME="$HOME/workspace/jdk17"
export PATH="$JAVA_HOME/bin:$PATH"
BT="$HOME/workspace/android-sdk/build-tools/android-14"
AJAR="$HOME/workspace/android-sdk/platforms/android-34/android.jar"
rm -rf build && mkdir -p build/classes build/dex
"$BT/aapt2" compile --dir res -o build/res.zip
"$BT/aapt2" link -o build/unsigned.apk -I "$AJAR" --manifest AndroidManifest.xml \
  --min-sdk-version 26 --target-sdk-version 34 \
  --version-code 2 --version-name 1.1 build/res.zip
find src -name '*.java' > build/sources.txt
"$JAVA_HOME/bin/javac" -encoding UTF-8 -source 17 -target 17 -cp "$AJAR" -d build/classes @build/sources.txt
"$BT/d8" --lib "$AJAR" --min-api 26 --output build/dex $(find build/classes -name '*.class')
cd build/dex && zip -q ../unsigned.apk classes.dex && cd ../..
"$BT/zipalign" -f 4 build/unsigned.apk build/aligned.apk
if [ ! -f link-to-link-android.keystore ]; then
  "$JAVA_HOME/bin/keytool" -genkeypair -keystore link-to-link-android.keystore \
    -alias jdlink -keyalg RSA -keysize 2048 -validity 10000 \
    -storepass android -keypass android -dname "CN=Link To Link,O=JD AI Studio"
fi
mkdir -p "$HOME/workspace/your_files"
"$BT/apksigner" sign --ks link-to-link-android.keystore --ks-pass pass:android \
  --key-pass pass:android --out "$HOME/workspace/your_files/Link-To-Link-Android-v1.1.apk" build/aligned.apk
"$BT/apksigner" verify --verbose "$HOME/workspace/your_files/Link-To-Link-Android-v1.1.apk"
"$BT/aapt2" dump badging "$HOME/workspace/your_files/Link-To-Link-Android-v1.1.apk" | head -20
ls -lh "$HOME/workspace/your_files/Link-To-Link-Android-v1.1.apk"

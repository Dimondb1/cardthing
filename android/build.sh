#!/usr/bin/env bash
# Build the Play app: an Android App Bundle (.aab) to upload in Play Console, and an .apk of the same.
#
#   android/build.sh <folder to work in> <keystore> [where to fetch the pictures from]
#
# Needs Node 18 or later, a JDK (17 or later), the Android SDK (ANDROID_HOME, with platforms;android-36 and
# build-tools;35.0.0 and their licences accepted) and, for the keystore's two passwords, the environment variables
# RIPRAPTOR_KEYSTORE_PASSWORD and RIPRAPTOR_KEY_PASSWORD. Nothing secret is kept in the repository: the keystore is
# the owner's file, kept outside it, and its key's alias is "upload".
#
# The app is only a doorway to the site (web/android_app.py), so the site's changes never need a new build. Build
# again when twa-manifest.json changes (its appVersionCode must go up by one each upload), or once a year when Play
# asks apps to target the newest Android: raise BUBBLEWRAP here, whose template follows it.
set -euo pipefail
BUBBLEWRAP=1.28.0
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="${1:?a folder to work in}"; KEYSTORE="${2:?the upload keystore}"; PICTURES="${3:-}"
: "${ANDROID_HOME:?set ANDROID_HOME to the Android SDK}"
: "${RIPRAPTOR_KEYSTORE_PASSWORD:?the keystore password}" "${RIPRAPTOR_KEY_PASSWORD:?the key password}"
mkdir -p "$WORK/tools" "$WORK/project"
WORK="$(cd "$WORK" && pwd)"; KEYSTORE="$(cd "$(dirname "$KEYSTORE")" && pwd)/$(basename "$KEYSTORE")"
[ -d "$WORK/tools/node_modules/@bubblewrap/core" ] || (cd "$WORK/tools" && npm init -y >/dev/null && npm install --no-audit --no-fund "@bubblewrap/core@$BUBBLEWRAP")
cp "$HERE/generate.js" "$WORK/tools/generate.js"
(cd "$WORK/tools" && node generate.js "$HERE/twa-manifest.json" "$WORK/project" $PICTURES)
cd "$WORK/project"
echo "sdk.dir=$ANDROID_HOME" > local.properties
chmod +x gradlew
./gradlew --no-daemon -q bundleRelease assembleRelease \
  -Pandroid.injected.signing.store.file="$KEYSTORE" \
  -Pandroid.injected.signing.store.password="$RIPRAPTOR_KEYSTORE_PASSWORD" \
  -Pandroid.injected.signing.key.alias=upload \
  -Pandroid.injected.signing.key.password="$RIPRAPTOR_KEY_PASSWORD"
ls -l app/build/outputs/bundle/release/*.aab app/build/outputs/apk/release/*.apk

#!/usr/bin/env bash
# Publish the built RN APK as the canonical ZerotheBot.apk + write the self-update manifest.
# Run after build.sh: bash publish.sh
set -e
cd "$(dirname "$0")"
RELEASE_BASE_URL="${RELEASE_BASE_URL:-https://8888-agquljzsz7k42vgoenj7qr6fim.instabox.tech}"
RELEASE_BASE_URL="${RELEASE_BASE_URL%/}"
APK=android/app/build/outputs/apk/release/app-release.apk
BT=/data/home/android-sdk/build-tools/34.0.0
BADGE=$("$BT/aapt" dump badging "$APK" 2>/dev/null | grep '^package:' | head -1)
VNAME=$(echo "$BADGE" | sed -E "s/.*versionName='([^']+)'.*/\1/")
VCODE=$(echo "$BADGE" | sed -E "s/.*versionCode='([0-9]+)'.*/\1/")
SHA=$(sha256sum "$APK" | cut -d' ' -f1)
[ -n "$VNAME" ] || { echo "could not read version from APK"; exit 1; }

cp -f "$APK" /tmp/apkserve/ZerotheBot.apk
cp -f "$APK" /data/home/zerothebot/dist/ZerotheBot-Android-"$VNAME".apk
# Keep the authenticated backend download route in lockstep with the public
# range-capable release server. Older versions only refreshed /tmp/apkserve,
# so /api/apk could silently return a stale build.
cp -f "$APK" /data/home/ZerotheBot.apk
rm -f /data/home/zerothebot/dist/ZerotheBot-Android-1.6.0.apk /data/home/zerothebot/dist/ZerotheBot-react-native-1.0.0.apk /tmp/apkserve/ZerotheBot-rn.apk

# The default InstaBox file server does not advertise or honour HTTP ranges,
# which makes an 80 MB mobile download restart when the connection blips.
# Replace it with our bounded, range-capable publisher on the dedicated APK
# port. Keep the process detached so a backend restart cannot kill the download.
pkill -f 'python3 -m http.server 8888' 2>/dev/null || true
if ! pgrep -f 'rn-app/apk_server.py.*--port 8888' >/dev/null 2>&1; then
  setsid nohup python3 "$PWD/apk_server.py" --directory /tmp/apkserve --port 8888 \
    >/tmp/apkserve.log 2>&1 < /dev/null &
  sleep 1
fi

python3 - "$VNAME" "$VCODE" "$SHA" "$RELEASE_BASE_URL" "$(stat -c '%s' "$APK")" <<'PY'
import json, sys
vname, vcode, sha, base, size = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4].rstrip('/'), int(sys.argv[5])
m = {"code": vcode, "version": vname, "apk": base + "/ZerotheBot.apk",
     "sha256": sha, "size": size, "notes": ""}
for path, payload in (("/tmp/apkserve/update.json", m), ("/tmp/apkserve/release.json", {"version": vname, "code": vcode, "sha256": sha, "size": size, "published_at": __import__('time').time()})):
    tmp = path + ".tmp"
    open(tmp, "w").write(json.dumps(payload, separators=(",", ":")))
    __import__('os').replace(tmp, path)
print("manifest:", json.dumps(m))
PY

# Upload to a GitHub Release and point update.json at the fast CDN link.
# Non-fatal: if gh upload is unavailable the manifest keeps pointing here.
if [ -f "$PWD/release_github.sh" ]; then
  bash "$PWD/release_github.sh" || echo "WARN: GitHub release upload failed (non-fatal)"
fi

# Probe only the first KiB; a full 80 MB health check made every publish wait
# for the slowest tunnel and could be mistaken for a failed release.
curl -sS -r 0-1023 -o /dev/null -w 'apk range -> http %{http_code}  %{size_download} bytes\n' "$RELEASE_BASE_URL/ZerotheBot.apk"
curl -sS -o /dev/null -w 'update.json -> http %{http_code}\n' "$RELEASE_BASE_URL/update.json"
echo "published $VNAME (code $VCODE) sha=$SHA"

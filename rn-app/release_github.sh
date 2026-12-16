#!/usr/bin/env bash
# Upload the freshly published APK to a GitHub Release and point update.json at it.
#
# Why: the VM's file server sits behind the slow port tunnel (~20 KB/s here).
# A GitHub Release asset is served from GitHub's CDN over HTTPS — phones and
# PCs download the 80 MB APK in seconds instead of an hour. publish.sh calls
# this automatically after writing the manifest; failures are non-fatal
# (the manifest keeps pointing at this server).
#
# Token: a fine-grained PAT stored in the VM secret store under
# "github:releases" (provisioned once by the main agent from the PC's git
# credential). Needs Contents: write on nyashadzashetinotendandiripo-dot/zerothe-ai
# (public repo, so release assets are publicly downloadable). Never printed.
set -uo pipefail
cd "$(dirname "$0")"
REPO="nyashadzashetinotendandiripo-dot/zerothe-ai"
APK=/tmp/apkserve/ZerotheBot.apk
RELJSON=/tmp/apkserve/release.json
[ -f "$APK" ] && [ -f "$RELJSON" ] || { echo "release_github: no published APK/manifest yet, skipping"; exit 0; }

VER=$(python3 -c "import json;print(json.load(open('$RELJSON'))['version'])")
[ -n "$VER" ] || { echo "release_github: cannot read version, skipping"; exit 0; }
TAG="v$VER"
ASSET="ZerotheBot-$VER.apk"

TOK=$(cd /data/home/zerothebot && .venv/bin/python -c "from core.secrets import get_secret; print(get_secret('github:releases') or '')" 2>/dev/null || true)
[ -n "$TOK" ] || { echo "release_github: no github:releases secret on VM, skipping"; exit 0; }

API="https://api.github.com/repos/$REPO"
AUTH=(-H "Authorization: Bearer $TOK" -H "Accept: application/vnd.github+json" -H "X-GitHub-Api-Version: 2022-11-28")

code=$(curl -s -o /tmp/gh-release.json -w "%{http_code}" -m 60 "${AUTH[@]}" "$API/releases/tags/$TAG")
if [ "$code" = "200" ]; then
  RID=$(python3 -c "import json;print(json.load(open('/tmp/gh-release.json'))['id'])")
  echo "release_github: reusing existing release $TAG (id $RID)"
else
  curl -s -m 60 "${AUTH[@]}" -X POST "$API/releases" -d "{\"tag_name\":\"$TAG\",\"name\":\"ZerotheBot $VER\",\"draft\":false,\"prerelease\":false}" -o /tmp/gh-release.json
  RID=$(python3 -c "import json;print(json.load(open('/tmp/gh-release.json')).get('id') or '')" 2>/dev/null || true)
  [ -n "$RID" ] || { echo "release_github: release create failed:"; head -c 300 /tmp/gh-release.json; echo; exit 1; }
  echo "release_github: created release $TAG (id $RID)"
fi

# Replace a same-name asset from an earlier publish of this version.
EXIST=$(curl -s -m 60 "${AUTH[@]}" "$API/releases/$RID/assets" | python3 -c "import json,sys
for a in json.load(sys.stdin):
    if a.get('name') == '$ASSET': print(a['id'])
" 2>/dev/null || true)
if [ -n "$EXIST" ]; then
  curl -s -m 60 "${AUTH[@]}" -X DELETE "$API/releases/assets/$EXIST" -o /dev/null
  echo "release_github: deleted previous asset $EXIST"
fi

UP=$(curl -s -m 1800 --retry 3 --retry-delay 15 "${AUTH[@]}" -H "Content-Type: application/octet-stream" \
  -X POST "https://uploads.github.com/repos/$REPO/releases/$RID/assets?name=$ASSET" \
  --data-binary "@$APK")
URL=$(echo "$UP" | python3 -c "import json,sys;print(json.load(sys.stdin).get('browser_download_url') or '')" 2>/dev/null || true)
[ -n "$URL" ] || { echo "release_github: asset upload failed:"; echo "$UP" | head -c 300; echo; exit 1; }
echo "release_github: uploaded $ASSET -> $URL"

# Point the self-update manifest at the fast CDN link (atomic rewrite).
python3 - "$URL" <<'PY'
import json, os, sys
url = sys.argv[1]
path = "/tmp/apkserve/update.json"
m = json.load(open(path))
m["apk"] = url
tmp = path + ".tmp"
open(tmp, "w").write(json.dumps(m, separators=(",", ":")))
os.replace(tmp, path)
print("release_github: update.json apk ->", url)
PY

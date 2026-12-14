// Self-update, two layers:
//  1. OTA (expo-updates): a new JS bundle is downloaded and the app reloads into
//     it immediately — no APK, no "open it twice".
//  2. APK fallback: the server also publishes update.json next to the APK, for
//     changes that need new native code. The banner hands it to Android's
//     installer.
import { Linking, NativeModules, Platform } from 'react-native';
import Constants from 'expo-constants';
import { APP_CODE, APP_VERSION } from './build';
import { note } from './diag';

export { APP_CODE, APP_VERSION };

const DEFAULT_UPD_URL = 'https://8888-agquljzsz7k42vgoenj7qr6fim.instabox.tech/update.json';

// Keep the endpoint build-configurable. InstaBox tunnels can be recreated, so
// a hard-coded URL made older APKs permanently poll a dead release host.
function manifestUrl() {
  try {
    const extra = (Constants && Constants.expoConfig && Constants.expoConfig.extra) || {};
    const configured = extra.updateManifestUrl || extra.releaseManifestUrl;
    if (configured && /^https:\/\/[a-z0-9.-]+(?::\d+)?(?:\/|$)/i.test(String(configured))) {
      return String(configured).replace(/\?[^#]*$/, '').replace(/\/$/, '') + '/update.json';
    }
  } catch (e) { /* use the baked-in release endpoint */ }
  return DEFAULT_UPD_URL;
}

const MIN_APK_BYTES = 1024 * 1024;

function sleep(ms) { return new Promise((resolve) => setTimeout(resolve, ms)); }

async function fetchWithTimeout(url, options, timeoutMs = 12000) {
  const request = fetch(url, options);
  return Promise.race([
    request,
    new Promise((_, reject) => setTimeout(() => reject(new Error('update check timed out')), timeoutMs)),
  ]);
}

let Updates = null;
try { Updates = require('expo-updates'); } catch (e) { /* Expo Go / web */ }

// Pull the published JS bundle and restart into it. Returns 'updated',
// 'none' or 'error'. Safe to call on every launch: expo-updates only downloads
// when the server has a newer bundle for this runtime version.
export async function applyOta(onNote) {
  if (!Updates) return 'none';
  try {
    if (!Updates.isEnabled) return 'none';
    const chk = await Updates.checkForUpdateAsync();
    if (!chk || !chk.isAvailable) return 'none';
    if (onNote) onNote('Downloading the new version…');
    const dl = await Updates.fetchUpdateAsync();
    if (dl && dl.isNew) {
      if (onNote) onNote('Restarting with the new version…');
      setTimeout(() => { Updates.reloadAsync().catch(() => {}); }, 350);
      return 'updated';
    }
  } catch (e) {
    // An OTA that silently fails leaves the phone on old code forever; report it.
    note('ota', e, 'applyOta');
    return 'error';
  }
  return 'none';
}

export async function checkUpdate() {
  try {
    // Bypass intermediary/device caches so a just-published APK becomes visible.
    const r = await fetchWithTimeout(manifestUrl() + '?check=' + Date.now(), {
      headers: { Accept: 'application/json', 'Cache-Control': 'no-cache', Pragma: 'no-cache' },
    }, 12000);
    if (!r.ok) return null;
    const d = await r.json();
    const code = Number(d && d.code || 0);
    const apk = String(d && d.apk || '');
    if (!Number.isSafeInteger(code) || code <= APP_CODE || !apk) return null;
    // Keep this compatible with Hermes builds where URL may not be polyfilled.
    if (!/^https:\/\/[a-z0-9.-]+(?::\d+)?(?:\/|$)/i.test(apk)) return null;
    const size = Number(d && d.size || 0);
    if (size && (!Number.isSafeInteger(size) || size < MIN_APK_BYTES)) return null;
    return { ...d, code, apk, size: size || 0, manifestUrl: manifestUrl() };
  } catch (e) { return null; }
}

export async function installUpdate(u, onProgress) {
  if (!u || !u.apk) throw new Error('The update manifest did not include an APK download.');
  if (Platform.OS !== 'android') {
    await Linking.openURL(u.apk);
    return 'download';
  }
  const installer = NativeModules.ZerotheBotAccessibility;
  if (!installer || typeof installer.installApk !== 'function') {
    throw new Error('The Android installer is unavailable in this app build. Install the latest ZerotheBot APK first.');
  }
  const fs = require('expo-file-system/legacy');
  const dir = fs.cacheDirectory || fs.documentDirectory;
  if (!dir) throw new Error('Android did not provide space to download the update.');
  const code = Number(u.code || 0);
  const suffix = code > 0 ? String(code) : String(u.version || 'latest').replace(/[^A-Za-z0-9.-]/g, '_');
  const destination = dir + 'ZerotheBot-update-' + suffix + '.apk';
  const partial = destination + '.part';
  const resumeFile = partial + '.resume.json';

  const expectedSize = Number(u.size || 0);
  let info = await fs.getInfoAsync(destination);
  // Do not trust a truncated/HTML file left by a previous attempt. A release
  // manifest's size lets us distinguish a complete APK from a stale cache.
  const destinationComplete = info.exists && Number(info.size || 0) >= MIN_APK_BYTES
    && (!expectedSize || Number(info.size || 0) === expectedSize);
  if (!destinationComplete) {
    if (info.exists) {
      try { await fs.deleteAsync(destination, { idempotent: true }); } catch (e) { /* retry below */ }
    }
    let saved = null;
    try { saved = JSON.parse(await fs.readAsStringAsync(resumeFile)); } catch (e) { /* first attempt */ }
    const partialInfo = await fs.getInfoAsync(partial);
    // Resume data is only valid when the corresponding partial file still
    // exists. Passing orphaned metadata makes Android request an invalid range
    // (416), which previously left the update stuck on every retry.
    if (!partialInfo.exists || Number(partialInfo.size || 0) <= 0 || !saved || !saved.resumeData) {
      try { await fs.deleteAsync(partial, { idempotent: true }); } catch (e) { /* ignore */ }
      try { await fs.deleteAsync(resumeFile, { idempotent: true }); } catch (e) { /* ignore */ }
      saved = null;
    }
    const options = { headers: { Accept: 'application/vnd.android.package-archive', 'Cache-Control': 'no-cache' } };
    const progress = (p) => {
      const total = Number(p.totalBytesExpectedToWrite || 0);
      const written = Number(p.totalBytesWritten || 0);
      if (onProgress) onProgress({ phase: 'downloading', written, total, percent: total > 0 ? Math.min(100, Math.floor(written * 100 / total)) : null });
    };
    let result;
    let lastError;
    // Retry transient tunnel/mobile-network failures without deleting a valid
    // native resume state. This makes a slow or briefly interrupted transfer
    // recover from the same tap instead of looking permanently stuck.
    for (let attempt = 0; attempt < 3; attempt += 1) {
      const task = fs.createDownloadResumable(u.apk, partial, options, progress, saved && saved.resumeData);
      try {
        result = await task.downloadAsync();
        break;
      } catch (e) {
        lastError = e;
        const message = String((e && e.message) || e || '').toLowerCase();
        try {
          const paused = await task.pauseAsync();
          if (paused && paused.resumeData) {
            saved = paused;
            await fs.writeAsStringAsync(resumeFile, JSON.stringify(paused));
          }
        } catch (ignored) { /* the native task may already be closed */ }
        // A stale range cannot be repaired by retrying the same task. Start a
        // clean request once, then allow the normal resumable retries.
        if (message.includes('416') || message.includes('range not satisfiable')) {
          try { await fs.deleteAsync(partial, { idempotent: true }); } catch (ignored) { }
          try { await fs.deleteAsync(resumeFile, { idempotent: true }); } catch (ignored) { }
          saved = null;
        }
        if (attempt < 2) await sleep(1000 * (attempt + 1));
      }
    }
    if (!result) {
      throw new Error('The update download paused before completion. Tap update again to resume it. ' + (lastError && lastError.message ? lastError.message : ''));
    }
    const downloaded = await fs.getInfoAsync(partial);
    const contentType = String((result && result.headers && (result.headers['content-type'] || result.headers['Content-Type'])) || '').toLowerCase();
    if (!result || Number(result.status || 0) < 200 || Number(result.status || 0) >= 300
        || !downloaded.exists || Number(downloaded.size || 0) < MIN_APK_BYTES
        || (expectedSize && Number(downloaded.size || 0) !== expectedSize)
        || contentType.includes('text/html')) {
      try { await fs.deleteAsync(partial, { idempotent: true }); } catch (e) { /* ignored */ }
      try { await fs.deleteAsync(resumeFile, { idempotent: true }); } catch (e) { /* ignored */ }
      throw new Error('The update server returned an incomplete APK. Please try again later.');
    }
    try { await fs.deleteAsync(destination, { idempotent: true }); } catch (e) { /* first download */ }
    await fs.moveAsync({ from: partial, to: destination });
    try { await fs.deleteAsync(resumeFile, { idempotent: true }); } catch (e) { /* ignore */ }
  }

  info = await fs.getInfoAsync(destination);
  if (!info.exists || Number(info.size || 0) < MIN_APK_BYTES || (expectedSize && Number(info.size || 0) !== expectedSize)) {
    throw new Error('The downloaded APK is incomplete. Tap the update to download it again.');
  }
  if (onProgress) onProgress({ phase: 'downloaded', written: info.size, total: info.size, percent: 100 });

  if (!(await installer.canRequestPackageInstalls())) return 'permission_required';
  const contentUri = await fs.getContentUriAsync(destination);
  await installer.installApk(contentUri);
  return 'installer_opened';
}

export async function openInstallPermissionSettings() {
  const installer = NativeModules.ZerotheBotAccessibility;
  if (!installer || typeof installer.openInstallPermissionSettings !== 'function') {
    throw new Error('Android installation settings are unavailable in this app build.');
  }
  await installer.openInstallPermissionSettings();
}

// Everything expo-updates knows about this install. When the phone is stuck on
// old code, this is the difference between "OTA is off", "the runtime version
// does not match" and "the update server was never asked".
export function otaStatus() {
  if (!Updates) return { enabled: false, reason: 'expo-updates not loaded' };
  try {
    return {
      enabled: !!Updates.isEnabled,
      runtimeVersion: String(Updates.runtimeVersion || ''),
      channel: String(Updates.channel || ''),
      checkAutomatically: String(Updates.checkAutomatically || ''),
      updateId: String(Updates.updateId || ''),
      createdAt: Updates.createdAt ? new Date(Updates.createdAt).toISOString().slice(0, 19).replace('T', ' ') : '',
      embedded: String(Updates.manifest?.id || ''),
      reason: Updates.isEnabled ? '' : (Updates.isEmbeddedLaunch ? 'running the embedded bundle' : 'disabled'),
    };
  } catch (e) {
    return { enabled: false, reason: String((e && e.message) || e) };
  }
}

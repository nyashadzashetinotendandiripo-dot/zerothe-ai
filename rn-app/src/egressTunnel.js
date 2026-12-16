// JS bridge to the built-in phone tunnel (native-android/EgressModule.kt).
// The tunnel service keeps one outbound WebSocket to the server gateway;
// Bots then exit via this phone's own internet connection automatically.
import { NativeModules, PermissionsAndroid, Platform } from 'react-native';
import { conf } from './session';

const mod = () => NativeModules.ZerotheBotEgress || null;

export function egressAvailable() {
  return !!mod();
}

export async function egressStart() {
  const m = mod();
  if (!m) return { ok: false, error: 'Tunnel module is not in this APK build yet — update the app.' };
  try {
    if (Platform.OS === 'android' && Platform.Version >= 33) {
      try { await PermissionsAndroid.request(PermissionsAndroid.PERMISSIONS.POST_NOTIFICATIONS); } catch (e) { /* optional */ }
    }
    const { base, token } = conf();
    if (!base || !token) return { ok: false, error: 'Sign in first, then turn on the home connection.' };
    await m.start(base, token);
    return { ok: true };
  } catch (e) {
    return { ok: false, error: String((e && e.message) || e) };
  }
}

export async function egressStop() {
  const m = mod();
  if (!m) return { ok: false, error: 'Tunnel module unavailable.' };
  try { await m.stop(); return { ok: true }; } catch (e) { return { ok: false, error: String((e && e.message) || e) }; }
}

export async function egressStatus() {
  const m = mod();
  if (!m) return { running: false, connected: false, on: false, available: false };
  try {
    const s = await m.status();
    return { running: !!s.running, connected: !!s.connected, on: !!s.on, available: true };
  } catch (e) {
    return { running: false, connected: false, on: false, available: true };
  }
}

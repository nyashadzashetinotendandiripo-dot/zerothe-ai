// Home Connection — one-tap phone tunnel.
//
// Turn ON: the app's built-in service keeps an outbound connection to the
// server and every Bot browser exits through THIS phone's internet
// (residential/mobile IP), so LinkedIn/WhatsApp/banking logins are never
// made from the cloud server's datacenter IP. No PC, no second app, no
// codes to type. Turn OFF (or phone offline): Bots keep working on the
// always-on cloud for everything else; only logged-in browser sites wait.
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Switch, Text, TextInput, View } from 'react-native';
import { api } from './session';
import { C } from './theme';
import { WebTopBar } from './WebUI';
import { egressAvailable, egressStart, egressStatus, egressStop } from './egressTunnel';

const S = StyleSheet.create({
  screen: { flex: 1, backgroundColor: C.bg },
  card: { backgroundColor: C.card, borderColor: C.line, borderWidth: 1, borderRadius: C.radiusL, padding: 14, marginHorizontal: 14, marginBottom: 10 },
  muted: { color: C.muted, fontSize: 13 },
  gName: { color: C.text, fontSize: 15, fontWeight: '700' },
  gSub: { color: C.muted, fontSize: 12.5, marginTop: 1 },
  input: { backgroundColor: C.panel, borderRadius: 14, color: C.text, paddingHorizontal: 14, paddingVertical: 11, fontSize: 15 },
  chip: { flexDirection: 'row', alignItems: 'center', gap: 6, paddingHorizontal: 10, paddingVertical: 7, borderWidth: 1, borderColor: C.line, borderRadius: 999, backgroundColor: C.bg, marginBottom: 6 },
  chipT: { color: C.muted, fontSize: 12, fontWeight: '600' },
});

export function HomeConnectionView({ bots, conn, account, onAvatar }) {
  const [on, setOn] = useState(false);
  const [native, setNative] = useState({ running: false, connected: false, available: true });
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState('');
  const [msg, setMsg] = useState('');
  const [showAdv, setShowAdv] = useState(false);
  const [botId, setBotId] = useState('');
  const [proxyText, setProxyText] = useState('');
  const [proxyResult, setProxyResult] = useState(null);
  const mounted = useRef(true);

  const botList = (bots || []).filter((b) => !b.archived);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => { if (!botId && botList.length) setBotId(botList[0].id); }, [botList.length]);

  const refresh = useCallback(async () => {
    try {
      const n = await egressStatus();
      if (!mounted.current) return;
      setNative(n);
      setOn(!!(n.on || n.running));
    } catch (e) { /* module missing in this build */ }
    try {
      const st = await api('/api/egress/status');
      if (mounted.current) setStatus(st);
    } catch (e) { /* offline etc. */ }
  }, []);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 6000);
    return () => clearInterval(t);
  }, [refresh]);

  useEffect(() => {
    if (!botId || !showAdv) return;
    api('/api/bots/' + encodeURIComponent(botId)).then((b) => { if (b && b.net_proxy !== undefined) setProxyText(b.net_proxy || ''); }).catch(() => {});
    setProxyResult(null);
  }, [botId, showAdv]);

  const toggle = async (next) => {
    setBusy('toggle'); setMsg('');
    if (next) {
      const r = await egressStart();
      if (!r.ok) setMsg(r.error || 'Could not turn on. Please try again.');
    } else {
      await egressStop();
    }
    setBusy('');
    setTimeout(refresh, 800);
  };

  const saveProxy = async () => {
    if (!botId) return;
    setBusy('save'); setMsg('');
    try {
      await api('/api/bots/' + encodeURIComponent(botId), { method: 'PUT', body: JSON.stringify({ net_proxy: proxyText.trim() }) });
      setMsg('Saved. New browser sessions for this Bot use that connection (it overrides the phone tunnel for this Bot).');
    } catch (e) { setMsg('Could not save: ' + String(e.message || e)); }
    setBusy('');
  };

  const testProxy = async () => {
    if (!botId) return;
    setBusy('test'); setMsg('');
    try {
      const r = await api('/api/bots/' + encodeURIComponent(botId) + '/network/test-proxy', { method: 'POST', body: JSON.stringify(proxyText.trim() ? { proxy: proxyText.trim() } : {}) });
      setProxyResult(r);
    } catch (e) { setProxyResult({ classification: 'error', detail: String(e.message || e) }); }
    setBusy('');
  };

  const live = !!(status && status.live);
  const klass = status ? String(status.classification || '') : '';
  const klassColor = (klass === 'residential' || klass === 'mobile') ? C.ok : (klass === 'hosting' || klass === 'error') ? C.bad : C.warn;

  return (
    <View style={S.screen}>
      <WebTopBar title="Home connection" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <ScrollView contentContainerStyle={{ padding: 16, paddingBottom: 40, gap: 10 }} showsVerticalScrollIndicator={false}>
        <Text style={S.muted}>Sites like LinkedIn flag logins from cloud/server IPs. Turn this on and your Bots' browsers exit through <Text style={{ color: C.text, fontWeight: '700' }}>this phone's own internet</Text> — LinkedIn simply sees you at home. One tap, no computer, no second app, nothing to type. You can keep using your phone normally; nothing takes over your screen.</Text>

        <View style={S.card}>
          <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
            <View style={{ flex: 1 }}>
              <Text style={S.gName}>Use this phone's internet for my Bots</Text>
              <Text style={S.gSub}>{!native.available ? 'Not in this APK build yet — update the app.' : busy === 'toggle' ? 'Working…' : on ? 'On — keep this phone online when Bots use signed-in sites.' : 'Off — Bots browse from the cloud; signed-in sites stay blocked.'}</Text>
            </View>
            <Switch value={on} disabled={!native.available || busy === 'toggle'} onValueChange={toggle} trackColor={{ false: C.line, true: C.primary }} />
          </View>
          {!!msg && <Text style={[S.gSub, { marginTop: 8 }]}>{msg}</Text>}
        </View>

        <View style={S.card}>
          <Text style={S.gName}>Your Bots currently exit via</Text>
          {status ? (
            <View style={{ marginTop: 6, gap: 2 }}>
              <Text style={[S.gName, { color: klassColor }]}>{live ? status.label || 'Connected' : 'Cloud server (home line offline)'}</Text>
              {!!status.ip && <Text style={S.gSub}>{status.ip} · {status.city || ''}{status.country ? ', ' + status.country : ''} · {status.isp || ''}</Text>}
              <Text style={S.gSub}>{live ? (klass === 'residential' || klass === 'mobile' ? '✓ Signed-in sites (LinkedIn, WhatsApp…) are allowed.' : 'Waiting for the exit check…') : '✓ Everything else keeps running on the always-on cloud. Signed-in browser tasks wait safely until this phone reconnects — nothing is attempted from the datacenter IP.'}</Text>
            </View>
          ) : <Text style={[S.muted, { marginTop: 4 }]}>Checking…</Text>}
          <Pressable onPress={refresh} style={[S.chip, { alignSelf: 'flex-start', marginTop: 10 }]}><Text style={S.chipT}>Refresh status</Text></Pressable>
          <Text style={[S.gSub, { marginTop: 4 }]}>Tip: some phone brands kill background apps to save battery. If the line keeps dropping, allow ZerotheBot to run in the background (Battery settings → Unrestricted) — the status above will show it recover.</Text>
        </View>

        <View style={S.card}>
          <Text style={S.gName}>If a site still refuses the connection</Text>
          <Text style={[S.muted, { marginTop: 6 }]}>1) The Bot stops, screenshots the refusal, and locks itself out — it never argues with the site.{'\n'}2) You clear the check yourself via <Text style={{ color: C.text, fontWeight: '700' }}>Take control</Text> (solve CAPTCHA / confirm identity).{'\n'}3) Still refused? Toggle this phone between Wi-Fi and mobile data (fresh IP), wait for "Connected" above, then continue.{'\n'}4) For posting/messaging, the official API rail (LinkedIn/Facebook token) needs no browser IP at all.</Text>
        </View>

        <Pressable onPress={() => setShowAdv(!showAdv)} style={[S.chip, { alignSelf: 'flex-start' }]}>
          <Text style={S.chipT}>{showAdv ? 'Hide advanced proxy' : 'Advanced: my own proxy instead'}</Text>
        </Pressable>

        {showAdv && (
          <View style={S.card}>
            <Text style={S.gName}>This Bot's own proxy (overrides the phone tunnel)</Text>
            <Text style={[S.muted, { marginTop: 6 }]}>Only needed if you rent/run your own SOCKS5 proxy (e.g. an always-on home device). Normal users: leave this empty and use the toggle above.</Text>
            {!!botList.length && <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginTop: 8 }}>
              {botList.slice(0, 8).map((b) => <Pressable key={b.id} onPress={() => setBotId(b.id)} style={[S.chip, botId === b.id && { backgroundColor: C.solid }]}><Text style={[S.chipT, botId === b.id && { color: C.onSolid }]}>{b.name}</Text></Pressable>)}
            </View>}
            <TextInput value={proxyText} onChangeText={setProxyText} placeholder="socks5://home:YOUR_SECRET@100.x.x.x:1080" placeholderTextColor={C.muted} autoCapitalize="none" autoCorrect={false} style={[S.input, { marginTop: 8 }]} />
            {proxyResult && <Text style={[S.gSub, { marginTop: 8 }]}>{proxyResult.classification === 'error' ? ('Test failed: ' + (proxyResult.detail || '')) : ((proxyResult.ip || '') + ' · ' + (proxyResult.city || '') + (proxyResult.country ? ', ' + proxyResult.country : '') + ' · ' + (proxyResult.isp || '') + ' · ' + (proxyResult.classification || ''))}</Text>}
            <View style={{ flexDirection: 'row', gap: 8, marginTop: 10 }}>
              <Pressable onPress={saveProxy} disabled={!botId || busy === 'save'} style={[S.chip, { backgroundColor: C.solid }]}><Text style={[S.chipT, { color: C.onSolid }]}>{busy === 'save' ? 'Saving…' : 'Save for this Bot'}</Text></Pressable>
              <Pressable onPress={testProxy} disabled={!botId || busy === 'test'} style={S.chip}><Text style={S.chipT}>{busy === 'test' ? 'Testing…' : 'Test connection'}</Text></Pressable>
            </View>
          </View>
        )}
      </ScrollView>
    </View>
  );
}

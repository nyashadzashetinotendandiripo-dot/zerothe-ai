import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Alert, FlatList, Modal, Pressable, ScrollView, Text, TextInput, View, Share, Linking } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { api, conf } from './session';
import { C } from './theme';
import { Icon } from './uikit';
import * as DocumentPicker from 'expo-document-picker';
import * as FileSystem from 'expo-file-system/legacy';

const s0 = {
  screen: { flex: 1, backgroundColor: C.bg },
  body: { flex: 1 },
  pad: { padding: 14, gap: 10, paddingBottom: 40 },
  hdr: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingHorizontal: 14, paddingTop: 14, paddingBottom: 10, borderBottomWidth: 1, borderColor: C.line },
  hbtn: { width: 40, height: 40, borderRadius: 20, backgroundColor: C.panel2, borderWidth: 1, borderColor: C.line, alignItems: 'center', justifyContent: 'center' },
  title: { color: C.text, fontSize: 19, fontWeight: '900', letterSpacing: -.3 },
  sub: { color: C.muted, fontSize: 12, marginTop: 1 },
  card: { backgroundColor: C.panel, borderWidth: 1, borderColor: C.line, borderRadius: 16, padding: 13, gap: 4 },
  statCard: { flex: 1, backgroundColor: C.panel, borderWidth: 1, borderColor: C.line, borderRadius: 16, padding: 12, gap: 2 },
  statNum: { color: C.text, fontSize: 21, fontWeight: '900' },
  statLbl: { color: C.muted, fontSize: 11, fontWeight: '700', textTransform: 'uppercase', letterSpacing: .6 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, backgroundColor: C.panel, borderWidth: 1, borderColor: C.line, borderRadius: 16, padding: 13 },
  rowIc: { width: 38, height: 38, borderRadius: 12, backgroundColor: C.panel2, borderWidth: 1, borderColor: C.line, alignItems: 'center', justifyContent: 'center' },
  rowL: { color: C.text, fontSize: 14.5, fontWeight: '700' },
  rowS: { color: C.muted, fontSize: 12, marginTop: 1 },
  pill: { backgroundColor: C.panel2, borderWidth: 1, borderColor: C.line, borderRadius: 999, paddingHorizontal: 9, paddingVertical: 4 },
  chip: { color: C.muted, fontSize: 11, fontWeight: '800', textTransform: 'uppercase', letterSpacing: .8 },
  group: { color: C.muted, fontSize: 11.5, fontWeight: '800', letterSpacing: 1.2, marginTop: 8, marginBottom: 2 },
  btn: { backgroundColor: C.panel2, borderWidth: 1, borderColor: C.line, borderRadius: 999, paddingHorizontal: 12, paddingVertical: 7 },
  btnT: { color: C.text, fontSize: 12.5, fontWeight: '800' },
  input: { backgroundColor: C.panel2, color: C.text, borderWidth: 1, borderColor: C.line, borderRadius: 12, paddingHorizontal: 12, paddingVertical: 10, fontSize: 13 },
  ok: { color: C.ok }, warn: { color: C.warn }, bad: { color: C.bad },
  barBg: { height: 9, borderRadius: 5, backgroundColor: C.panel2, overflow: 'hidden' },
  barFill: { height: 9, borderRadius: 5, backgroundColor: C.ok },
  chevS: { color: C.muted, fontSize: 12, fontWeight: '700' },
};

export function TopBar({ title, subtitle, onMenu, right }) {
  const ins = useSafeAreaInsets();
  return (
    <View style={[s0.hdr, { paddingTop: 14 + ins.top }]}>
      <Pressable onPress={onMenu} hitSlop={8}>
        <View style={s0.hbtn}><Icon name="more" size={18} color={C.text} /></View>
      </Pressable>
      <View style={{ flex: 1 }}>
        <Text style={s0.title}>{title}</Text>
        {subtitle ? <Text style={s0.sub} numberOfLines={1}>{subtitle}</Text> : null}
      </View>
      {right || null}
    </View>
  );
}

function Card({ children, style }) {
  return <View style={[s0.card, style]}>{children}</View>;
}

// ---------------------------------------------------------------- workspace 1: dashboard
export function DashboardScreen({ onMenu, bots, approvals, working }) {
  const [d, setD] = useState(null);
  const load = useCallback(async () => {
    try {
      const [u, st] = await Promise.all([api('/api/usage'), api('/api/status').catch(() => null)]);
      setD({ u, st });
    } catch (e) { setD({ err: String(e.message || e) }); }
  }, []);
  useEffect(() => { load(); }, [load, bots, approvals]);
  const u = d && d.u || {};
  const cost = u.cost || {};
  const pct = u.limit > 0 ? Math.min(100, Math.round((cost.total || 0) / u.limit * 100)) : null;
  return (
    <View style={s0.screen}>
      <TopBar title="Dashboard" subtitle="your command tower" onMenu={onMenu} />
      <FlatList
        data={[0]}
        keyExtractor={() => 'd'}
        contentContainerStyle={s0.pad}
        renderItem={() => (
          <View style={{ gap: 12 }}>
            <View style={{ flexDirection: 'row', gap: 10 }}>
              <View style={s0.statCard}><Text style={[s0.statNum, { color: C.text }]}>{bots.length}</Text><Text style={s0.statLbl}>Bots</Text></View>
              <View style={s0.statCard}><Text style={[s0.statNum, { color: working ? C.ok : C.text }]}>{working}</Text><Text style={s0.statLbl}>Working now</Text></View>
            </View>
            <View style={{ flexDirection: 'row', gap: 10 }}>
              <View style={s0.statCard}><Text style={[s0.statNum, { color: approvals.length ? C.warn : C.text }]}>{approvals.length}</Text><Text style={s0.statLbl}>Waiting for you</Text></View>
              <View style={s0.statCard}><Text style={[s0.statNum, { color: C.text }]}>{"$" + (cost.today || 0).toFixed(2)}</Text><Text style={s0.statLbl}>Spent today</Text></View>
            </View>
            {pct !== null && (
              <Card>
                <Text style={s0.chip}>Token budget</Text>
                <View style={{ height: 8 }} />
                <View style={s0.barBg}><View style={[s0.barFill, { width: pct + '%', backgroundColor: pct > 80 ? C.warn : C.ok }]} /></View>
                <Text style={s0.rowS}>{pct}% of this period's cap · {(cost.currency || '$') + (cost.total || 0).toFixed(2)} used</Text>
              </Card>
            )}
            <Card>
              <Text style={s0.chip}>Tokens</Text>
              <Text style={s0.rowS}>in {fmtN(u.input_tokens)} · out {fmtN(u.output_tokens)} · {(cost.currency || '$') + (cost.total || 0).toFixed(2)} total</Text>
              {(cost.per_bot && Object.keys(cost.per_bot).length) ? (
                Object.entries(cost.per_bot).slice(0, 6).map(([k, v]) => (
                  <View key={k} style={{ flexDirection: 'row', gap: 8 }}>
                    <Text style={[s0.rowS, { flex: 1 }]} numberOfLines={1}>{shortBot(k, bots)}</Text>
                    <Text style={[s0.rowS, { color: C.text }]}>{(cost.currency || '$') + Number(v).toFixed(2)}</Text>
                  </View>
                ))
              ) : null}
            </Card>
            <Card>
              <Text style={s0.chip}>Server</Text>
              <Text style={s0.rowS}>
                {d && d.st ? ('computer: ' + (d.st.computer ? 'ready' : 'off') + ' · engine v' + (d.st.version || '')) : 'loading…'}
              </Text>
            </Card>
            {!d && <ActivityIndicator color={C.ok} />}
            {!!d && d.err ? <Text style={s0.bad}>Could not load: {d.err}</Text> : null}
          </View>
        )}
      />
    </View>
  );
}

function fmtN(n) {
  const x = Number(n) || 0;
  if (x > 1e6) return (x / 1e6).toFixed(1) + 'M';
  if (x > 1e3) return (x / 1e3).toFixed(1) + 'k';
  return String(x);
}
function shortBot(id, bots) {
  const b = bots.find((x) => x.id === id);
  return b ? (b.emoji || '🤖') + ' ' + b.name : (id || '').slice(0, 10);
}

// ---------------------------------------------------------------- workspace 4: marketplace
export function MarketplaceScreen({ onMenu, onRefresh, onHired }) {
  const [rows, setRows] = useState(null);
  const [community, setCommunity] = useState([]);
  const [mine, setMine] = useState([]);
  const [q, setQ] = useState('');
  const [busyId, setBusyId] = useState('');
  const [msg, setMsg] = useState('');
  const [detail, setDetail] = useState(null);
  const load = () => {
    api('/api/templates').then((r) => setRows(r || [])).catch((e) => setRows([]));
    api('/api/templates/community').then((r) => { setCommunity((r && r.community) || []); setMine((r && r.mine) || []); }).catch(() => {});
  };
  useEffect(() => { load(); }, []);
  const add = async (t) => {
    setBusyId(t.id); setMsg('');
    try {
      const b = await api('/api/bots/from_template', { method: 'POST', body: JSON.stringify({ template: t.id }) });
      setMsg((b && b.name ? b.name : 'Bot') + ' joined your team — opening its chat…');
      onRefresh && onRefresh();
      // Land in the new Bot's chat so hiring means you can start working with it.
      if (b && b.id && onHired) onHired(b);
    } catch (e) { setMsg('Could not hire: ' + (e.message || e)); }
    setBusyId('');
  };
  // Community hire uses the server endpoint so scope, approval mode and the
  // template's (disabled) routines carry over to the new Bot.
  const addCommunity = async (t) => {
    setBusyId(t.id); setMsg('');
    try {
      const b = await api('/api/templates/community/' + encodeURIComponent(t.id) + '/hire', { method: 'POST', body: '{}' });
      setMsg((b && b.name ? b.name : 'Bot') + ' joined your team — opening its chat…');
      onRefresh && onRefresh();
      if (b && b.id && onHired) onHired(b);
    } catch (e) { setMsg('Could not hire: ' + (e.message || e)); }
    setBusyId('');
  };
  const removeMine = async (t) => {
    setBusyId(t.id);
    try { await api('/api/templates/community/' + t.id, { method: 'DELETE' }); load(); } catch (e) { /* ignore */ }
    setBusyId('');
  };
  const importPackage = async () => {
    if (busyId) return;
    try {
      const picked = await DocumentPicker.getDocumentAsync({ copyToCacheDirectory: true, multiple: false });
      if (picked.canceled || !picked.assets || !picked.assets[0]) return;
      const file = picked.assets[0], { base, token } = conf();
      if (!base || !token) throw new Error('Connect to your server first.');
      setBusyId('import'); setMsg('Importing Bot package…');
      const url = base + '/api/bots/import?_token=' + encodeURIComponent(token);
      const result = await FileSystem.uploadAsync(url, file.uri, {
        httpMethod: 'POST', uploadType: FileSystem.FileSystemUploadType.BINARY_CONTENT,
        headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/zip' },
      });
      let payload = {};
      try { payload = JSON.parse(result.body || '{}'); } catch (_e) { /* handled by status below */ }
      if (result.status < 200 || result.status >= 300) throw new Error(payload.detail || payload.error || ('Import failed (' + result.status + ').'));
      const bot = payload.bot;
      if (!bot || !bot.id) throw new Error('The server did not return the imported Bot.');
      onRefresh && onRefresh();
      const needs = Array.isArray(payload.connectors_needed) ? payload.connectors_needed : [];
      const skipped = Number(payload.routines_skipped || 0);
      setMsg('Imported ' + (bot.name || 'Bot') + '. Review draft skills and disabled routines before enabling them.'
        + (needs.length ? ' Connect and grant: ' + needs.join(', ') + '.' : '')
        + (skipped ? ' ' + skipped + ' invalid routine(s) were skipped.' : ''));
      onHired && onHired(bot);
    } catch (e) { setMsg('Could not import: ' + String(e.message || e)); }
    setBusyId('');
  };
  const ql = q.trim().toLowerCase();
  const seen = {};
  const groups = [];
  for (const t of (rows || [])) {
    if (ql && !((t.name || '') + ' ' + (t.blurb || '') + ' ' + (t.category || '')).toLowerCase().includes(ql)) continue;
    if (!seen[t.category]) { seen[t.category] = []; groups.push([t.category, seen[t.category]]); }
    seen[t.category].push(t);
  }
  const commRows = (community || []).filter((t) => !ql || ((t.name || '') + ' ' + (t.job || '')).toLowerCase().includes(ql));
  const mineRows = (mine || []).filter((t) => !ql || ((t.name || '') + ' ' + (t.job || '')).toLowerCase().includes(ql));
  return (
    <View style={s0.screen}>
      <TopBar title="Bot Marketplace" subtitle={rows && rows.length ? rows.length + ' ready-made specialists' : 'hiring hall'} onMenu={onMenu} />
      <View style={{ paddingHorizontal: 14, paddingTop: 10 }}>
        <Card>
          <Text style={s0.rowL}>Bring a Bot package</Text>
          <Text style={s0.rowS}>Import a .gbbot file. Skills arrive as drafts, routines stay disabled, and connectors must be granted on this account.</Text>
          <Pressable onPress={importPackage} disabled={!!busyId} style={[s0.btn, { alignSelf: 'flex-start', marginTop: 6, backgroundColor: C.solid, borderColor: C.solid, opacity: busyId ? .6 : 1 }]}>
            <Text style={[s0.btnT, { color: C.onSolid }]}>{busyId === 'import' ? 'Importing…' : 'Import Bot package'}</Text>
          </Pressable>
        </Card>
      </View>
      <View style={{ paddingHorizontal: 14, paddingTop: 10 }}>
        <TextInput style={sIn} value={q} onChangeText={setQ} placeholder="Search by skill — inbox, devops, procurement…" placeholderTextColor={C.muted} autoCapitalize="none" />
      </View>
      <FlatList
        data={groups}
        keyExtractor={([k]) => k}
        contentContainerStyle={s0.pad}
        renderItem={({ item: [cat, list] }) => (
          <View>
            <Text style={s0.group}>{cat}</Text>
            {list.map((t) => (
              <View key={t.id} style={s0.row}>
                <View style={s0.rowIc}><Text style={{ fontSize: 18 }}>{t.emoji || '🤖'}</Text></View>
                <View style={{ flex: 1, gap: 1 }}>
                  <Text style={s0.rowL} numberOfLines={1}>{t.name}</Text>
                  <Text style={s0.rowS} numberOfLines={2}>{t.blurb || t.job}</Text>
                  <Pressable onPress={() => setDetail(t)} hitSlop={6}><Text style={[s0.rowS,{color:C.primary}]}>View setup, permissions and tools →</Text></Pressable>
                </View>
                <Pressable onPress={() => add(t)} disabled={busyId === t.id} style={({ pressed }) => [s0.btn, { backgroundColor: C.solid, borderColor: C.solid }, pressed && { opacity: .9 }]}>
                  <Text style={[s0.btnT, { color: C.onSolid }]}>{busyId === t.id ? '…' : '＋ Hire'}</Text>
                </Pressable>
              </View>
            ))}
          </View>
        )}
        ListHeaderComponent={(mineRows.length || commRows.length) ? (
          <View>
            {!!mineRows.length && (
              <View>
                <Text style={s0.group}>Published by you</Text>
                {mineRows.map((t) => (
                  <View key={t.id} style={s0.row}>
                    <View style={s0.rowIc}><Text style={{ fontSize: 18 }}>{t.emoji || '🤖'}</Text></View>
                    <View style={{ flex: 1, gap: 1 }}>
                      <Text style={s0.rowL} numberOfLines={1}>{t.name}</Text>
                      <Text style={s0.rowS} numberOfLines={2}>{t.job || 'No job set'}</Text>
                      <Pressable onPress={() => setDetail(t)} hitSlop={6}><Text style={[s0.rowS,{color:C.primary}]}>Preview configuration →</Text></Pressable>
                    </View>
                    <Pressable onPress={() => removeMine(t)} disabled={busyId === t.id} style={({ pressed }) => [s0.btn, pressed && { opacity: .9 }]}>
                      <Text style={s0.btnT}>{busyId === t.id ? '…' : 'Unpublish'}</Text>
                    </Pressable>
                  </View>
                ))}
              </View>
            )}
            {!!commRows.length && (
              <View>
                <Text style={s0.group}>From the community</Text>
                {commRows.map((t) => (
                  <View key={t.id} style={s0.row}>
                    <View style={s0.rowIc}><Text style={{ fontSize: 18 }}>{t.emoji || '🤖'}</Text></View>
                    <View style={{ flex: 1, gap: 1 }}>
                      <Text style={s0.rowL} numberOfLines={1}>{t.name}</Text>
                      <Text style={s0.rowS} numberOfLines={2}>{t.job || 'No job set'}</Text>
                      <Pressable onPress={() => setDetail(t)} hitSlop={6}><Text style={[s0.rowS,{color:C.primary}]}>Preview configuration →</Text></Pressable>
                    </View>
                    <Pressable onPress={() => addCommunity(t)} disabled={busyId === t.id} style={({ pressed }) => [s0.btn, { backgroundColor: C.solid, borderColor: C.solid }, pressed && { opacity: .9 }]}>
                      <Text style={[s0.btnT, { color: C.onSolid }]}>{busyId === t.id ? '…' : '＋ Hire'}</Text>
                    </Pressable>
                  </View>
                ))}
              </View>
            )}
            <Text style={s0.group}>Built-in specialists</Text>
          </View>
        ) : null}
        ListFooterComponent={<Text style={s0.rowS}>{msg || (rows === null ? 'loading…' : '')}</Text>}
      />
      <Modal visible={!!detail} transparent animationType="slide" onRequestClose={() => setDetail(null)}><View style={{flex:1,justifyContent:'flex-end',backgroundColor:'#0007'}}><View style={{maxHeight:'82%',backgroundColor:C.panel,borderTopLeftRadius:22,borderTopRightRadius:22,padding:18}}><View style={{flexDirection:'row',alignItems:'center',gap:10,marginBottom:8}}><Text style={{fontSize:26}}>{detail && detail.emoji || '🤖'}</Text><View style={{flex:1}}><Text style={{fontSize:18,fontWeight:'900',color:C.text}}>{detail && detail.name}</Text><Text style={s0.rowS}>{detail && (detail.category || 'Community template')}</Text></View><Pressable onPress={() => setDetail(null)}><Text style={{fontSize:22,color:C.muted}}>×</Text></Pressable></View><FlatList data={[]} ListHeaderComponent={<View style={{gap:12}}><Text style={s0.rowS}>{detail && (detail.blurb || detail.job || 'No description provided.')}</Text><View style={s0.card}><Text style={s0.rowL}>Required integrations</Text><Text style={s0.rowS}>{detail && Array.isArray(detail.grants) && detail.grants.length ? detail.grants.join(' · ') : 'No integrations requested'}</Text></View><View style={s0.card}><Text style={s0.rowL}>Skills</Text><Text style={s0.rowS}>{detail && Array.isArray(detail.skills) && detail.skills.length ? detail.skills.join(' · ') : 'No required skills declared'}</Text></View><View style={s0.card}><Text style={s0.rowL}>Safety & model</Text><Text style={s0.rowS}>Approval mode: {(detail && detail.approval_mode) || 'ask'} · Model: {(detail && detail.model) || 'Uses your configured default'}</Text><Text style={s0.rowS}>Review requested permissions in the bot settings before granting connected accounts.</Text></View>{detail && detail.example ? <View style={s0.card}><Text style={s0.rowL}>Example task</Text><Text style={s0.rowS}>{detail.example}</Text></View> : null}<Pressable onPress={() => setDetail(null)} style={[s0.btn,{alignSelf:'stretch',justifyContent:'center'}]}><Text style={s0.btnT}>Close</Text></Pressable></View>} /></View></View></Modal>
    </View>
  );
}
const sIn = { backgroundColor: C.panel, borderWidth: 1, borderColor: C.line, borderRadius: 12, color: C.text, padding: 11, fontSize: 14 };

// ---------------------------------------------------------------- workspace 5: approvals
export function ApprovalsScreen({ onMenu, apps, decide, bots }) {
  return (
    <View style={s0.screen}>
      <TopBar title="Approvals" subtitle={apps.length ? apps.length + ' waiting for your OK' : 'security gate'} onMenu={onMenu} />
      <FlatList
        data={apps}
        keyExtractor={(a) => a.id}
        contentContainerStyle={s0.pad}
        ListEmptyComponent={
          <View style={{ alignItems: 'center', gap: 6, padding: 40 }}>
            <Icon name="shield" size={38} color={C.muted} />
            <Text style={s0.rowL}>Nothing waiting</Text>
            <Text style={s0.rowS}>High-risk jobs stop here before they happen. Approve, deny, or answer right from this desk.</Text>
          </View>
        }
        renderItem={({ item: a }) => {
          const b = (bots || []).find((x) => x.id === a.bot_id) || {};
          const isAsk = asky2(a);
          const det = a.details && typeof a.details === 'object' ? JSON.stringify(a.details, null, 1) : (a.details || '');
          return (
            <View style={[s0.card, { borderColor: isAsk ? C.ok : C.warn }]}>
              <Text style={[s0.chip, { color: (a.expired_hint ? C.bad : (isAsk ? C.ok : C.warn)) }]}>{(a.category || 'approval').toUpperCase()}{a.tool ? ' · ' + a.tool : ''}</Text>
              {a.expired_hint ? <Text style={[s0.rowS, { color: C.bad }]}>Possibly expired (past server timeout). Refresh or decide.</Text> : null}
              {!!det && det.length < 500 && <Text style={s0.rowS}>{det}</Text>}
              {isAsk ? <Ans onSend={(t) => decide(a, true, false, t)} placeholder={a.tool === 'ask_code' ? 'Paste the code' : 'Type an answer'} /> : null}
              <View style={{ flexDirection: 'row', gap: 8, marginTop: 4, flexWrap: 'wrap' }}>
                {!isAsk && (
                  <>
                    <Pressable onPress={() => decide(a, true, true)} style={s0.btn}><Text style={[s0.btnT, { color: C.ok }]}>Always</Text></Pressable>
                    <Pressable onPress={() => decide(a, true, false)} style={s0.btn}><Text style={[s0.btnT, { color: C.ok }]}>Approve</Text></Pressable>
                  </>
                )}
                <Pressable onPress={() => decide(a, false, false)} style={s0.btn}><Text style={[s0.btnT, s0.bad]}>{isAsk ? "Can't do it" : 'Deny'}</Text></Pressable>
              </View>
              <Text style={s0.rowS}>{b ? (b.emoji || '🤖') + ' ' + b.name : ''}</Text>
            </View>
          );
        }}
      />
    </View>
  );
}
function asky2(a) { return a.category === 'question' || a.tool === 'ask_code'; }
function Ans({ onSend, placeholder }) {
  const [v, setV] = useState('');
  return (
    <View style={{ flexDirection: 'row', gap: 8, marginTop: 6 }}>
      <TextInput value={v} onChangeText={setV} placeholder={placeholder} placeholderTextColor={C.muted}
        style={{ flex: 1, color: C.text, fontSize: 13, borderWidth: 1, borderColor: C.warn, borderRadius: 10, paddingHorizontal: 10, paddingVertical: 7 }}
        autoCapitalize="none" autoCorrect={false} returnKeyType="send" onSubmitEditing={() => { const t = v.trim(); if (t) { onSend(t); setV(''); } }} />
      <Pressable onPress={() => { const t = v.trim(); if (t) { onSend(t); setV(''); } }} style={({ pressed }) => [s0.btn, { backgroundColor: C.solid, borderColor: C.solid }, pressed && { opacity: .85 }]}>
        <Text style={[s0.btnT, { color: C.onSolid }]}>Send</Text>
      </Pressable>
    </View>
  );
}

// ---------------------------------------------------------------- workspace 7: MCP
export function McpScreen({ onMenu }) {
  const [rows, setRows] = useState([]);
  const [busy, setBusy] = useState('');
  const load = useCallback(() => { api('/api/mcp').then((d) => setRows(Array.isArray(d) ? d : (d.servers || d.items || []))).catch(() => setRows([])); }, []);
  useEffect(() => { load(); }, [load]);
  const restart = async (r) => {
    setBusy(r.id || r.name || '');
    try { await api('/api/mcp/' + (r.id || r.name) + '/restart', { method: 'POST', body: '{}' }); } catch (e) { /* ignore */ }
    setBusy(''); load();
  };
  return (
    <View style={s0.screen}>
      <TopBar title="MCP Tools" subtitle={rows.length ? rows.length + ' tool packs installed' : 'modular skill packs'} onMenu={onMenu} />
      <FlatList
        data={rows}
        keyExtractor={(r) => r.id || r.name}
        contentContainerStyle={s0.pad}
        ListEmptyComponent={<Text style={s0.rowS}>No MCP servers yet. Add them on the web app (Settings → MCP) with a JSON import; they run on your server.</Text>}
        renderItem={({ item: r }) => (
          <View style={s0.row}>
            <View style={s0.rowIc}><Icon name="plug" size={16} color={C.text} /></View>
            <View style={{ flex: 1, gap: 1 }}>
              <Text style={s0.rowL} numberOfLines={1}>{r.name}</Text>
              <Text style={s0.rowS} numberOfLines={1}>{r.transport || r.url || (r.command || '')}</Text>
            </View>
            <Pressable onPress={() => restart(r)} disabled={busy === (r.id || r.name)} style={s0.btn}>
              <Text style={s0.btnT}>{busy === (r.id || r.name) ? '…' : 'Restart'}</Text>
            </Pressable>
          </View>
        )}
      />
    </View>
  );
}

// ---------------------------------------------------------------- workspace 8: routines
export function RoutinesScreen({ onMenu }) {
  const [rows, setRows] = useState(null);
  const [bots, setBots] = useState([]);
  const [connectorOptions, setConnectorOptions] = useState([]);
  const [busy, setBusy] = useState('');
  const [createOpen, setCreateOpen] = useState(false);
  const [editingId, setEditingId] = useState('');
  const emptyRoutine = { name: '', cron: '0 9 * * 1-5', prompt: '', timezone: 'UTC', bot_id: '', source_connectors: [], dry_run: false, notify: 'always', catch_up: false, ceiling_items: 0, anomaly_pct: 0, kill_condition: '', approval_boundary: 'ask_for_writes', no_data_policy: 'report', stale_after_minutes: 0 };
  const [newRoutine, setNewRoutine] = useState(emptyRoutine);
  const load = useCallback(async () => {
    try {
      const [r, b] = await Promise.all([api('/api/routines'), api('/api/bots')]);
      const botRows = Array.isArray(b) ? b : (b.bots || []);
      setRows(Array.isArray(r) ? r : []); setBots(botRows.filter((x) => !x.archived));
      setNewRoutine((cur) => ({ ...cur, bot_id: cur.bot_id || (botRows.find((x) => !x.archived) || {}).id || '' }));
    } catch (e) { setRows([]); setBots([]); }
    const [plugins, mcps] = await Promise.allSettled([api('/api/plugins'), api('/api/mcp')]);
    const ps = plugins.status === 'fulfilled' ? (Array.isArray(plugins.value) ? plugins.value : (plugins.value.plugins || [])) : [];
    const ms = mcps.status === 'fulfilled' ? (Array.isArray(mcps.value) ? mcps.value : (mcps.value.servers || [])) : [];
    setConnectorOptions([
      ...ps.filter((p) => p.configured && p.allowed !== false).map((p) => ({ key: 'plugin:' + p.id, label: p.name || p.id })),
      ...ms.filter((m) => m.status === 'connected').map((m) => ({ key: 'mcp:' + m.name, label: m.name + ' · MCP' })),
    ]);
  }, []);
  useEffect(() => { load(); }, [load]);
  const runNow = async (r) => {
    setBusy(r.id);
    try {
      const pre = await api('/api/routines/' + encodeURIComponent(r.id) + '/preflight');
      if (pre && pre.ok === false) { Alert.alert('Routine needs attention', 'Connect or grant these sources before running:\n' + (pre.missing || []).join('\n')); return; }
      await api('/api/routines/' + encodeURIComponent(r.id) + '/run', { method: 'POST', body: '{}' });
      Alert.alert('Routine started', 'The run will continue on the server. You can check its progress in History.');
    } catch (e) { Alert.alert('Could not start routine', String(e.message || e)); }
    finally { setBusy(''); load(); }
  };
  const testNow = async (r) => {
    setBusy('test:' + r.id);
    try {
      const pre = await api('/api/routines/' + encodeURIComponent(r.id) + '/preflight');
      if (pre && pre.ok === false && (pre.missing || []).length) {
        Alert.alert('Connect before testing', 'Missing: ' + pre.missing.join(', '));
      } else {
        await api('/api/routines/' + encodeURIComponent(r.id) + '/test', { method: 'POST', body: '{}' });
        Alert.alert('Test started', 'This safe dry-run will appear in Run history.');
      }
    } catch (e) { Alert.alert('Test failed', String(e.message || e)); }
    setBusy('');
    load();
  };
  const viewRuns = async (r) => {
    try {
      const runs = await api('/api/routine_runs?routine_id=' + encodeURIComponent(r.id) + '&limit=10');
      const arr = Array.isArray(runs) ? runs : [];
      const lines = arr.slice(0, 8).map((x) => `${(x.status || '?')} ${(new Date((x.started_at || 0) * 1000)).toLocaleString()}${x.error ? ': ' + String(x.error).slice(0, 80) : ''}`);
      Alert.alert('Recent runs: ' + (r.name || 'Routine'), lines.length ? lines.join('\n') : 'No runs yet.');
    } catch (e) {
      Alert.alert('Runs', 'Could not load run history.');
    }
  };
  const pause = async (r) => {
    setBusy(r.id);
    try { await api('/api/routines/' + r.id + '/pause', { method: 'POST', body: JSON.stringify({ reason: 'Paused from app' }) }); } catch (e) { /* ignore */ }
    setBusy('');
    load();
  };
  const resume = async (r) => {
    setBusy(r.id);
    try { await api('/api/routines/' + r.id + '/resume', { method: 'POST', body: '{}' }); } catch (e) { /* ignore */ }
    setBusy('');
    load();
  };
  // The backend has DELETE /api/routines/{id} all along, but the app never
  // called it -- routines could be created/paused in-app yet never deleted
  // (QA loop pass on 1.17.82: created QALoopRoutine in the UI, no delete
  // anywhere in list or edit form). Confirm first, then delete + reload.
  const remove = (r) => {
    Alert.alert('Delete routine?', '"' + (r.name || 'Routine') + '" will be permanently deleted.', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Delete', style: 'destructive', onPress: async () => {
        setBusy(r.id);
        try { await api('/api/routines/' + encodeURIComponent(r.id), { method: 'DELETE' }); }
        catch (e) { Alert.alert('Could not delete routine', String(e.message || e)); }
        setBusy('');
        load();
      } },
    ]);
  };
  const create = async () => {
    if (!newRoutine.bot_id || !newRoutine.name.trim() || !newRoutine.prompt.trim()) {
      Alert.alert('Complete routine details', 'Choose a bot and enter a name and task.'); return;
    }
    setBusy('create');
    try {
      const payload = { ...newRoutine, name: newRoutine.name.trim(), prompt: newRoutine.prompt.trim(), enabled: true };
      await api(editingId ? '/api/routines/' + encodeURIComponent(editingId) : '/api/routines', { method: editingId ? 'PUT' : 'POST', body: JSON.stringify(payload) });
      setCreateOpen(false); setEditingId(''); setNewRoutine((cur) => ({ ...cur, name: '', prompt: '' })); await load();
    } catch (e) { Alert.alert('Could not create routine', String(e.message || e)); }
    setBusy('');
  };
  return (
    <View style={s0.screen}>
      <TopBar title="Routines" subtitle={rows && rows.length ? rows.length + ' scheduled jobs' : 'background autocron'} onMenu={onMenu}
        right={<Pressable onPress={() => { setEditingId(''); setNewRoutine((cur) => ({ ...cur, name: '', prompt: '' })); setCreateOpen(true); }} style={s0.btn}><Text style={s0.btnT}>＋ New</Text></Pressable>} />
      <FlatList
        data={rows || []}
        keyExtractor={(r) => r.id}
        contentContainerStyle={s0.pad}
        ListEmptyComponent={<Text style={s0.rowS}>{rows === null ? 'Loading...' : 'No routines yet. Create them from chat or the web app.'}</Text>}
        renderItem={({ item: r }) => (
          <View style={[s0.row, { flexWrap: 'wrap' }]}>
            <View style={s0.rowIc}><Text style={{ fontSize: 16 }}>R</Text></View>
            <View style={{ flex: 1, gap: 1, minWidth: 160 }}>
              <Text style={s0.rowL} numberOfLines={1}>{r.name}</Text>
              <Text style={s0.rowS} numberOfLines={2}>{r.cron || r.schedule || ''}{r.bot_name ? ' · ' + r.bot_name : ''}</Text>
              {r.next_run_at ? <Text style={s0.rowS}>Next run {new Date(Number(r.next_run_at) * 1000).toLocaleString()}</Text> : null}
              {!!r.last_status && <Text style={[s0.rowS, { color: r.last_status === 'ok' ? C.ok : C.warn }]}>Last run: {r.last_status}</Text>}
              {!r.enabled && r.paused_reason ? <Text style={[s0.rowS, { color: C.warn }]} numberOfLines={2}>Paused: {r.paused_reason}</Text> : null}
              {r.enabled ? <Text style={[s0.rowS, { color: C.ok }]}>Enabled</Text> : <Text style={[s0.rowS, { color: C.muted }]}>Paused</Text>}
            </View>
            <View style={{ flexDirection: 'row', gap: 6, flexWrap: 'wrap' }}>
              {r.enabled ? (
                <Pressable onPress={() => pause(r)} disabled={busy === r.id} style={s0.btn}><Text style={[s0.btnT, { color: C.warn }]}>{busy === r.id ? '...' : 'Pause'}</Text></Pressable>
              ) : (
                <Pressable onPress={() => resume(r)} disabled={busy === r.id} style={[s0.btn, { borderColor: C.ok }]}><Text style={[s0.btnT, { color: C.ok }]}>{busy === r.id ? '...' : 'Resume'}</Text></Pressable>
              )}
              <Pressable onPress={() => runNow(r)} disabled={busy === r.id} style={s0.btn}><Text style={s0.btnT}>{busy === r.id ? '...' : 'Run now'}</Text></Pressable>
              <Pressable onPress={() => testNow(r)} disabled={busy === 'test:' + r.id} style={s0.btn}><Text style={s0.btnT}>{busy === 'test:' + r.id ? '...' : 'Test'}</Text></Pressable>
              <Pressable onPress={() => viewRuns(r)} style={s0.btn}><Text style={s0.btnT}>History</Text></Pressable>
              <Pressable onPress={() => { setEditingId(r.id); setNewRoutine({ ...emptyRoutine, ...r, source_connectors: Array.isArray(r.source_connectors) ? r.source_connectors : [], dry_run: !!r.dry_run, catch_up: !!r.catch_up }); setCreateOpen(true); }} style={s0.btn}><Text style={s0.btnT}>Edit</Text></Pressable>
              <Pressable onPress={() => remove(r)} disabled={busy === r.id} style={[s0.btn, { borderColor: C.bad }]}><Text style={[s0.btnT, { color: C.bad }]}>{busy === r.id ? '...' : 'Delete'}</Text></Pressable>
            </View>
          </View>
        )}
      />
      <Modal visible={createOpen} transparent animationType="slide" onRequestClose={() => setCreateOpen(false)}>
        <View style={{ flex: 1, justifyContent: 'flex-end', backgroundColor: '#0007' }}>
          <ScrollView keyboardShouldPersistTaps="handled" style={{ maxHeight: '88%', backgroundColor: C.panel, borderTopLeftRadius: 22, borderTopRightRadius: 22 }} contentContainerStyle={{ padding: 18, gap: 10 }}>
            <Text style={[s0.rowL, { fontSize: 17 }]}>{editingId ? 'Edit routine' : 'New routine'}</Text>
            <Text style={s0.rowS}>Scheduled bot runs continue on the server. Set the cron schedule and timezone explicitly.</Text>
            <FlatList horizontal data={bots} keyExtractor={(b) => b.id} contentContainerStyle={{ gap: 7 }} renderItem={({ item: b }) => <Pressable onPress={() => setNewRoutine({ ...newRoutine, bot_id: b.id })} style={[s0.btn, newRoutine.bot_id === b.id && { backgroundColor: C.primary }]}><Text style={[s0.btnT, newRoutine.bot_id === b.id && { color: '#fff' }]}>{b.name}</Text></Pressable>} />
            <TextInput style={s0.input} value={newRoutine.name} onChangeText={(name) => setNewRoutine({ ...newRoutine, name })} placeholder="Routine name" placeholderTextColor={C.muted} />
            <TextInput style={s0.input} value={newRoutine.cron} onChangeText={(cron) => setNewRoutine({ ...newRoutine, cron })} autoCapitalize="none" placeholder="5-field cron, e.g. 0 9 * * 1-5" placeholderTextColor={C.muted} />
            <TextInput style={s0.input} value={newRoutine.timezone} onChangeText={(timezone) => setNewRoutine({ ...newRoutine, timezone })} autoCapitalize="none" placeholder="IANA timezone, e.g. Africa/Johannesburg" placeholderTextColor={C.muted} />
            <TextInput style={[s0.input, { minHeight: 100, textAlignVertical: 'top' }]} value={newRoutine.prompt} onChangeText={(prompt) => setNewRoutine({ ...newRoutine, prompt })} placeholder="What should the bot do each run?" placeholderTextColor={C.muted} multiline />
            <Text style={s0.group}>CONNECTED SOURCES</Text>
            {connectorOptions.length ? <View style={{ flexDirection: 'row', gap: 7, flexWrap: 'wrap' }}>{connectorOptions.map((o) => {
              const selected = (newRoutine.source_connectors || []).includes(o.key);
              return <Pressable key={o.key} onPress={() => setNewRoutine((cur) => ({ ...cur, source_connectors: selected ? cur.source_connectors.filter((x) => x !== o.key) : [...cur.source_connectors, o.key] }))} style={[s0.btn, selected && { backgroundColor: C.primary, borderColor: C.primary }]}><Text style={[s0.btnT, selected && { color: '#fff' }]}>{selected ? '✓ ' : ''}{o.label}</Text></Pressable>;
            })}</View> : <Text style={s0.rowS}>Connectors you select here are checked before each routine run. No connected sources are available yet.</Text>}
            <Text style={s0.group}>SAFETY AND DELIVERY</Text>
            {[['dry_run', 'Dry run by default', 'Preview actions; do not commit external changes.'], ['catch_up', 'Run once after downtime', 'Catch up one missed scheduled run when the server restarts.']].map(([key, title, sub]) => <Pressable key={key} onPress={() => setNewRoutine((cur) => ({ ...cur, [key]: !cur[key] }))} style={s0.row}>
              <View style={{ flex: 1 }}><Text style={s0.rowL}>{title}</Text><Text style={s0.rowS}>{sub}</Text></View><Text style={[s0.btnT, { color: newRoutine[key] ? C.ok : C.muted }]}>{newRoutine[key] ? 'ON' : 'OFF'}</Text>
            </Pressable>)}
            <Text style={s0.rowS}>Approval boundary</Text>
            <View style={{ flexDirection: 'row', gap: 6, flexWrap: 'wrap' }}>{[['ask_for_writes','Ask before writes'],['ask_every_action','Ask every action'],['allow_reads_only','Reads only']].map(([key,label]) => <Pressable key={key} onPress={() => setNewRoutine((cur) => ({ ...cur, approval_boundary: key }))} style={[s0.btn, newRoutine.approval_boundary === key && { backgroundColor: C.primary, borderColor: C.primary }]}><Text style={[s0.btnT, newRoutine.approval_boundary === key && { color: '#fff' }]}>{label}</Text></Pressable>)}</View>
            <Text style={s0.rowS}>Notify me</Text>
            <View style={{ flexDirection: 'row', gap: 6 }}>{[['always','Every run'],['failures','Failures'],['never','Never']].map(([key,label]) => <Pressable key={key} onPress={() => setNewRoutine((cur) => ({ ...cur, notify: key }))} style={[s0.btn, { flex: 1 }, newRoutine.notify === key && { backgroundColor: C.primary, borderColor: C.primary }]}><Text style={[s0.btnT, newRoutine.notify === key && { color: '#fff' }]}>{label}</Text></Pressable>)}</View>
            <Text style={s0.rowS}>When selected sources have no usable data</Text>
            <View style={{ flexDirection: 'row', gap: 6 }}>{[['report','Report'],['pause','Pause routine'],['skip','Skip run']].map(([key,label]) => <Pressable key={key} onPress={() => setNewRoutine((cur) => ({ ...cur, no_data_policy: key }))} style={[s0.btn, { flex: 1 }, newRoutine.no_data_policy === key && { backgroundColor: C.primary, borderColor: C.primary }]}><Text style={[s0.btnT, newRoutine.no_data_policy === key && { color: '#fff' }]}>{label}</Text></Pressable>)}</View>
            <TextInput style={s0.input} value={String(newRoutine.stale_after_minutes || '')} onChangeText={(v) => setNewRoutine({ ...newRoutine, stale_after_minutes: Math.max(0, Number(v.replace(/\D/g, '').slice(0, 6)) || 0) })} keyboardType="number-pad" placeholder="Stale data limit in minutes (0 = no limit)" placeholderTextColor={C.muted} />
            <TextInput style={s0.input} value={String(newRoutine.ceiling_items || '')} onChangeText={(v) => setNewRoutine({ ...newRoutine, ceiling_items: Math.max(0, Number(v.replace(/\D/g, '').slice(0, 6)) || 0) })} keyboardType="number-pad" placeholder="Maximum items per run (0 = no limit)" placeholderTextColor={C.muted} />
            <TextInput style={s0.input} value={String(newRoutine.anomaly_pct || '')} onChangeText={(v) => setNewRoutine({ ...newRoutine, anomaly_pct: Math.min(100, Math.max(0, Number(v.replace(/\D/g, '').slice(0, 3)) || 0)) })} keyboardType="number-pad" placeholder="Stop if unusual items exceed % (0 = off)" placeholderTextColor={C.muted} />
            <TextInput style={s0.input} value={newRoutine.kill_condition || ''} onChangeText={(kill_condition) => setNewRoutine({ ...newRoutine, kill_condition })} placeholder="Stop condition (optional)" placeholderTextColor={C.muted} maxLength={500} />
            <View style={{ flexDirection: 'row', gap: 8 }}>
              <Pressable onPress={() => { setCreateOpen(false); setEditingId(''); }} style={[s0.btn, { flex: 1, justifyContent: 'center' }]}><Text style={s0.btnT}>Cancel</Text></Pressable>
              <Pressable onPress={create} disabled={busy === 'create'} style={[s0.btn, { flex: 1, justifyContent: 'center', backgroundColor: C.primary }]}><Text style={[s0.btnT, { color: '#fff' }]}>{busy === 'create' ? 'Saving…' : editingId ? 'Save changes' : 'Create routine'}</Text></Pressable>
            </View>
          </ScrollView>
        </View>
      </Modal>
    </View>
  );
}

// ---------------------------------------------------------------- workspace 9: files
export function FilesScreen({ onMenu, initialPath = '.' }) {
  const [mode, setMode] = useState('workspace');   // workspace (Bots' files) | server (whole machine)
  const [path, setPath] = useState('.');
  const [items, setItems] = useState(null);
  const [err, setErr] = useState('');
  const [query, setQuery] = useState('');
  const [preview, setPreview] = useState(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback((p, m) => {
    const kind = m || mode;
    const target = p === undefined || p === null ? (kind === 'server' ? '/data/home' : '.') : p;
    setErr('');
    const req = kind === 'server'
      ? api('/api/host/files?path=' + encodeURIComponent(target))
      : api('/api/computer/files?path=' + encodeURIComponent(target));
    req.then((d) => {
      const rows = kind === 'server'
        ? (d.entries || []).map((e) => ({ name: e.name, dir: e.type === 'dir', size: e.size, mode: e.mode, ts: e.modTime }))
        : (d.items || []);
      setPath(d.path || target);
      setItems(rows);
    }).catch((e) => { setErr(e.message || 'Could not open folder.'); setItems([]); });
  }, [mode]);
  useEffect(() => { load(mode === 'server' ? '/data/home' : '.', mode); }, [mode]);
  useEffect(() => { if (initialPath && initialPath !== '.') { setMode('workspace'); load(initialPath, 'workspace'); } }, [initialPath]);
  const join = (name) => {
    const base = path === '.' ? '' : path.replace(/\/+$/, '');
    if (mode === 'server') return (base || '') + '/' + name;
    return base ? base + '/' + name : name;
  };
  const open = (it) => {
    if (it.dir) { load(join(it.name)); return; }
    const { base, token } = conf();
    const p = join(it.name);
    const url = base + (mode === 'server' ? '/api/host/file?path=' : '/api/computer/file?path=') + encodeURIComponent(p)
      + '&download=1&token=' + encodeURIComponent(token);
    // open in the browser so Android downloads it; share is the fallback
    Linking.openURL(url).catch(() => Share.share({ message: url }));
  };
  const previewFile = async (it) => {
    const p = join(it.name);
    try {
      const d = mode === 'server'
        ? await api('/api/host/file?path=' + encodeURIComponent(p) + '&download=0')
        : await api('/api/computer/file?path=' + encodeURIComponent(p));
      setPreview({ name: it.name, content: d.content || d.text || '(No text preview available)', truncated: !!d.truncated });
    } catch (e) { Alert.alert('Preview unavailable', String(e.message || e)); }
  };
  const upload = async () => {
    if (mode !== 'workspace' || busy) return;
    try {
      const picked = await DocumentPicker.getDocumentAsync({ copyToCacheDirectory: true, multiple: false });
      if (picked.canceled || !picked.assets || !picked.assets[0]) return;
      const file = picked.assets[0], { base, token } = conf();
      if (!base) throw new Error('Connect to your server first.');
      setBusy(true);
      const remote = (path && path !== '.' ? path.replace(/\/+$/, '') + '/' : '') + String(file.name || 'upload').replace(/[\\/]/g, '_');
      const url = base + '/api/computer/upload?path=' + encodeURIComponent(remote) + '&_token=' + encodeURIComponent(token || '');
      const result = await FileSystem.uploadAsync(url, file.uri, {
        httpMethod: 'POST', uploadType: FileSystem.FileSystemUploadType.BINARY_CONTENT,
        headers: { Authorization: 'Bearer ' + token, 'Content-Type': file.mimeType || 'application/octet-stream' },
      });
      if (result.status < 200 || result.status >= 300) throw new Error('Upload failed (' + result.status + ').');
      load(path, 'workspace');
    } catch (e) { Alert.alert('Upload failed', String(e.message || e)); }
    setBusy(false);
  };
  const remove = (it) => Alert.alert('Delete file?', it.name, [
    { text: 'Cancel', style: 'cancel' },
    { text: 'Delete', style: 'destructive', onPress: async () => {
      try { await api('/api/computer/file?path=' + encodeURIComponent(join(it.name)), { method: 'DELETE' }); load(path, 'workspace'); }
      catch (e) { Alert.alert('Delete failed', String(e.message || e)); }
    } },
  ]);
  const visibleItems = (items || []).filter((it) => !query.trim() || String(it.name || '').toLowerCase().includes(query.trim().toLowerCase()));
  const up = () => {
    if (mode === 'server') {
      const p = path.replace(/\/+$/, '');
      if (!p || p === '/') return;
      const parts = p.split('/').filter(Boolean);
      parts.pop();
      load('/' + parts.join('/'));
      return;
    }
    if (path && path !== '.') { const parts = path.split('/').filter(Boolean); parts.pop(); load(parts.join('/') || '.'); }
  };
  const seg = (id, label) => (
    <Pressable onPress={() => setMode(id)} style={[s0.btn, mode === id && { borderColor: C.ok, backgroundColor: C.panel2 }]}>
      <Text style={[s0.btnT, { color: mode === id ? C.ok : C.muted }]}>{label}</Text>
    </Pressable>
  );
  const atRoot = mode === 'server' ? (path === '/' || path === '/data/home') : (path === '.');
  return (
    <View style={s0.screen}>
      <TopBar title="Files" subtitle={(mode === 'server' ? path : (path === '.' ? 'workspace root' : path)) + (items ? ' · ' + items.length + ' items' : '')}
        onMenu={onMenu} right={<Pressable onPress={up} disabled={atRoot} hitSlop={8}><Text style={[s0.btnT, atRoot && { opacity: .35 }]}>↑</Text></Pressable>} />
      <View style={{ flexDirection: 'row', gap: 8, paddingHorizontal: 14, paddingTop: 10 }}>
        {seg('workspace', 'Workspace')}
        {seg('server', 'Whole server')}
        {mode === 'workspace' && <Pressable onPress={upload} disabled={busy} style={[s0.btn, { backgroundColor: C.solid }]}><Text style={[s0.btnT,{color:C.onSolid}]}>{busy ? 'Uploading…' : 'Upload file'}</Text></Pressable>}
      </View>
      <View style={{paddingHorizontal:14,paddingTop:8}}><TextInput value={query} onChangeText={setQuery} placeholder="Filter this folder…" placeholderTextColor={C.muted} style={{paddingHorizontal:12,paddingVertical:9,borderWidth:1,borderColor:C.line,borderRadius:12,color:C.text,backgroundColor:C.panel}} /></View>
      <FlatList
        data={visibleItems}
        keyExtractor={(it) => it.name}
        contentContainerStyle={s0.pad}
        ListEmptyComponent={
          <Text style={s0.rowS}>{err || (items === null ? 'loading…'
            : mode === 'server'
              ? 'Empty folder. "Whole server" browses every path on the machine — logs, builds, /data.'
              : 'Empty folder. Files Bots create and download (PDFs, reports, exports) appear here.')}</Text>
        }
        renderItem={({ item: it }) => (
          <View style={s0.row}>
            <Pressable onPress={() => open(it)} style={{ flexDirection: 'row', alignItems: 'center', gap: 12, flex: 1, minWidth: 0 }}>
            <View style={s0.rowIc}><Icon name={it.dir ? 'folder' : 'file'} size={16} color={C.text} /></View>
            <View style={{ flex: 1 }}>
              <Text style={s0.rowL} numberOfLines={1}>{it.name}</Text>
              <Text style={s0.rowS}>{it.dir ? 'folder' : fmtSize(it.size)}{it.mode ? ' · ' + it.mode : ''}</Text>
            </View>
            </Pressable>
            {!it.dir && <><Pressable onPress={() => previewFile(it)} hitSlop={8}><Text style={s0.chevS}>Preview</Text></Pressable>{mode === 'workspace' ? <Pressable onPress={() => remove(it)} hitSlop={8} style={{marginLeft:8}}><Text style={[s0.chevS,{color:C.bad}]}>Delete</Text></Pressable> : <Pressable onPress={() => open(it)} hitSlop={8}><Text style={s0.chevS}>↓</Text></Pressable>}</>}
          </View>
        )}
      />
      <Modal visible={!!preview} transparent animationType="slide" onRequestClose={() => setPreview(null)}><View style={{flex:1,justifyContent:'flex-end',backgroundColor:'#0007'}}><View style={{height:'80%',backgroundColor:C.panel,borderTopLeftRadius:20,borderTopRightRadius:20,padding:16}}><View style={{flexDirection:'row',alignItems:'center',marginBottom:10}}><Text style={{fontSize:16,fontWeight:'900',color:C.text,flex:1}} numberOfLines={1}>{preview && preview.name}</Text><Pressable onPress={() => setPreview(null)}><Text style={{fontSize:20,color:C.muted}}>×</Text></Pressable></View><Text style={{color:C.muted,fontSize:11,marginBottom:8}}>Read-only preview · file content stays in the connected workspace</Text><FlatList data={preview ? String(preview.content || '').split('\n') : []} keyExtractor={(_,i)=>String(i)} renderItem={({item})=><Text selectable style={{color:C.text,fontFamily:'monospace',fontSize:11,lineHeight:17}}>{item}</Text>} ListFooterComponent={preview && preview.truncated ? <Text style={{color:C.warn,marginTop:8}}>Preview truncated. Download for the full file.</Text> : null} /></View></View></Modal>
    </View>
  );
}

// ---------------------------------------------------------------- workspace 10: wallet
export function WalletScreen({ onMenu, bots }) {
  const [u, setU] = useState(null);
  useEffect(() => { api('/api/usage').then(setU).catch(() => setU({ error: 1 })); }, []);
  const cost = (u && u.cost) || {};
  const cur = cost.currency || '$';
  const pct = (u && u.limit > 0) ? Math.min(100, Math.round((cost.total || 0) / u.limit * 100)) : null;
  const names = id => { const b = (bots || []).find(x => x.id === id); return b ? (b.emoji || '') + ' ' + b.name : id; };
  return (
    <View style={s0.screen}>
      <TopBar title="Wallet" subtitle="token & money spend" onMenu={onMenu} />
      <FlatList
        data={[0]}
        keyExtractor={() => 'w'}
        contentContainerStyle={s0.pad}
        renderItem={() => (
          <View style={{ gap: 12 }}>
            <Card>
              <Text style={s0.chip}>Total spend</Text>
              <Text style={[s0.statNum, { color: C.text }]}>{cur}{(cost.total || 0).toFixed(2)}</Text>
              <Text style={s0.rowS}>today {cur}{(cost.today || 0).toFixed(2)} · tokens in {fmtN(u && u.input_tokens)} / out {fmtN(u && u.output_tokens)}</Text>
              {pct !== null && (
                <View style={{ marginTop: 8 }}>
                  <View style={s0.barBg}><View style={[s0.barFill, { width: pct + '%', backgroundColor: pct > 80 ? C.warn : C.ok }]} /></View>
                  <Text style={s0.rowS}>{pct}% of the spend cap</Text>
                </View>
              )}
            </Card>
            <View>
              <Text style={s0.group}>By bot</Text>
              {(cost.per_bot && Object.keys(cost.per_bot).length)
                ? Object.entries(cost.per_bot).sort((a, b) => b[1] - a[1]).map(([k, v]) => (
                  <View key={k} style={[s0.row, { paddingVertical: 10 }]}>
                    <Text style={[s0.rowL, { flex: 1 }]} numberOfLines={1}>{names(k)}</Text>
                    <Text style={[s0.rowL, s0.ok]}>{cur}{Number(v).toFixed(2)}</Text>
                  </View>
                ))
                : <Text style={s0.rowS}>No spend yet — wallets warm.</Text>}
            </View>
            {(u && u.unpriced && u.unpriced.length) ? <Text style={s0.rowS}>Unpriced models: {u.unpriced.join(', ')} — set prices in web settings.</Text> : null}
            {!u && <ActivityIndicator color={C.ok} />}
          </View>
        )}
      />
    </View>
  );
}

// ---------------------------------------------------------------- plugin items: Gmail emails
export function PluginItemsScreen({ onMenu, pluginId, title }) {
  const [items, setItems] = useState(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const [q, setQ] = useState('');
  const [delId, setDelId] = useState(null);
  const load = useCallback(async () => {
    setBusy(true); setMsg('');
    try {
      const url = '/api/plugins/' + pluginId + '/items' + (q ? '?query=' + encodeURIComponent(q) : '');
      const d = await api(url);
      setItems(d && d.items || []);
    } catch (e) { setMsg('Could not load: ' + (e.message || e)); setItems([]); }
    setBusy(false);
  }, [pluginId, q]);
  useEffect(() => { load(); }, [load]);
  const del = async (id) => {
    setDelId(id);
    Alert.alert(
      'Delete email?',
      'This permanently deletes the message from Gmail and cannot be undone.',
      [
        { text: 'Cancel', style: 'cancel', onPress: () => setDelId(null) },
        { text: 'Delete', style: 'destructive', onPress: async () => {
          setBusy(id);
          try {
            await api('/api/plugins/' + pluginId + '/items/' + encodeURIComponent(id), { method: 'DELETE' });
            setMsg('Email deleted.');
            setDelId(null);
            load();
          } catch (e) { setMsg('Delete failed: ' + (e.message || e)); }
          setBusy(false);
        } },
      ]
    );
  };
  return (
    <View style={s0.screen}>
      <TopBar title={title || 'Plugin items'} subtitle={items === null ? 'loading…' : items.length + ' items'} onMenu={onMenu}
        right={<Pressable onPress={load} hitSlop={8} disabled={busy}><Text style={[s0.chevS, { fontSize: 14 }]}>↻</Text></Pressable>} />
      <View style={{ paddingHorizontal: 14, paddingTop: 10, gap: 8 }}>
        <TextInput style={sIn} value={q} onChangeText={setQ} placeholder="Search (Gmail query, e.g. is:unread)" placeholderTextColor={C.muted} autoCapitalize="none" onSubmitEditing={load} />
        {!!msg && <Text style={s0.rowS}>{msg.startsWith('Could not') || msg.startsWith('Delete failed') ? '' : msg}</Text>}
        {!!msg && (msg.startsWith('Could not') || msg.startsWith('Delete failed')) && <Text style={[s0.rowS, { color: C.bad }]}>{msg}</Text>}
      </View>
      <FlatList
        data={items || []}
        keyExtractor={(it) => it.id}
        contentContainerStyle={s0.pad}
        ListEmptyComponent={
          <View style={{ alignItems: 'center', gap: 6, padding: 40 }}>
            <Icon name="inbox" size={38} color={C.muted} />
            <Text style={s0.rowL}>{items === null ? 'loading…' : 'No emails found.'}</Text>
            <Text style={s0.rowS}>Try a Gmail query like "is:unread" or "from:example.com".</Text>
          </View>
        }
        renderItem={({ item: it }) => (
          <Pressable onPress={() => del(it.id)} disabled={busy} style={({ pressed }) => [s0.row, pressed && { opacity: .9 }, busy && { opacity: .5 }]}>
            <View style={s0.rowIc}><Icon name="mail" size={16} color={C.text} /></View>
            <View style={{ flex: 1, gap: 2 }}>
              <Text style={s0.rowL} numberOfLines={1}>{it.subject || '(no subject)'}</Text>
              <Text style={s0.rowS} numberOfLines={2}>{(it.from || '')} · {it.date || ''}{it.snippet ? ' — ' + it.snippet : ''}</Text>
              {it.labels && it.labels.length && <Text style={[s0.rowS, { color: C.muted }]}>{it.labels.join(', ')}</Text>}
            </View>
            <Icon name="file" size={16} color={C.bad} />
          </Pressable>
        )}
      />
      {!!delId && <View style={{ position: 'absolute', bottom: 20, left: 0, right: 0, alignItems: 'center' }}>
        <Pressable onPress={() => setDelId(null)} style={[s0.btn, { backgroundColor: C.bad, borderColor: C.bad }]}><Text style={[s0.btnT, { color: C.onSolid }]}>Cancel delete</Text></Pressable>
      </View>}
    </View>
  );
}

function fmtSize(n) {
  const x = Number(n) || 0;
  if (x > 1e6) return (x / 1e6).toFixed(1) + ' MB';
  if (x > 1e3) return (x / 1e3).toFixed(1) + ' KB';
  return x + ' B';
}

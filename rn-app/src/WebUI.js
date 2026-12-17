// Web-app UI kit — elements rebuilt 1:1 from web/index.html + web/style.css +
// web/app.js, so the phone app looks and behaves like the site that runs at
// https://8765-agquljzsz7k42vgoenj7qr6fim.instabox.tech.
import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator, Alert, FlatList, Image, Linking, Modal, Pressable,
  ScrollView, StyleSheet, Text, TextInput, View,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { WebView } from 'react-native-webview';
import { api, conf, pluginsList, pluginInstall, pluginConnect, pluginDisconnect, pluginConfig, pluginTest, mcpList, mcpSave, mcpDelete, mcpRestart, mcpAuthStart, mcpRegistrySearch, connectorLive, connectorConnect, connectorConnectAll, connectorVerify, imageUnderstand, imageGenerate } from './session';
import { pbRegisterExecutor, pbHandleMessage } from './phoneBrowserBus';
import { DeviceBridge } from './Connect';
import * as androidControl from './androidControl';
import * as silentControl from './silentControl';
import * as hiddenScreen from './hiddenScreen';
import * as ImagePicker from 'expo-image-picker';
import * as FileSystem from 'expo-file-system/legacy';
import * as Sharing from 'expo-sharing';
import * as Clipboard from 'expo-clipboard';
import { C } from './theme';
import { Icon, Dot, Chip, SectionHead, Card, StatTile, Btn, EmptyState, ExecutionCard, ApprovalBar } from './uikit';
import { uiSplit, uiBlock } from './widgets';
import { Svg, Path } from 'react-native-svg';
import Avatar from './Avatar';
import BrandIcons from './brandIcons';
import ConnectorDirectory from './connectorCatalog.json';
import ConnectorLive from './connectorLive.packed.json';
import md from './md';

// Set by the app shell so every secondary page gets the same reliable back action.
let appBackHandler = () => {};
export function setAppBackHandler(handler) { appBackHandler = typeof handler === 'function' ? handler : () => {}; }

// ---------------------------------------------------------------- helpers
export function initials(email) {
  const local = String(email || '').split('@')[0];
  const chars = String(local).replace(/[^a-z0-9]/gi, '');
  return (chars.slice(0, 2) || '··').toUpperCase();
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
function readableError(error, fallback) {
  const raw = error && error.message != null ? error.message : error;
  if (typeof raw === 'string' && raw !== '[object Object]') return raw;
  if (raw && typeof raw === 'object') {
    const detail = raw.detail || raw.error || raw.message;
    if (typeof detail === 'string') return detail;
    if (detail && typeof detail === 'object') {
      const nested = detail.message || detail.error || detail.detail;
      if (typeof nested === 'string') return nested;
    }
  }
  return fallback;
}
function hhmm(d) {
  const p = (n) => (n < 10 ? '0' + n : String(n));
  return p(d.getHours()) + ':' + p(d.getMinutes());
}
// web humanTime(): today -> time, yesterday -> "Yesterday", else "Mon d"
export function humanTime(ts) {
  const n = Number(ts);
  if (!n) return '';
  const secs = n < 1e12 ? n * 1000 : n;
  const d = new Date(secs);
  const now = new Date();
  const dayMs = 86400000;
  const day = (x) => Math.floor(x.getTime() / dayMs);
  if (day(d) === day(now)) return hhmm(d);
  if (day(now) - day(d) === 1) return 'Yesterday';
  return MONTHS[d.getMonth()] + ' ' + d.getDate();
}
// web fmtTime(): "Mon d, HH:mm"
export function fmtTime(ts) {
  const n = Number(ts);
  if (!n) return '';
  const secs = n < 1e12 ? n * 1000 : n;
  const d = new Date(secs);
  return MONTHS[d.getMonth()] + ' ' + d.getDate() + ', ' + hhmm(d);
}
export function agoTime(ts) {
  const n = Number(ts);
  if (!n) return '';
  const secs = n < 1e12 ? n : Math.floor(n / 1000);
  const d = Math.max(0, (Date.now() / 1000 - secs));
  if (d < 60) return 'just now';
  if (d < 3600) return Math.round(d / 60) + ' min ago';
  if (d < 86400) return Math.round(d / 3600) + ' h ago';
  return MONTHS[new Date(secs * 1000).getMonth()] + ' ' + new Date(secs * 1000).getDate();
}
export function humanSize(b) {
  const n = Number(b) || 0;
  if (n < 1024) return n + ' B';
  if (n < 1048576) return (n / 1024).toFixed(1) + ' KB';
  return (n / 1048576).toFixed(1) + ' MB';
}
// image URL with the per-request tokens the instabox port may require.
// BOTH params are needed: _token= for the instabox-port publisher, and
// token= because the backend presented() only accepts ?token= (or the
// zt_token cookie / Bearer header, neither of which RN Image sends).
// With _token alone the backend saw an unauthenticated request and the
// screenshot stream 404'd ("No such Bot.") -- black takeover screen
// (QA-verified on emulator 1.17.82 against the live API).
export function imgUrl(path) {
  const { base, token } = conf();
  const sep = String(path).includes('?') ? '&' : '?';
  const t = encodeURIComponent(token || '');
  return base + path + sep + 'token=' + t + '&_token=' + t;
}
function dotColor(s) {
  if (s === 'ok' || s === 'running' || s === 'done') return C.ok;
  if (s === 'error') return C.bad;
  if (s === 'denied' || s === 'blocked' || s === 'waiting_approval' || s === 'pending') return C.warn;
  return C.muted;
}
export function stateOf(busy, id) {
  const st = busy && busy[id];
  if (!st) return { key: 'idle', label: '', chip: null };
  if (st.status === 'waiting_approval') return { key: 'wait', label: 'needs you', chip: [W.chipWait, C.warn] };
  return { key: 'work', label: st.status === 'retrying' ? 'retrying' : 'working', chip: [W.chipWork, C.work] };
}

// ---------------------------------------------------------------- sheet style
const W = StyleSheet.create({
  screen: { flex: 1, backgroundColor: C.bg },
  body: { flex: 1, backgroundColor: C.bg },
  // -- topbar
  tb: { flexDirection: 'row', alignItems: 'center', gap: 8, paddingHorizontal: 14, backgroundColor: '#FFFFFF', borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: C.line },
  tbTitle: { flex: 1, color: C.text, fontSize: 21, fontWeight: '800', letterSpacing: -0.5 },
  tbChip: { flex: 1, flexDirection: 'row', alignItems: 'center', gap: 8 },
  tbChipBox: { flexDirection: 'row', alignItems: 'center', gap: 6, backgroundColor: C.panel2, borderRadius: 999, paddingLeft: 3, paddingRight: 12, paddingVertical: 3 },
  tbChipT: { color: C.text, fontSize: 15, fontWeight: '700', flexShrink: 1 },
  dot: { width: 10, height: 10, borderRadius: 5, backgroundColor: C.ok },
  dotOff: { backgroundColor: C.bad },
  hbtn: {
    width: 38, height: 38, borderRadius: 999, backgroundColor: C.panel,
    alignItems: 'center', justifyContent: 'center', flex: 0,
  },
  hbtnFill: { backgroundColor: C.primary },
  hbtnT: { fontSize: 19, color: C.text, marginTop: -2, fontWeight: '600' },
  hbtnTF: { color: '#ffffff' },
  avatarBtn: { width: 38, height: 38, borderRadius: 999, backgroundColor: C.primarySoft, alignItems: 'center', justifyContent: 'center', borderWidth: 1, borderColor: C.primaryBorder },
  avatarT: { fontSize: 13, fontWeight: '800', color: C.primary },
  // -- shared bits
  section: { color: C.text, fontSize: 16.5, fontWeight: '800', letterSpacing: -0.2, marginHorizontal: 18, marginTop: 18, marginBottom: 10 },
  card: { backgroundColor: C.card, borderColor: C.line, borderWidth: 1, borderRadius: C.radiusL, padding: 14, marginHorizontal: 14, marginBottom: 10 },
  pillBtn: { backgroundColor: C.panel, borderRadius: 999, paddingHorizontal: 14, paddingVertical: 7, alignItems: 'center' },
  pillBtnT: { color: C.text, fontSize: 13, fontWeight: '700' },
  wideBlack: { backgroundColor: C.primary, borderRadius: 999, paddingVertical: 12, paddingHorizontal: 20, alignItems: 'center', justifyContent: 'center' },
  wideBlackT: { color: C.onSolid, fontWeight: '800', fontSize: 15 },
  input: { backgroundColor: C.panel, borderRadius: 14, color: C.text, paddingHorizontal: 14, paddingVertical: 11, fontSize: 15 },
  rowInput: { backgroundColor: C.panel, borderRadius: 12, color: C.text, paddingHorizontal: 11, paddingVertical: 9, fontSize: 14, flex: 1 },
  chip: { fontSize: 11, paddingVertical: 2, paddingHorizontal: 9, borderRadius: 999, backgroundColor: C.panel2, color: C.muted, fontWeight: '600', overflow: 'hidden' },
  chipWork: { backgroundColor: '#e7f0ff', color: C.work },
  chipWait: { backgroundColor: C.warnSoft, color: C.warn },
  muted: { color: C.muted, fontSize: 13 },
  mutedC: { color: C.muted, fontSize: 13, textAlign: 'center', padding: 24 },
  // -- list rows (bots / inbox / actions): card-like rows with breathing room
  grow: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 14, paddingVertical: 12, marginHorizontal: 14, marginBottom: 8, backgroundColor: C.card, borderWidth: 1, borderColor: C.line, borderRadius: C.radiusL },
  gName: { color: C.text, fontSize: 15, fontWeight: '700' },
  gSub: { color: C.muted, fontSize: 12.5, marginTop: 1 },
  gTime: { color: C.faint, fontSize: 11.5, fontWeight: '600' },
  pillRow: { flexDirection: 'row', alignItems: 'center' },
  // -- tab sheet
  scrim: { flex: 1, backgroundColor: 'rgba(17,17,17,.32)' },
  sheet: { backgroundColor: C.bg, borderTopLeftRadius: 24, borderTopRightRadius: 24, paddingBottom: 6, maxHeight: '82%' },
  grip: { width: 40, height: 4, borderRadius: 2, backgroundColor: '#d8d8d6', alignSelf: 'center', marginTop: 6, marginBottom: 8 },
  tabRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', borderBottomWidth: 1, borderColor: C.line, paddingHorizontal: 22, paddingVertical: 14 },
  tabLbl: { color: C.text, fontSize: 16, fontWeight: '600' },
  tabLblOn: { fontWeight: '800' },
  tabTick: { color: C.muted, fontSize: 15, fontWeight: '800' },
  badge: { backgroundColor: C.bad, color: '#ffffff', borderRadius: 999, overflow: 'hidden', paddingHorizontal: 8, paddingVertical: 1, fontSize: 12, fontWeight: '700' },
  dangerT: { color: C.bad },
  // -- banner / tiles (home)
  banner: { backgroundColor: '#F2F6FF', borderColor: C.primaryBorder, borderWidth: 1, borderRadius: C.radiusL, padding: 13, marginHorizontal: 14, marginBottom: 12, flexDirection: 'row', gap: 10, alignItems: 'center' },
  bannerB: { color: C.primary, fontWeight: '800', fontSize: 15 },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 10, marginHorizontal: 14, marginBottom: 10 },
  tile: { flexGrow: 1, width: '47.6%', backgroundColor: C.card, borderColor: 'transparent', borderWidth: 0, borderRadius: C.radiusL, padding: 14, minHeight: 104, justifyContent: 'space-between' },
  tileCap: { color: C.muted, fontSize: 12, fontWeight: '700', marginBottom: 4 },
  tileVal: { color: C.text, fontSize: 28, fontWeight: '800', letterSpacing: -0.8 },
  tileSub: { color: C.faint, fontSize: 11.5, marginTop: 4, fontWeight: '600' },
  teamCard: { flexGrow: 1, width: '47.6%', backgroundColor: C.card, borderColor: C.line, borderWidth: 1, borderRadius: C.radiusL, padding: 12, flexDirection: 'row', gap: 10, alignItems: 'center' },
  teamEmoji: { width: 38, height: 38, borderRadius: 13, backgroundColor: C.panel, alignItems: 'center', justifyContent: 'center', fontSize: 20 },
  teamName: { color: C.text, fontWeight: '700', fontSize: 13.5, flexShrink: 1 },
  teamJob: { color: C.muted, fontSize: 11.5, flexShrink: 1 },
  appCard: { backgroundColor: '#F2F6FF', borderColor: C.primaryBorder, borderWidth: 1, borderRadius: C.radius, padding: 12, marginHorizontal: 14, marginBottom: 8 },
  appSummary: { color: C.text, fontSize: 13.5, fontWeight: '700' },
  appMeta: { color: C.muted, fontSize: 12, marginTop: 2 },
  feedRow: { flexDirection: 'row', gap: 9, paddingHorizontal: 18, paddingVertical: 9, borderBottomWidth: 0 },
  feedDot: { width: 7, height: 7, borderRadius: 4, marginTop: 6 },
  feedWho: { color: C.text, fontSize: 12.5, fontWeight: '700', marginBottom: 1 },
  feedWhen: { color: C.faint, fontSize: 11.5, marginTop: 1 },
  // -- approval card buttons
  abtn: { backgroundColor: C.panel2, borderRadius: 999, paddingHorizontal: 12, paddingVertical: 7, alignItems: 'center' },
  abtnP: { backgroundColor: C.solid },
  abtnT: { color: C.text, fontSize: 12.5, fontWeight: '700' },
  abtnPT: { color: C.onSolid },
  // -- inbox tabs
  ibTab: { flex: 1, paddingVertical: 8, alignItems: 'center', borderBottomWidth: 2, borderBottomColor: 'transparent' },
  ibTabOn: { borderBottomColor: C.solid },
  ibTabT: { color: C.muted, fontSize: 13, fontWeight: '600' },
  ibTabTOn: { color: C.text },
  // -- timeline
  tlChip: { flexDirection: 'row', alignItems: 'center', gap: 6, paddingHorizontal: 10, paddingVertical: 7, borderWidth: 1, borderColor: C.line, borderRadius: 999, backgroundColor: C.bg, marginBottom: 6 },
  tlChipT: { color: C.muted, fontSize: 12, fontWeight: '600' },
  tlRow: { flexDirection: 'row', gap: 8, paddingHorizontal: 16, paddingVertical: 8, borderBottomWidth: 1, borderColor: C.line },
  tlDot: { width: 6, height: 6, borderRadius: 3, marginTop: 9 },
  tlWho: { color: C.text, fontSize: 12, fontWeight: '600', marginBottom: 1 },
  tlWhen: { color: C.muted, fontSize: 11, marginTop: 1 },
  tlErr: { color: C.bad, fontSize: 11, marginTop: 2, fontFamily: 'monospace' },
  // -- computer
  cpCard: { width: '100%', backgroundColor: C.card, borderColor: C.line, borderWidth: 1, borderRadius: C.radiusL, padding: 14 },
  cpThumb: { backgroundColor: C.panel, borderRadius: 12, height: 100, marginBottom: 8, alignItems: 'center', justifyContent: 'center', overflow: 'hidden' },
  cpNo: { color: C.muted, fontSize: 11, textAlign: 'center', paddingHorizontal: 6 },
  mono: { fontFamily: 'monospace', fontSize: 12, color: C.text },
  // -- screen takeover
  screenBar: { flexDirection: 'row', alignItems: 'center', gap: 6, paddingHorizontal: 10, paddingVertical: 8, backgroundColor: C.bg },
  screenWrap: { flex: 1, backgroundColor: '#000', alignItems: 'center' },
  pillInput: { flex: 1, minWidth: 0, backgroundColor: '#ffffff', borderRadius: 12, borderWidth: 1, borderColor: C.line, color: C.text, paddingHorizontal: 10, paddingVertical: 7, fontSize: 13 },
  wide: { alignSelf: 'stretch', marginHorizontal: 14, marginVertical: 10 },
  // ---------------------------------------------------------------- muse
  museHeader: { alignItems: 'center', paddingTop: 10, paddingHorizontal: 16, marginBottom: 14 },
  museAvatar: { width: 72, height: 72, borderRadius: 36, backgroundColor: C.panel2, alignItems: 'center', justifyContent: 'center', marginBottom: 10 },
  museAvatarT: { fontSize: 26 },
  museName: { color: C.text, fontSize: 22, fontWeight: '800', marginBottom: 2 },
  museStatus: { flexDirection: 'row', alignItems: 'center', gap: 6, color: C.ok, fontSize: 13, fontWeight: '700', marginBottom: 14 },
  museDot: { width: 8, height: 8, borderRadius: 4, backgroundColor: C.ok },
  museActionRow: { flexDirection: 'row', gap: 10, marginBottom: 14 },
  museActionBtn: { flex: 1, flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 6, backgroundColor: C.panel2, borderRadius: 14, paddingVertical: 10, borderWidth: 1, borderColor: C.line },
  museActionIcon: { fontSize: 16 },
  museActionT: { color: C.muted, fontSize: 11, fontWeight: '600', marginTop: 2 },
  museSection: { color: C.muted, fontSize: 13, fontWeight: '700', marginHorizontal: 16, marginTop: 4, marginBottom: 10 },
  museCard: { backgroundColor: C.bg, borderColor: C.line, borderWidth: 1, borderRadius: 20, padding: 16, marginHorizontal: 16, marginBottom: 12 },
  museCardRow: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  museIconBox: { width: 48, height: 48, borderRadius: 12, backgroundColor: C.panel2, alignItems: 'center', justifyContent: 'center', marginRight: 2 },
  museIcon: { fontSize: 22 },
  museTitle: { color: C.text, fontSize: 15, fontWeight: '700', minWidth: 0 },
  museSub: { color: C.muted, fontSize: 12, marginTop: 2, lineHeight: 17 },
  museDetails: { color: C.ok, fontSize: 12, fontWeight: '700', marginTop: 10 },
  museBtnRow: { gap: 10, marginTop: 12 },
  museBtnPrimary: { flex: 1, backgroundColor: '#1f4ed8', borderRadius: 14, paddingVertical: 12, alignItems: 'center', justifyContent: 'center' },
  museBtnPrimaryT: { color: '#ffffff', fontWeight: '800', fontSize: 15 },
  museBtnGhost: { flex: 1, backgroundColor: '#f0f0ef', borderRadius: 14, paddingVertical: 12, alignItems: 'center', justifyContent: 'center', borderWidth: 1, borderColor: C.line },
  museBtnGhostT: { color: C.text, fontWeight: '700', fontSize: 14 },
  museBtnRow2: { flexDirection: 'row', gap: 10, marginTop: 8 },
  museBtnGhost2: { flex: 1, backgroundColor: '#f0f0ef', borderRadius: 14, paddingVertical: 12, alignItems: 'center', justifyContent: 'center' },
  museBtnGhost2T: { color: C.text, fontWeight: '700', fontSize: 13 },
  museHistoryItem: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 10, borderBottomWidth: 1, borderColor: C.line },
  museHistoryIcon: { width: 40, height: 40, borderRadius: 10, backgroundColor: C.panel2, alignItems: 'center', justifyContent: 'center', fontSize: 18 },
  museHistoryText: { flex: 1, minWidth: 0 },
  museHistoryTitle: { color: C.text, fontSize: 14, fontWeight: '600', minWidth: 0 },
  museHistorySub: { color: C.muted, fontSize: 11, marginTop: 1 },
  museHistoryRight: { color: C.muted, fontSize: 11, fontWeight: '600' },
  museIdeaItem: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 10, borderBottomWidth: 1, borderColor: C.line },
  museGoalRow: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 10, borderBottomWidth: 1, borderColor: C.line },
  museGoalToggle: { width: 44, height: 24, borderRadius: 12, backgroundColor: C.panel2, alignItems: 'center', justifyContent: 'center', borderWidth: 1, borderColor: C.line },
  museGoalToggleOn: { backgroundColor: C.ok, borderColor: C.ok },
  museShowMore: { color: C.ok, fontSize: 12, fontWeight: '700', marginTop: 6 },
  financeCard: { backgroundColor: '#1f4ed8', borderRadius: 20, padding: 16, marginHorizontal: 16, marginBottom: 12 },
  financeCardVal: { color: '#ffffff', fontSize: 28, fontWeight: '800' },
  financeCardCap: { color: 'rgba(255,255,255,.7)', fontSize: 12, fontWeight: '600' },
  financeCardSub: { color: 'rgba(255,255,255,.5)', fontSize: 11, marginTop: 2 },
});

// ---------------------------------------------------------------- top bar
export function WebTopBar({ title, showBack, onBack, conn, showSearch, onSearch, showNew, onNew, account, onAvatar, botForTitle }) {
  const ins = useSafeAreaInsets();
  return (
    <View style={[W.tb, { paddingTop: (ins.top || 0) + 8, paddingBottom: 8 }]}>
      {showBack ? (
        <Pressable onPress={typeof onBack === 'function' ? onBack : appBackHandler} hitSlop={12} style={[W.hbtn, { width: 44, height: 44, flexShrink: 0 }]} accessibilityRole="button" accessibilityLabel="Go back">
          <Icon name="back" size={19} color={C.text} width={2.4} />
        </Pressable>
      ) : null}
      {botForTitle ? (
        <Pressable style={W.tbChip} onLongPress={onAvatar} delayLongPress={500}>
          <View style={W.tbChipBox}>
            <Avatar bot={botForTitle} size={26} />
            <Text style={W.tbChipT} numberOfLines={1}>{botForTitle.name}</Text>
          </View>
        </Pressable>
      ) : (
        <Text style={W.tbTitle} numberOfLines={1}>{title || ''}</Text>
      )}
      <View style={[W.dot, !conn && W.dotOff]} />
      {showSearch ? (
        <Pressable onPress={onSearch} hitSlop={6} style={({ pressed }) => [W.hbtn, pressed && { opacity: .8 }]}>
          <Icon name="search" size={19} color={C.text} width={2.2} />
        </Pressable>
      ) : null}
      {showNew ? (
        <Pressable onPress={onNew} hitSlop={6} style={({ pressed }) => [W.hbtn, W.hbtnFill, pressed && { opacity: .85 }]}>
          <Icon name="plus" size={19} color="#ffffff" width={2.6} />
        </Pressable>
      ) : null}
      <Pressable onPress={onAvatar} hitSlop={6} style={({ pressed }) => [W.avatarBtn, pressed && { opacity: .85 }]}>
        <Text style={W.avatarT}>{initials(account)}</Text>
      </Pressable>
    </View>
  );
}

// ---------------------------------------------------------------- tab sheet
export const TABS = [
  ['home', 'Home'],
  ['bots', 'Bots'],
  ['inbox', 'Inbox'],
  ['computer', 'Computer'],
  ['skills', 'Skills'],
  ['routines', 'Routines'],
  ['marketplace', 'Marketplace'],
  ['plugins', 'Plugins'],
  ['usage', 'Usage'],
  ['swarm', 'Swarm'],
  ['workflow', 'Workflow'],
  ['analytics', 'Analytics'],
  ['webhooks', 'Webhooks'],
  ['homeproxy', 'Home connection'],
  ['library', 'Library'],
  ['memory', 'Memory'],
  ['set', 'Settings'],
  ['control', 'Control'],
  ['search', 'Search everything'],
];
const TAB_SECTIONS = [
  ['Your workspace', ['home', 'bots', 'inbox', 'search']],
  ['Work', ['work', 'goals', 'timeline', 'routines', 'workflow', 'swarm']],
  ['Connections', ['plugins', 'marketplace', 'skills', 'providers', 'computer', 'webhooks', 'homeproxy', 'library']],
  ['Insights & account', ['memory', 'usage', 'analytics', 'notifications', 'audit', 'set', 'control']],
];
const TAB_LABELS = Object.fromEntries(TABS.map(([k, v]) => [k, v]));
TAB_LABELS.work = 'Work overview';
TAB_LABELS.admin = 'Admin centre';
TAB_LABELS['admin-engineering'] = 'Engineering bot';
TAB_LABELS['admin-users'] = 'Users & access';
TAB_LABELS['admin-settings'] = 'Admin settings';
export function TabSheet({ open, tab, inboxBadge, onGo, onClose, initial, tabs, isAdmin = false }) {
  const ins = useSafeAreaInsets();
  if (!initial && !open) return null;
  const sections = tabs ? [['More', tabs.map(([k]) => k)]] : [...TAB_SECTIONS, ...(isAdmin ? [['Admin', ['admin', 'admin-engineering', 'admin-users', 'admin-settings']]] : [])];
  return (
    <Modal transparent visible={open} animationType="slide" onRequestClose={onClose}>
      <View style={{ flex: 1 }}>
        <Pressable style={W.scrim} onPress={onClose} />
        <View style={[W.sheet, { paddingBottom: 6 + (ins.bottom || 0) }]}>
          <View style={W.grip} collapsable={false} />
          <ScrollView keyboardShouldPersistTaps="handled" showsVerticalScrollIndicator={false} style={{ maxHeight: '82%' }}>
            {sections.map(([heading, keys]) => <View key={heading}>
              <Text style={{ color: C.muted, fontSize: 11, fontWeight: '800', letterSpacing: .5, paddingHorizontal: 14, paddingTop: 14, paddingBottom: 4 }}>{heading.toUpperCase()}</Text>
              {keys.map((k) => {
                const on = tab === k || (k === 'bots' && tab === 'chat');
                return <Pressable key={k} onPress={() => onGo(k)} style={({ pressed }) => [W.tabRow, pressed && { opacity: .85 }]}>
                  <Text style={[W.tabLbl, on && W.tabLblOn]}>{TAB_LABELS[k] || k}</Text>
                  <View style={{ flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                    {k === 'inbox' && !!inboxBadge && <Text style={W.badge} collapsable={false}>{String(inboxBadge)}</Text>}
                  </View>
                </Pressable>;
              })}
            </View>)}
            <Pressable onPress={() => onGo('signout')} style={({ pressed }) => [W.tabRow, { borderBottomWidth: 0 }, pressed && { opacity: .85 }]}>
              <Text style={[W.tabLbl, W.dangerT]}>Sign out</Text>
            </Pressable>
          </ScrollView>
        </View>
      </View>
    </Modal>
  );
}

export function WorkHub({ onMenu, onGo }) {
  const [counts, setCounts] = useState({ approvals: 0, goals: 0, routines: 0 });
  useEffect(() => {
    let live = true;
    Promise.allSettled([
      api('/api/approvals?status=waiting_approval&limit=100'),
      api('/api/goals'),
      api('/api/routines'),
    ]).then(([a, g, r]) => {
      if (!live) return;
      const rows = (x) => Array.isArray(x) ? x : (x && (x.items || x.goals || x.routines || [])) || [];
      setCounts({ approvals: rows(a.value).length, goals: rows(g.value).filter((x) => !['done', 'completed'].includes(x.status)).length, routines: rows(r.value).length });
    });
    return () => { live = false; };
  }, []);
  const items = [
    ['goals', 'Goals', 'Track outcomes and long-running work', 'target'],
    ['timeline', 'Tasks & activity', 'Review recent runs, results, and failures', 'tasks'],
    ['routines', 'Routines', 'Schedule recurring work', 'refresh'],
    ['workflow', 'Workflows', 'Build repeatable multi-step processes', 'workflow'],
    ['swarm', 'Agent teams', 'Coordinate bots on larger jobs', 'users'],
    ['inbox', 'Approvals', 'Review actions waiting for your decision', 'check'],
  ];
  return <View style={{ flex: 1, backgroundColor: C.bg }}>
    <WebTopBar title="Work" onMenu={onMenu} />
    <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ padding: 16, paddingBottom: 32 }}>
      <Text style={{ color: C.text, fontSize: 23, fontWeight: '900', marginBottom: 4 }}>Your work, in one place</Text>
      <Text style={{ color: C.muted, fontSize: 13, marginBottom: 16 }}>Goals, tasks, schedules, and approvals.</Text>
      {items.map(([key, title, subtitle, icon]) => <Pressable key={key} onPress={() => onGo(key)} style={({ pressed }) => [W.card, { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 14, marginBottom: 9, opacity: pressed ? .82 : 1 }]}>
        <View style={{ width: 38, height: 38, borderRadius: 13, alignItems: 'center', justifyContent: 'center', backgroundColor: C.primarySoft }}><Icon name={icon} size={19} color={C.primary} /></View>
        <View style={{ flex: 1 }}><Text style={{ color: C.text, fontSize: 14, fontWeight: '800' }}>{title}{key === 'inbox' && counts.approvals ? ' · ' + counts.approvals + ' waiting' : ''}</Text><Text style={{ color: C.muted, fontSize: 12, marginTop: 2 }}>{subtitle}{key === 'goals' && counts.goals ? ' · ' + counts.goals + ' active' : key === 'routines' && counts.routines ? ' · ' + counts.routines + ' configured' : ''}</Text></View>
        <Icon name="chevron" size={16} color={C.muted} />
      </Pressable>)}
    </ScrollView>
  </View>;
}

// ---------------------------------------------------------------- bots list
export function BotsList({ bots, groups, templates, busy, onOpen, onOpenGroup, onHire, onNew, onDecideHidden, onBotLong, conn, account, onAvatar }) {
  const [q, setQ] = useState('');
  const [searchOpen, setSearchOpen] = useState(false);
  const job = (b) => b.job || 'No job yet';
  const visible = (bots || []).filter((b) => !b.archived && !b.hidden);
  const hidden = (bots || []).filter((b) => b.hidden);
  const ql = q.trim().toLowerCase();
  const filtered = ql
    ? visible.filter((b) => String(b.name + ' ' + job(b)).toLowerCase().includes(ql))
    : visible;
  const sorted = filtered.slice().sort((a, b) => ((b.pinned ? 1 : 0) - (a.pinned ? 1 : 0)));
  const busyIds = Object.keys(busy || {});
  const busyBots = visible.filter((b) => busyIds.includes(b.id));
  const favs = (busyBots.length ? busyBots : visible.slice(0, 6)).slice(0, 6);
  const groupList = (groups || []).filter((g) => g && g.id);

  const SORT_TIME = (b) => b.updated_at || b.created_at || 0;
  const featured = visible.find((b) => b.pinned) || busyBots[0] || visible[0] || null;
  const idleCount = Math.max(0, visible.length - busyBots.length);
  const [filter, setFilter] = useState('all');
  const filterChips = [
    { key: 'all', label: 'All ' + visible.length },
    { key: 'active', label: 'Active ' + busyBots.length },
    { key: 'idle', label: 'Idle ' + idleCount },
  ];
  const chipRow = (
    <View style={{ flexDirection: 'row', gap: 8, paddingHorizontal: 18, marginTop: 12, marginBottom: 4 }}>
      {filterChips.map((fc) => {
        const on = filter === fc.key;
        return (
          <Pressable key={fc.key} onPress={() => setFilter(fc.key)}
            style={({ pressed }) => [{
              backgroundColor: on ? C.primary : 'transparent', borderWidth: 1.4,
              borderColor: on ? C.primary : C.line, borderRadius: 999,
              paddingHorizontal: 14, paddingVertical: 7, opacity: pressed ? 0.9 : 1,
            }]}>
            <Text style={{ color: on ? '#fff' : C.muted, fontSize: 12.5, fontWeight: on ? '800' : '600' }}>{fc.label}</Text>
          </Pressable>
        );
      })}
    </View>
  );
  const featCard = featured ? (
    <Card onPress={() => onOpen(featured)} style={{
      marginHorizontal: 14, marginBottom: 10, padding: 14, flexDirection: 'row', alignItems: 'center', gap: 12,
      backgroundColor: '#F2F6FF', borderColor: C.primaryBorder,
    }}>
      <Avatar bot={featured} size={54} badge={busyIds.includes(featured.id)} />
      <View style={{ flex: 1, minWidth: 0 }}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
          <Text style={{ color: C.text, fontSize: 16.5, fontWeight: '800', letterSpacing: -0.2 }} numberOfLines={1}>{featured.name}</Text>
          <Chip label="Featured" tint="live" />
        </View>
        <Text style={{ color: C.muted, fontSize: 12.5, marginTop: 3 }} numberOfLines={2}>{featured.job || job(featured) || 'Agent'}</Text>
      </View>
      <View style={{ width: 34, height: 34, borderRadius: 17, backgroundColor: C.primary, alignItems: 'center', justifyContent: 'center' }}>
        <Icon name="chevron" size={17} color="#fff" width={2.4} />
      </View>
    </Card>
  ) : null;
  const stateTint = (key) => key === 'work' ? 'live' : key === 'wait' ? 'warn' : 'soft';
  const botRow = (b) => {
    const s = stateOf(busy, b.id);
    return (
      <Pressable key={b.id} onPress={() => onOpen(b)} onLongPress={() => onBotLong(b)} delayLongPress={400}
        style={({ pressed }) => [W.grow, pressed && { backgroundColor: C.panel }]}>
        <Avatar bot={b} size={46} badge={s.key === 'work' || s.key === 'wait'} />
        <View style={{ flex: 1, minWidth: 0 }}>
          <View style={{ flexDirection: 'row', alignItems: 'center', gap: 7 }}>
            <Text style={W.gName} numberOfLines={1}>{b.name}</Text>
            {b.pinned ? <Chip label="Pinned" tint="soft" /> : null}
          </View>
          <Text style={W.gSub} numberOfLines={1}>{job(b)}</Text>
        </View>
        <View style={{ alignItems: 'flex-end', gap: 5 }}>
          {s.chip ? <Chip label={s.label} tint={stateTint(s.key)} /> : <Chip label="Idle" tint="soft" />}
          <View style={{ flexDirection: 'row', alignItems: 'center', gap: 5 }}>
            <Text style={W.gTime}>{humanTime(b.updated_at)}</Text>
            <Icon name="chevron" size={14} color={C.faint} width={2.2} />
          </View>
        </View>
      </Pressable>
    );
  };
  const filterable = filter === 'active' ? busyBots : filter === 'idle' ? visible.filter((b) => !busyIds.includes(b.id))
    : featured ? sorted.filter((b) => b.id !== featured.id) : sorted;
  const empty = (!bots || !bots.length) ? (
    <View style={{ alignItems: 'center', padding: 40, gap: 6 }}>
      <Text style={{ color: C.text, fontSize: 20, fontWeight: '800' }}>Meet your first Bot</Text>
      <Text style={W.mutedC}>Bots you create show up here.</Text>
      <Pressable onPress={onNew} style={[W.wideBlack, { paddingHorizontal: 24 }]}>
        <Text style={W.wideBlackT}>Create a Bot</Text>
      </Pressable>
    </View>
  ) : !sorted.length && !!ql ? (
    <Text style={W.mutedC}>No Bots match "{q}".</Text>
  ) : null;
  const tpl = [
    <View key="sect-tpl" style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', paddingHorizontal: 16, marginTop: 14, marginBottom: 6 }}>
      <Text style={[W.section, { marginHorizontal: 0, marginTop: 0, marginBottom: 0 }]}>Ready-made Bots</Text>
    </View>,
  ];
  const tplRows = (templates || []).map((t) => (
    <Pressable key={t.id} onPress={() => onHire(t.id)} style={({ pressed }) => [W.grow, pressed && { backgroundColor: C.panel }]}>
      <View style={[W.teamEmoji, { width: 44, height: 44, borderRadius: 14 }]}>
        <Text style={{ fontSize: 20 }}>{t.emoji || '✨'}</Text>
      </View>
      <View style={{ flex: 1, minWidth: 0 }}>
        <Text style={W.gName} numberOfLines={1}>{t.name}</Text>
        <Text style={W.gSub} numberOfLines={1}>{t.blurb || t.job}</Text>
      </View>
      <View style={[W.pillBtn, { backgroundColor: C.soft }]}>
        <Text style={W.pillBtnT}>Add</Text>
      </View>
    </Pressable>
  ));
  return (
    <View style={W.screen}>
      <WebTopBar title="Bots" conn={conn} showNew onNew={onNew} account={account} onAvatar={onAvatar} />
      <View style={{ paddingHorizontal: 14, paddingTop: 12 }}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 9, backgroundColor: C.panel, borderRadius: 999, paddingHorizontal: 14, paddingVertical: 11 }}>
          <Icon name="search" size={17} color={C.faint} width={2.2} />
          <TextInput
            value={q}
            onChangeText={setQ}
            placeholder="Search bots…"
            placeholderTextColor={C.faint}
            autoCorrect={false}
            style={{ flex: 1, color: C.text, fontSize: 14.5, fontWeight: '500', padding: 0 }}
          />
          {!!q ? (
            <Pressable onPress={() => setQ('')} hitSlop={6}>
              <Text style={{ color: C.faint, fontSize: 13, fontWeight: '700' }}>Clear</Text>
            </Pressable>
          ) : null}
        </View>
      </View>
      {chipRow}
      <FlatList
        data={[]}
        renderItem={null}
        ListEmptyComponent={
          <View>
            {empty}
            {filter === 'all' && !ql ? featCard : null}
            {filterable.map((b) => botRow(b))}
            {filter !== 'all' && !filterable.length ? (
              <Text style={W.mutedC}>{filter === 'active' ? 'No Bots are working right now.' : 'No idle Bots.'}</Text>
            ) : null}
            {!!filterable.length ? <View style={{ height: 12 }} /> : null}
            {groupList.length > 0 ? (
              <View>
                <SectionHead title="Group chats" />
                {groupList.map((g) => (
                  <Pressable key={g.id} onPress={() => onOpenGroup(g)} style={({ pressed }) => [W.grow, pressed && { backgroundColor: C.panel }]}>
                    <View style={[W.teamEmoji, { width: 46, height: 46, borderRadius: 15 }]}>
                      <Icon name="inbox" size={20} color={C.muted} width={2} />
                    </View>
                    <View style={{ flex: 1, minWidth: 0 }}>
                      <Text style={W.gName} numberOfLines={1}>{g.name}</Text>
                      <Text style={W.gSub} numberOfLines={1}>{(g.member_names || g.members || []).join(', ')}</Text>
                      <Text style={[W.gSub, { fontSize: 10.5 }]} numberOfLines={1}>{(g.members || []).map((id, i) => { const role = (g.roles || {})[id] || (id === g.lead_bot ? 'lead' : 'member'); return ((g.member_names || [])[i] || id) + ' · ' + role; }).join('   ')}</Text>
                    </View>
                    <Icon name="chevron" size={15} color={C.faint} width={2.2} />
                  </Pressable>
                ))}
              </View>
            ) : null}
            {!ql ? tpl.concat(tplRows) : null}
            {hidden.length > 0 ? (
              <View>
                <SectionHead title={'Hidden Bots (' + hidden.length + ')'} />
                {hidden.map((b) => (
                  <Pressable key={b.id} style={W.grow}>
                    <Avatar bot={b} size={46} />
                    <View style={{ flex: 1, minWidth: 0 }}>
                      <Text style={W.gName}>{b.name}</Text>
                      <Text style={W.gSub}>Hidden from your team</Text>
                    </View>
                    <Pressable onPress={() => onDecideHidden && onDecideHidden(b)}>
                      <Chip label="Unhide" tint="live" />
                    </Pressable>
                  </Pressable>
                ))}
              </View>
            ) : null}
          </View>
        }
        keyExtractor={() => 'static'}
      />
    </View>
  );
}
// splitter keeps row & section order: pinned/grouped/segments of Bots list
function splitBots({ sorted, botRow, q }) {
  if (!sorted.length) return null;
  // botRow is a plain function returning elements (key on the root) — using it
  // as a component type would remount every row on each busy-state tick.
  return sorted.map((b) => botRow(b));
}

// ---------------------------------------------------------------- home
export function HomeView({ bots, busy, apps, onOpen, onOpenThread, conn, account, onAvatar, onBack, onSearch, onGoView }) {
  const [us, setUs] = useState(null);
  const [acts, setActs] = useState([]);
  const [brief, setBrief] = useState(null);
  const [pinnedSpaces, setPinnedSpaces] = useState([]);
  const ins = useSafeAreaInsets();
  const load = useCallback(async () => {
    try {
      setUs(await api('/api/usage'));
    } catch (e) { /* ignore */ }
    try { const d = await api('/api/actions?limit=8'); setActs(Array.isArray(d) ? d : (d.actions || [])); } catch (e) { /* ignore */ }
    try { setBrief(await api('/api/briefing')); } catch (e) { /* ignore */ }
    try { const d = await api('/api/spaces'); setPinnedSpaces((d.spaces || []).filter((space) => !!space.pinned).slice(0, 3)); } catch (e) { /* no saved Spaces yet */ }
  }, []);
  // 15s polling burned battery and hammered the server; the SSE stream already
  // pushes live changes, so this is just a slow safety-net refresh.
  useEffect(() => { load(); const t = setInterval(load, 60000); return () => clearInterval(t); }, [load]);
  const workingIds = Object.keys(busy || {});
  const workingBots = (bots || []).filter((b) => workingIds.includes(b.id));
  const tok = us && (us.total_tokens || us.total);
  const limit = us && us.limit;
  const firstName = (String(account || 'there').split('@')[0] || 'there');
  const niceName = firstName.charAt(0).toUpperCase() + firstName.slice(1);
  const filesRecent = acts.filter((a) => a.tool === 'fs_write' || a.tool === 'fs_move').length;
  const hour = new Date().getHours();
  const greeting = hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening';
  const savedApps = (apps || []).filter((a) => a.status !== 'resolved');
  return (
    <View style={W.screen}>
      <WebTopBar title="Home" showBack onBack={onBack} conn={conn} showSearch onSearch={onSearch}
        account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30 + (ins.bottom || 0) }} showsVerticalScrollIndicator={false}>
        {/* Hero greeting */}
        <Card style={{
          marginHorizontal: 14, marginTop: 14, padding: 0, backgroundColor: C.primary,
          borderColor: 'transparent', borderRadius: C.radiusXL, overflow: 'hidden', shadowOpacity: 0.16,
        }}>
          <View style={{ padding: 18, flexDirection: 'row', alignItems: 'center' }}>
            <View style={{ flex: 1, minWidth: 0 }}>
              <Text style={{ color: '#E8F0FE', fontSize: 13, fontWeight: '800' }}>{greeting}, {niceName.split(' ')[0]}</Text>
              <Text style={{ color: '#fff', fontSize: 23, fontWeight: '800', letterSpacing: -0.5, marginTop: 2 }}>{niceName}</Text>
              <Text style={{ color: '#C7DBFF', fontSize: 12.5, marginTop: 5 }} numberOfLines={2}>
                {workingBots.length ? `${workingBots.length} agent${workingBots.length === 1 ? '' : 's'} working right now — ${workingBots.map((b) => b.name).slice(0, 2).join(' and ')}${workingBots.length > 2 ? ' and more' : ''}.`
                  : savedApps.length ? `${savedApps.length} task${savedApps.length === 1 ? '' : 's'} waiting for your approval.`
                  : 'All agents idle. Everything under control.'}
              </Text>
            </View>
            {workingBots.length ? (
              <View style={{ width: 52, height: 52, borderRadius: 16, backgroundColor: 'rgba(255,255,255,0.18)', alignItems: 'center', justifyContent: 'center' }}>
                <View style={{ width: 12, height: 12, borderRadius: 6, backgroundColor: '#7CF7C4' }} />
              </View>
            ) : (
              <View style={{ width: 52, height: 52, borderRadius: 16, backgroundColor: 'rgba(255,255,255,0.18)', alignItems: 'center', justifyContent: 'center' }}>
                <Icon name="bots" size={26} color="rgba(255,255,255,0.9)" width={2.6} />
              </View>
            )}
          </View>
        </Card>
        {/* Metric tiles */}
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 10, marginHorizontal: 14, marginTop: 12 }}>
          <StatTile tint="violet" caption="Tasks today" value={String(workingBots.length + savedApps.length)}
            sub={(workingBots.length + savedApps.length) > 0 ? 'in motion' : 'quiet'} />
          <StatTile tint="blue" caption="Files written" value={String(filesRecent)} sub="recent" />
          <StatTile tint="green" caption="Tokens this week" value={tok ? shortNum(tok) : '0'}
            sub={limit ? Math.min(999, Math.round((Number(tok) || 0) / (Number(limit) || 1) * 100)) + '% of limit' : null} />
          <StatTile tint="orange" caption="Needs attention" value={String(savedApps.length)}
            sub={savedApps.length ? 'open the inbox' : 'all clear'} />
        </View>
        {!!(brief && brief.priority_items && brief.priority_items.length) && (
          <View style={{ marginTop: 12 }}>
            <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', paddingHorizontal: 14, marginBottom: 7 }}>
              <Text style={{ color: C.text, fontSize: 15, fontWeight: '800' }}>Priority briefing</Text>
              <Text style={W.gSub}>From your agents</Text>
            </View>
            <View style={{ paddingHorizontal: 14, gap: 7 }}>
              {brief.priority_items.slice(0, 5).map((item) => (
                <Pressable key={item.kind + ':' + item.id} onPress={() => {
                  if (item.thread_id && onOpenThread) onOpenThread(item.thread_id, item.title, item.bot_id);
                  else if (item.kind === 'approval' && onGoView) onGoView('inbox');
                }} style={[W.grow, { marginHorizontal: 0, marginBottom: 0 }]} accessibilityRole="button" accessibilityLabel={'Open priority item: ' + item.title}>
                  <View style={[W.teamEmoji, { width: 38, height: 38, borderRadius: 12, backgroundColor: item.kind === 'approval' ? C.orangeSoft : C.primarySoft }]}>
                  <Icon name={item.kind === 'approval' ? 'inbox' : item.kind === 'failed_turn' ? 'tools' : 'routines'} size={17} color={item.kind === 'approval' ? C.orange : C.primary} />
                  </View>
                  <View style={{ flex: 1, minWidth: 0 }}>
                    <Text style={W.gName} numberOfLines={2}>{item.title}</Text>
                    <Text style={W.gSub} numberOfLines={1}>{item.bot_name || 'Agent'} · {item.kind.replace('_', ' ')}</Text>
                  </View>
                  <Icon name="chevron" size={15} color={C.faint} width={2.2} />
                </Pressable>
              ))}
            </View>
          </View>
        )}
        {/* Active agents strip */}
        {(bots || []).filter((b) => !b.archived).length > 0 ? (
          <View style={{ marginHorizontal: 14, marginTop: 12 }}>
            <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
              <Text style={{ color: C.text, fontSize: 15, fontWeight: '800' }}>Active agents</Text>
              <Text style={{ color: C.muted, fontSize: 11 }}>{workingBots.length} online</Text>
            </View>
            <ScrollView keyboardShouldPersistTaps="handled" horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ paddingHorizontal: 2, gap: 14, paddingBottom: 4 }}>
              {(bots || []).filter((b) => !b.archived).slice(0, 5).map((b) => {
                const s = stateOf(busy, b.id);
                const dotColor = s.key === 'work' ? C.ok : s.key === 'wait' ? C.warn : C.idle;
                return (
                  <Pressable key={b.id} onPress={() => onOpen(b)} style={{ alignItems: 'center', width: 68 }}>
                    <View style={{ position: 'relative' }}>
                      <Avatar bot={b} size={44} />
                      <View style={{ position: 'absolute', right: 0, bottom: 0, width: 14, height: 14, borderRadius: 7, backgroundColor: dotColor, borderWidth: 2.5, borderColor: '#FBFCFF' }} />
                    </View>
                    <Text style={{ color: C.text, fontSize: 10.5, fontWeight: '700', marginTop: 4, textAlign: 'center', lineHeight: 12 }} numberOfLines={2}>{b.name}</Text>
                  </Pressable>
                );
              })}
              {(bots || []).filter((b) => !b.archived).length > 5 && (
                <View style={{ alignItems: 'center', width: 52 }}>
                  <View style={{ width: 44, height: 44, borderRadius: 22, backgroundColor: C.panel, alignItems: 'center', justifyContent: 'center' }}>
                    <Text style={{ color: C.muted, fontWeight: '800' }}>+{ (bots || []).filter((b) => !b.archived).length - 5 }</Text>
                  </View>
                </View>
              )}
            </ScrollView>
          </View>
        ) : null}
        {!!workingBots.length && (
          <View style={{ marginTop: 10 }}>
            <SectionHead title="Working now" />
            <View style={{ paddingHorizontal: 14, gap: 7 }}>
              {workingBots.slice(0, 4).map((bot) => {
                const run = busy[bot.id] || {};
                const waiting = run.status === 'waiting_approval';
                return (
                  <Pressable key={bot.id} onPress={() => onOpen(bot)} style={[W.grow, { marginHorizontal: 0, marginBottom: 0 }]} accessibilityRole="button" accessibilityLabel={'Open ' + bot.name + ' task'}>
                    <View style={[W.teamEmoji, { width: 40, height: 40, borderRadius: 13, backgroundColor: waiting ? C.orangeSoft : C.primarySoft }]}>
                      <Text style={{ fontSize: 18 }}>{bot.emoji || '🤖'}</Text>
                    </View>
                    <View style={{ flex: 1, minWidth: 0 }}>
                      <Text style={W.gName} numberOfLines={1}>{bot.name}</Text>
                      <Text style={W.gSub} numberOfLines={1}>{waiting ? 'Waiting for your approval' : 'Task is running · open chat for the latest summary'}</Text>
                    </View>
                    <Chip label={waiting ? 'Needs you' : 'Working'} tint={waiting ? 'warn' : 'live'} />
                    <Icon name="chevron" size={15} color={C.faint} width={2.2} />
                  </Pressable>
                );
              })}
            </View>
          </View>
        )}
        {!!pinnedSpaces.length && (
          <View style={{ marginTop: 12 }}>
            <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', paddingHorizontal: 14, marginBottom: 7 }}>
              <Text style={{ color: C.text, fontSize: 15, fontWeight: '800' }}>Pinned Spaces</Text>
              {onGoView ? <Pressable onPress={() => onGoView('spaces')}><Text style={{ color: C.primary, fontSize: 12, fontWeight: '700' }}>View all →</Text></Pressable> : null}
            </View>
            <View style={{ paddingHorizontal: 14, gap: 8 }}>
              {pinnedSpaces.map((space) => (
                <View key={space.id} style={[W.museCard, { padding: 12 }]}>
                  <Text style={{ color: C.text, fontSize: 14, fontWeight: '800' }}>{space.title}</Text>
                  {!!space.description && <Text style={[W.museSub, { marginTop: 2 }]} numberOfLines={2}>{space.description}</Text>}
                  {(space.components || []).slice(0, 4).map((block, i) => <View key={i} style={{ marginTop: 6 }}>{uiBlock(block, async (message) => {
                    if (!space.thread_id) { Alert.alert('Space is not linked to a Bot chat.'); return; }
                    try {
                      await api('/api/threads/' + encodeURIComponent(space.thread_id) + '/messages', { method: 'POST', body: JSON.stringify({ text: String(message || '').slice(0, 2000) }) });
                      onOpenThread && onOpenThread(space.thread_id, space.title, space.bot_id);
                    } catch (e) { Alert.alert('Could not send to Bot', String(e.message || e)); }
                  }, 'home_space_' + space.id + '_' + i)}</View>)}
                </View>
              ))}
            </View>
          </View>
        )}
        {/* Goals */}
        {!!(brief && brief.goals && brief.goals.length) && (
          <View>
            <SectionHead title="Goals in progress" />
            <View style={{ paddingHorizontal: 14 }}>
              {brief.goals.map((g) => (
                <View key={g.id} style={[W.grow, { marginHorizontal: 0 }]}>
                  <View style={[W.teamEmoji, { width: 40, height: 40, borderRadius: 13, backgroundColor: C.greenSoft }]}>
                    <View style={{ width: 12, height: 12, borderRadius: 6, backgroundColor: C.greenT }} />
                  </View>
                  <View style={{ flex: 1, minWidth: 0 }}>
                    <Text style={W.gName} numberOfLines={1}>{g.title}</Text>
                    {!!g.progress && <Text style={W.gSub} numberOfLines={1}>{g.progress}</Text>}
                  </View>
                  <Chip label="Goal" tint="ok" />
                </View>
              ))}
            </View>
          </View>
        )}
        {/* Approvals */}
        <View>
          <SectionHead title="Needs you" />
          {savedApps.length === 0 ? (
            <View style={{ marginHorizontal: 14, marginBottom: 4 }}>
              <Card style={{ padding: 13, flexDirection: 'row', alignItems: 'center', gap: 10 }}>
                <View style={{ width: 30, height: 30, borderRadius: 15, backgroundColor: C.okSoft, alignItems: 'center', justifyContent: 'center' }}>
                  <Svg width={15} height={15} viewBox="0 0 24 24"><Path d="M5 12.5 L9.5 17 L18 7.5" stroke={C.greenT} strokeWidth={3} fill="none" strokeLinecap="round" /></Svg>
                </View>
                <Text style={{ color: C.text, fontSize: 13, fontWeight: '700', flex: 1 }}>Nothing needs your attention</Text>
              </Card>
            </View>
          ) : savedApps.slice(0, 4).map((a) => (
            <Pressable key={a.id} onPress={() => onOpenThread(a.thread_id, a.title || (a.bot_name || 'Approval'), a.bot_id)}
              style={({ pressed }) => [W.grow, pressed && { backgroundColor: C.panel }]}>
              <View style={[W.teamEmoji, { width: 44, height: 44, borderRadius: 15, backgroundColor: C.orangeSoft }]}>
                <View style={{ width: 13, height: 13, borderRadius: 4, backgroundColor: C.orangeT }} />
              </View>
              <View style={{ flex: 1, minWidth: 0 }}>
                <Text style={W.gName} numberOfLines={1}>{a.summary || a.title}</Text>
                <Text style={W.gSub} numberOfLines={1}>{(a.bot_name || (bots || []).find((b) => b.id === a.bot_id)?.name || 'Bot')} · {a.category || a.tool || 'approval'}</Text>
              </View>
              <Chip label="Review" tint="warn" />
              <Icon name="chevron" size={15} color={C.faint} width={2.2} />
            </Pressable>
          ))}
        </View>
        {/* Recent activity */}
        <SectionHead title="Recent activity" />
        {!acts.length ? <Text style={W.mutedC}>Nothing yet. Bot actions show up here as they happen.</Text> : (
          <View style={{ marginHorizontal: 14, marginBottom: 8, backgroundColor: C.card, borderWidth: 1, borderColor: C.line, borderRadius: C.radiusL, paddingVertical: 4 }}>
            {acts.map((a, i) => {
              const b2 = (bots || []).find((x) => x.id === a.bot_id) || {};
              const dst = dotColor(a.status);
              return (
                <View key={a.id || i} style={W.feedRow}>
                  <View style={[W.feedDot, { backgroundColor: dst }]} />
                  <View style={{ flex: 1, minWidth: 0 }}>
                    <Text style={W.feedWho} numberOfLines={1}>{(b2.name || a.bot_name || 'Bot')} · {a.tool || a.category}</Text>
                    <Text style={W.feedWhen} numberOfLines={1}>{fmtTime(a.ts)}{a.url ? ' · ' + a.url : ''}{a.path ? ' · ' + a.path : ''}{a.summary ? ' · ' + a.summary : ''}</Text>
                  </View>
                </View>
              );
            })}
          </View>
        )}
      </ScrollView>
    </View>
  );
}

function shortNum(v) {
  const f = Number(v) || 0;
  if (f >= 1e6) return (f / 1e6).toFixed(2) + 'M';
  if (f >= 1e3) return (f / 1e3).toFixed(1) + 'k';
  return String(f);
}

// ---------------------------------------------------------------- inbox
export function InboxView({ bots, apps: appsProp, decide, onScreen, onGoView, onOpenThread, conn, account, onAvatar }) {
  const [tab, setTab] = useState('pend');
  const [snoozedInbox, setSnoozedInbox] = useState({});
  const [rules, setRules] = useState([]);
  const [ruleBot, setRuleBot] = useState('');
  const [ruleCat, setRuleCat] = useState('write');
  const [rulePattern, setRulePattern] = useState('*');
  const loadRules = useCallback(async () => {
    try { const d = await api('/api/rules'); setRules(Array.isArray(d) ? d : (d.rules || [])); if (d && d[0] && !ruleBot) setRuleBot(d[0].bot_id || ''); } catch (e) { setRules([]); }
  }, []);
  const addRule = async () => {
    const bid = ruleBot || ((bots || [])[0] || {}).id;
    if (!bid || !ruleCat) { Alert.alert('Choose a Bot and a category first.'); return; }
    try { await api('/api/rules', { method: 'POST', body: JSON.stringify({ bot_id: bid, category: ruleCat, pattern: rulePattern || '*' }) }); await loadRules(); }
    catch (e) { Alert.alert('Could not add rule', String(e.message || e)); }
  };
  const removeRule = async (rid) => {
    try { await api('/api/rules/' + encodeURIComponent(rid), { method: 'DELETE' }); await loadRules(); }
    catch (e) { Alert.alert('Could not remove rule', String(e.message || e)); }
  };
  useEffect(() => { loadRules(); }, [loadRules]);
  const [rows, setRows] = useState(appsProp ? appsProp.slice() : null);
  const [handoffs, setHandoffs] = useState(null);
  const [appsAll, setAppsAll] = useState(null);
  const [tasks, setTasks] = useState(null);
  const load = useCallback(async () => {
    try {
      const d = await api('/api/approvals?status=all&limit=200');
      setAppsAll(Array.isArray(d) ? d : (d.items || d.approvals || []));
    } catch (e) { setAppsAll([]); }
    try { const d = await api('/api/handoffs?status=all'); setHandoffs(Array.isArray(d) ? d : (d.handoffs || [])); } catch (e) { setHandoffs([]); }
    try {
      const [routineRes, goalRes, taskRes] = await Promise.allSettled([api('/api/routines'), api('/api/goals'), api('/api/tasks?include_history=1&limit=80')]);
      const list = (r) => Array.isArray(r) ? r : (r && (r.routines || r.goals || r.items || [])) || [];
      const routineRows = list(routineRes.value).map((x) => ({ ...x, kind: 'routine', title: x.name || x.title || 'Routine', detail: x.prompt || x.skill || 'Scheduled task' }));
      const goalRows = list(goalRes.value).filter((x) => !['done', 'completed'].includes(x.status)).map((x) => ({ ...x, kind: 'goal', title: x.title || x.name || 'Goal', detail: x.description || x.prompt || 'Active goal' }));
      const turnRows = list(taskRes.value).map((x) => ({
        ...x, kind: 'turn', id: x.turn_id || x.id, title: x.thread_title || 'Agent task',
        detail: (x.bot_name || 'Bot') + ' · ' + (x.status || 'unknown') + (x.error ? ' · ' + x.error : ''),
      }));
      setTasks([...turnRows, ...goalRows, ...routineRows].slice(0, 80));
    } catch (e) { setTasks([]); }
  }, []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { if (appsProp) setRows(appsProp.slice()); }, [appsProp]);
  const botName = (id) => ((bots || []).find((b) => b.id === id) || {}).name || 'Bot';
  const pend = (appsAll || []).filter((a) => a.status === 'pending' && !snoozedInbox[a.id]);
  const hist = (appsAll || []).slice(0, 60);
  const taskAction = async (task, action) => {
    if (!task || task.kind !== 'turn') return;
    try {
      await api('/api/tasks/' + encodeURIComponent(task.turn_id || task.id) + '/action', { method: 'POST', body: JSON.stringify({ action }) });
      await load();
    } catch (e) { Alert.alert('Task action failed', String(e.message || e)); }
  };
  const handoffAction = async (handoff, status) => {
    try {
      await api('/api/handoffs/' + encodeURIComponent(handoff.id), { method: 'PUT', body: JSON.stringify({ status }) });
      await load();
    } catch (e) { Alert.alert('Handoff update failed', String(e.message || e)); }
  };
  const recoverTask = async (task) => {
    const action = String(task && task.recovery_action || '');
    if (['reconnect', 'configure_connector'].includes(action)) { onGoView && onGoView('connectors'); return; }
    if (action === 'open_routines') { onGoView && onGoView('routines'); return; }
    if (action === 'recover_computer' && task && task.bot_id) {
      try {
        const out = await api('/api/bots/' + encodeURIComponent(task.bot_id) + '/computer/recover', { method: 'POST', body: JSON.stringify({ action: 'retry' }) });
        Alert.alert('Computer recovered', out.preserved_page ? 'The Bot desktop reconnected and kept its current page.' : 'The Bot desktop is running again.');
      } catch (e) { Alert.alert('Computer recovery failed', String(e.message || e)); }
      return;
    }
    if (action === 'refresh_page' && task && task.bot_id) {
      try {
        const out = await api('/api/bots/' + encodeURIComponent(task.bot_id) + '/computer/refresh', { method: 'POST', body: '{}' });
        Alert.alert('Page refreshed', out.url ? 'The Bot’s current page was refreshed.' : 'The Bot’s current page was refreshed.');
      } catch (e) { Alert.alert('Could not refresh page', String(e.message || e)); }
      return;
    }
    if (['open_computer', 'update_computer'].includes(action)) { onScreen && onScreen(task.bot_id); return; }
    if (task && task.thread_id && onOpenThread) { onOpenThread(task.thread_id, task.thread_title || task.title, task.bot_id); return; }
    if (action === 'contact_admin') Alert.alert('Administrator policy', 'This connector or feature is disabled by the administrator.');
    else Alert.alert('Recovery needed', 'Open the task conversation to review the failure and choose the next step.');
  };
  return (
    <View style={W.screen}>
      <WebTopBar title="Inbox" showBack conn={conn} showSearch showNew={false}
        account={account} onAvatar={onAvatar} />
      <View style={{ flexDirection: 'row', borderBottomWidth: 1, borderColor: C.line }}>
        {[['pend', 'Needs you'], ['tasks', 'Tasks'], ['hist', 'History'], ['handoff', 'Handoffs']].map(([k, lbl]) => (
          <Pressable key={k} onPress={() => setTab(k)} style={[W.ibTab, tab === k && W.ibTabOn]}>
            <Text style={[W.ibTabT, tab === k && W.ibTabTOn]}>{lbl}</Text>
          </Pressable>
        ))}
      </View>
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30 }} showsVerticalScrollIndicator={false}>
        {tab === 'pend' ? (
          pend === null ? <Text style={W.mutedC}>Loading…</Text> : !pend.length ? (
            <Text style={W.mutedC}>Nothing waiting — all clear.</Text>
          ) : pend.slice().sort((x, y) => (botName(x.bot_id) + (x.category || '')).localeCompare(botName(y.bot_id) + (y.category || ''))).map((a, i, arr) => (
            <React.Fragment key={a.id}>
              {(i === 0 || botName(arr[i - 1].bot_id) !== botName(a.bot_id)) ? <Text style={[W.gName, { marginTop: i ? 14 : 2, marginBottom: 6 }]}>{botName(a.bot_id)} · {arr.filter((x) => x.bot_id === a.bot_id).length} waiting</Text> : null}
            <View style={W.appCard}>
              <Text style={W.appSummary}>{a.summary || a.title}</Text>
              <Text style={W.appMeta}>{botName(a.bot_id)} · {a.category || a.tool || 'approval'}</Text>
              <View style={{ flexDirection: 'row', gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
                <Pressable onPress={() => decide(a, true)} style={[W.abtn, W.abtnP]}>
                  <Text style={[W.abtnT, W.abtnPT]}>Approve</Text>
                </Pressable>
                <Pressable onPress={() => decide(a, false)} style={W.abtn}>
                  <Text style={W.abtnT}>Deny</Text>
                </Pressable>
                {!!a.bot_id && (
                  <Pressable onPress={() => onScreen(a.bot_id)} style={W.abtn}>
                    <Text style={W.abtnT}>Browser</Text>
                  </Pressable>
                )}
                {!!(a.bot_id && a.category) && (
                  <Pressable onPress={async () => { try { await api('/api/rules', { method: 'POST', body: JSON.stringify({ bot_id: a.bot_id, category: a.category, pattern: '*' }) }); await loadRules(); decide(a, true); } catch (e) { Alert.alert('Could not save rule', String(e.message || e)); } }} style={W.abtn}>
                    <Text style={W.abtnT}>Always allow category</Text>
                  </Pressable>
                )}
                <Pressable onPress={() => setSnoozedInbox((cur) => ({ ...cur, [a.id]: true }))} style={W.abtn}>
                  <Text style={W.abtnT}>Not now</Text>
                </Pressable>
              </View>
              {!!a.expires_at && <Text style={[W.feedWhen, { marginTop: 6 }]}>Expires in {Math.max(1, Math.round((Number(a.expires_at) - Date.now() / 1000) / 60))}m</Text>}
            </View>
            </React.Fragment>
          ))
        ) : null}
        {tab === 'hist' ? (
          !hist.length ? <Text style={W.mutedC}>No history yet.</Text> : hist.map((a, i) => (
            <View key={a.id || i} style={[W.feedRow, { alignItems: 'flex-start' }]}>
              <View style={[W.feedDot, { backgroundColor: dotColor(a.status), marginTop: 9 }]} />
              <View style={{ flex: 1, minWidth: 0 }}>
                <Text style={{ color: C.text, fontSize: 12, fontWeight: '600' }} numberOfLines={1}>{botName(a.bot_id)}</Text>
                <Text style={W.feedWhen} numberOfLines={2}>{(a.category || '').toUpperCase()}{a.tool ? ' · ' + a.tool : ''}{a.summary ? ' · ' + a.summary : ''}</Text>
              </View>
            </View>
          ))
        ) : null}
        {tab === 'tasks' ? (
          tasks === null ? <Text style={W.mutedC}>Loading…</Text> : !tasks.length ? <Text style={W.mutedC}>No active tasks or routines.</Text> : tasks.map((t, i) => (
            <View key={t.id || i} style={[W.feedRow, { alignItems: 'flex-start' }]}>
              <View style={[W.feedDot, { backgroundColor: t.kind === 'turn' ? (t.status === 'error' || t.status === 'interrupted' ? C.bad : t.status === 'done' ? C.ok : C.primary) : t.kind === 'goal' ? C.primary : C.ok, marginTop: 9 }]} />
              <View style={{ flex: 1, minWidth: 0 }}>
                <Text style={{ color: C.text, fontSize: 12, fontWeight: '700' }} numberOfLines={1}>{t.title}</Text>
                <Text style={W.feedWhen} numberOfLines={3}>{t.detail}{t.steps ? ' · ' + t.steps + ' steps' : ''}</Text>
                {!!t.failure_code && <Text style={[W.feedWhen, { color: t.status === 'error' || t.status === 'interrupted' ? C.bad : C.warn, marginTop: 3 }]} numberOfLines={2}>
                  {t.failure_code.replace(/_/g, ' ')}{t.recovery_action ? ' · ' + t.recovery_action.replace(/_/g, ' ') : ''}
                </Text>}
                {t.kind === 'turn' && <View style={{ flexDirection: 'row', gap: 7, marginTop: 7, flexWrap: 'wrap' }}>
                  {(t.next_action === 'stop' || t.live) && <Pressable onPress={() => taskAction(t, 'stop')} style={W.abtn}><Text style={W.abtnT}>Stop</Text></Pressable>}
                  {['error','interrupted','stopped','skipped','limit'].includes(String(t.status)) && <Pressable onPress={() => taskAction(t, 'retry')} style={[W.abtn, W.abtnP]}><Text style={[W.abtnT, W.abtnPT]}>Retry</Text></Pressable>}
                  {!!t.bot_id && <Pressable onPress={() => onScreen(t.bot_id)} style={W.abtn}><Text style={W.abtnT}>Open computer</Text></Pressable>}
                  {!!t.recovery_action && !['retry', 'approve', 'open_computer'].includes(t.recovery_action) && <Pressable onPress={() => recoverTask(t)} style={W.abtn}><Text style={W.abtnT}>{({ reconnect: 'Reconnect', configure_connector: 'Connect app', open_routines: 'Open routines', review_task: 'Review task', inspect_source: 'Check source', refresh_page: 'Refresh page', update_computer: 'Update computer', recover_computer: 'Recover computer', contact_admin: 'Admin policy' }[t.recovery_action] || 'Recover')}</Text></Pressable>}
                </View>}
              </View>
            </View>
          ))
        ) : null}
        {tab === 'handoff' ? (
          handoffs === null ? <Text style={W.mutedC}>Loading…</Text> : !handoffs.length ? (
            <Text style={W.mutedC}>No handoffs yet.</Text>
          ) : handoffs.slice(0, 40).map((h, i) => (
            <View key={h.id || i} style={[W.feedRow, { alignItems: 'flex-start' }]}>
              <View style={{ flex: 1, minWidth: 0 }}>
                <Text style={{ color: C.text, fontSize: 12, fontWeight: '600' }} numberOfLines={1}>{h.from_name || h.from} → {h.to_name || h.to}</Text>
                <Text style={W.feedWhen} numberOfLines={2}>{h.title || ''}{h.brief ? ' · ' + h.brief : ''}</Text>
                <Text style={[W.feedWhen, { marginTop: 3 }]}>Status: {String(h.status || 'open').replace(/_/g, ' ')}</Text>
                {['open', 'accepted', 'in_progress', 'blocked'].includes(String(h.status)) && <View style={{ flexDirection: 'row', gap: 7, flexWrap: 'wrap', marginTop: 7 }}>
                  {h.status === 'open' && <Pressable onPress={() => handoffAction(h, 'accepted')} style={W.abtn}><Text style={W.abtnT}>Accept</Text></Pressable>}
                  {['accepted', 'open'].includes(String(h.status)) && <Pressable onPress={() => handoffAction(h, 'in_progress')} style={W.abtn}><Text style={W.abtnT}>Start</Text></Pressable>}
                  {h.status !== 'blocked' && <Pressable onPress={() => handoffAction(h, 'blocked')} style={W.abtn}><Text style={W.abtnT}>Blocked</Text></Pressable>}
                  <Pressable onPress={() => handoffAction(h, 'done')} style={[W.abtn, W.abtnP]}><Text style={[W.abtnT, W.abtnPT]}>Done</Text></Pressable>
                </View>}
              </View>
            </View>
          ))
        ) : null}
        <View style={[W.card, { marginTop: 14 }]}>
          <Text style={W.gName}>Auto-approve rules</Text>
          <Text style={[W.muted, { marginTop: 4, marginBottom: 8 }]}>Standing allow rules per Bot and action category. Protected actions (purchases, logins, deploys) always ask regardless.</Text>
          {!rules.length ? <Text style={W.muted}>No rules yet. “Always” on an approval card creates one.</Text> : rules.map((r) => (
            <View key={'rule:' + r.id} style={[W.grow, { paddingHorizontal: 0 }]}>
              <View style={{ flex: 1, minWidth: 0 }}>
                <Text style={W.gName} numberOfLines={1}>{botName(r.bot_id)} · {(r.category || '').toUpperCase()}</Text>
                <Text style={W.gSub} numberOfLines={1}>pattern {r.pattern || '*'}</Text>
              </View>
              <Pressable onPress={() => removeRule(r.id)} style={W.abtn}><Text style={W.abtnT}>Remove</Text></Pressable>
            </View>
          ))}
          {!!(bots || []).length && <View style={{ marginTop: 10, gap: 8 }}>
            <View style={{ flexDirection: 'row', gap: 6, flexWrap: 'wrap' }}>
              {(bots || []).slice(0, 8).map((b) => <Pressable key={b.id} onPress={() => setRuleBot(b.id)} style={[W.tlChip, (ruleBot || (bots || [])[0]?.id) === b.id && { backgroundColor: C.solid }]}><Text style={[W.tlChipT, (ruleBot || (bots || [])[0]?.id) === b.id && { color: C.onSolid }]}>{b.name}</Text></Pressable>)}
            </View>
            <View style={{ flexDirection: 'row', gap: 6, flexWrap: 'wrap' }}>
              {['write', 'send', 'command', 'download', 'schedule', 'access'].map((c) => <Pressable key={c} onPress={() => setRuleCat(c)} style={[W.tlChip, ruleCat === c && { backgroundColor: C.solid }]}><Text style={[W.tlChipT, ruleCat === c && { color: C.onSolid }]}>{c}</Text></Pressable>)}
            </View>
            <TextInput value={rulePattern} onChangeText={setRulePattern} placeholder="Pattern (* = any)" placeholderTextColor={C.muted} style={W.input} />
            <Pressable onPress={addRule} style={[W.tlChip, { alignSelf: 'flex-start' }]}><Text style={W.tlChipT}>Add rule</Text></Pressable>
          </View>}
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- timeline (Priority 4)
export function TimelineView({ bots, busy, conn, account, onAvatar, onScreen }) {
  const [botId, setBotId] = useState(null);
  const [tl, setTl] = useState(null);
  const [loading, setLoading] = useState(false);

  const loadTimeline = useCallback(async (id) => {
    if (!id) return;
    setLoading(true);
    try {
      const d = await api(`/api/bots/${id}/timeline?limit=100`);
      setTl(d);
    } catch (e) { setTl({ error: String(e.message || e) }); }
    setLoading(false);
  }, []);

  useEffect(() => { if (botId) loadTimeline(botId); }, [botId, loadTimeline]);

  const dotColor = (st) => st === 'done' ? C.ok : st === 'running' || st === 'queued' ? C.solid : st === 'error' ? C.bad : C.muted;

  const fmtTs = (ts) => {
    if (!ts) return '';
    const d = new Date(ts * 1000);
    return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  };

  return (
    <View style={W.screen}>
      <WebTopBar title="Tasks" showBack conn={conn} showSearch showNew={false}
        account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16, paddingTop: 10 }}>
          <Text style={[W.section, { marginBottom: 8 }]}>Select a Bot</Text>
          <View style={{ flexDirection: 'row', gap: 8, flexWrap: 'wrap', marginBottom: 14 }}>
            {(bots || []).filter((b) => !b.archived).map((b) => {
              const active = botId === b.id;
              const s = stateOf(busy, b.id);
              return (
                <Pressable key={b.id} onPress={() => setBotId(b.id)}
                  style={[W.tlChip, active && { backgroundColor: C.solid, borderColor: C.solid }]}>
                  <Text style={[W.tlChipT, active && { color: C.onSolid }]}>{b.emoji || '🤖'} {b.name}</Text>
                  {s.key === 'work' ? <Text style={{ color: active ? C.onSolid : C.solid, fontSize: 10 }}>● working</Text> : null}
                </Pressable>
              );
            })}
          </View>
          {tl && tl.error ? (
            <Text style={[W.mutedC, { color: C.bad }]}>Error loading timeline: {tl.error}</Text>
          ) : tl && tl.timeline ? (
            <>
              <Text style={[W.section, { marginBottom: 8 }]}>Timeline for <Text style={{ color: C.text, fontWeight: '600' }}>{tl.bot.name}</Text></Text>
              {!tl.timeline.length ? <Text style={W.mutedC}>No tasks or agent activity yet.</Text> : (
                tl.timeline.map((t, i) => {
                  const dur = t.duration_ms ? ` · ${(t.duration_ms / 1000).toFixed(1)}s` : '';
                  const st = dotColor(t.status);
                  return (
                    <View key={t.id || i} style={W.tlRow}>
                      <View style={[W.tlDot, { backgroundColor: dotColor(t.status) }]} />
                      <View style={{ flex: 1, minWidth: 0 }}>
                        <Text style={W.tlWho} numberOfLines={1}>{t.trigger || 'task'}</Text>
                        <Text style={W.tlWhen}>{fmtTs(t.started_at)}{dur}{t.status ? ' · ' + t.status.toUpperCase() : ''}{t.steps ? ' · ' + t.steps + ' steps' : ''}</Text>
                        {t.error ? <Text style={[W.tlErr, { color: C.bad }]}>{t.error.slice(0, 200)}</Text> : null}
                      </View>
                    </View>
                  );
                })
              )}
            </>
          ) : (
            <Text style={W.mutedC}>Select a Bot to see its activity timeline.</Text>
          )}
        </View>
      </ScrollView>
    </View>
  );
}

// ============================================================================
// PRIORITY: SWARM VIEW - Multi-Bot Team Coordination (Beats GrokBot & Muse)
// ============================================================================
export function SwarmView({ bots, busy, conn, account, onAvatar, onScreen }) {
  const [swarms, setSwarms] = useState([]);
  const [selSwarm, setSelSwarm] = useState(null);
  const [tasks, setTasks] = useState([]);
  const [loading, setLoading] = useState(false);
  const [newName, setNewName] = useState('');
  const [newTask, setNewTask] = useState('');

  const loadSwarm = useCallback(async (id) => {
    if (!id) return;
    setLoading(true);
    try {
      const d = await api(`/api/swarms/${id}`);
      setSelSwarm(d);
      const t = await api(`/api/swarms/${id}/tasks`);
      setTasks(t.tasks || []);
    } catch (e) { setSelSwarm({ error: String(e.message || e) }); }
    setLoading(false);
  }, []);

  const loadSwarms = useCallback(async () => {
    try { const d = await api('/api/swarms'); setSwarms(d.swarms || []); } catch (e) { setSwarms([]); }
  }, []);

  useEffect(() => { loadSwarms(); }, [loadSwarms]);
  const selectedSwarmId = selSwarm && selSwarm.id;
  useEffect(() => { if (selectedSwarmId) loadSwarm(selectedSwarmId); }, [selectedSwarmId, loadSwarm]);

  const createSwarm = async () => {
    const name = (newName || '').trim();
    if (!name) return;
    const botIds = (bots || []).filter(b => !b.archived).map(b => b.id);
    try {
      await api('/api/swarms', { method: 'POST', body: JSON.stringify({ name, bot_ids: botIds, strategy: 'parallel' }) });
      setNewName('');
      await loadSwarms();
    } catch (e) { Alert.alert('Error', String(e.message || e)); }
  };

  const runTask = async () => {
    if (!selSwarm) return;
    const trigger = (newTask || '').trim();
    if (!trigger) return;
    try {
      await api(`/api/swarms/${selSwarm.id}/task`, { method: 'POST', body: JSON.stringify({ trigger }) });
      setNewTask('');
      await loadSwarm(selSwarm.id);
    } catch (e) { Alert.alert('Error', String(e.message || e)); }
  };

  return (
    <View style={W.screen}>
      <WebTopBar title="Swarm Ops" showBack conn={conn} showSearch showNew={false}
        account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16, paddingTop: 10 }}>
          <View style={{ flexDirection: 'row', gap: 8, marginBottom: 14, alignItems: 'center' }}>
            <TextInput style={[W.rowInput, { flex: 1 }]} value={newName} onChangeText={setNewName} placeholder="New swarm name" placeholderTextColor={C.muted} />
            <Pressable onPress={createSwarm} style={[W.tlChip, { backgroundColor: C.solid }]}>
              <Text style={[W.tlChipT, { color: C.onSolid }]}>Create</Text>
            </Pressable>
            <Pressable onPress={loadSwarms} style={W.tlChip}>
              <Text style={W.tlChipT}>Refresh</Text>
            </Pressable>
          </View>
          <Text style={[W.section, { marginBottom: 8 }]}>Select a Swarm</Text>
          {!selSwarm && (swarms.length ? (
            swarms.map((s) => (
              <Pressable key={s.id} onPress={() => setSelSwarm(s)} style={[W.tlChip, selSwarm?.id === s.id && { backgroundColor: C.solid }]}>
                <Text style={[W.tlChipT, selSwarm?.id === s.id && { color: C.onSolid }]}>{s.name}</Text>
                <Text style={{ color: selSwarm?.id === s.id ? C.onSolid : C.muted, fontSize: 10 }}>{s.strategy}</Text>
              </Pressable>
            ))
          ) : (
            <Text style={W.mutedC}>No swarms yet. Create one to coordinate multiple bots.</Text>
          ))}
          {selSwarm && (
            <>
              <Text style={[W.section, { marginBottom: 8 }]}>{selSwarm.name}</Text>
              <View style={{ flexDirection: 'row', gap: 8, marginBottom: 14, alignItems: 'center' }}>
                <TextInput style={[W.rowInput, { flex: 1 }]} value={newTask} onChangeText={setNewTask} placeholder="Task for the swarm" placeholderTextColor={C.muted} />
                <Pressable onPress={runTask} style={[W.tlChip, { backgroundColor: C.solid }]}>
                  <Text style={[W.tlChipT, { color: C.onSolid }]}>Run</Text>
                </Pressable>
              </View>
              <Text style={[W.section, { marginBottom: 8 }]}>Tasks</Text>
              {!tasks.length ? <Text style={W.mutedC}>No tasks yet.</Text> : (
                tasks.map((t) => (
                  <View key={t.id} style={W.tlRow}>
                    <View style={[W.tlDot, { backgroundColor: C.solid }]} />
                    <View style={{ flex: 1, minWidth: 0 }}>
                      <Text style={W.tlWho} numberOfLines={1}>{t.trigger || 'task'}</Text>
                      <Text style={W.tlWhen}>{t.status || 'pending'} · {t.steps || 0} steps</Text>
                    </View>
                  </View>
                ))
              )}
            </>
          )}
        </View>
      </ScrollView>
    </View>
  );
}

// ============================================================================
// PRIORITY: WORKFLOW BUILDER - Visual Automation (Beats Both)
// ============================================================================
export function WorkflowView({ bots, conn, account, onAvatar }) {
  const [wfs, setWfs] = useState([]);
  const [selWf, setSelWf] = useState(null);
  const [runs, setRuns] = useState([]);
  const [loading, setLoading] = useState(false);
  const [newName, setNewName] = useState('');
  const [stepType, setStepType] = useState('bot_message');
  const [stepBot, setStepBot] = useState('');
  const [stepMessage, setStepMessage] = useState('');
  const [waitSeconds, setWaitSeconds] = useState('5');

  const loadWfs = useCallback(async () => {
    try { const d = await api('/api/workflows'); setWfs(d.workflows || []); } catch (e) { setWfs([]); }
  }, []);

  const loadWf = useCallback(async (id) => {
    if (!id) return;
    setLoading(true);
    try {
      const r = await api(`/api/workflows/${id}/runs`);
      setRuns(r.runs || []);
    } catch (e) {
      setRuns([]);
      Alert.alert('Could not load runs', String(e.message || e));
    } finally { setLoading(false); }
  }, []);

  useEffect(() => { loadWfs(); }, [loadWfs]);
  const selectedWorkflowId = selWf && selWf.id;
  useEffect(() => { if (selectedWorkflowId) loadWf(selectedWorkflowId); }, [selectedWorkflowId, loadWf]);

  const createWf = async () => {
    const name = (newName || '').trim();
    if (!name) return;
    try {
      await api('/api/workflows', { method: 'POST', body: JSON.stringify({ name, nodes: '[]', edges: '[]', trigger: 'manual' }) });
      setNewName('');
      await loadWfs();
    } catch (e) { Alert.alert('Error', String(e.message || e)); }
  };

  const runWf = async () => {
    if (!selWf) return;
    try {
      await api(`/api/workflows/${selWf.id}/run`, { method: 'POST', body: JSON.stringify({}) });
      await loadWf(selWf.id);
    } catch (e) { Alert.alert('Error', String(e.message || e)); }
  };
  const parsedNodes = (wf) => {
    try { return Array.isArray(wf && wf.nodes) ? wf.nodes : JSON.parse((wf && wf.nodes) || '[]'); }
    catch (e) { return []; }
  };
  const parsedEdges = (wf) => {
    try { return Array.isArray(wf && wf.edges) ? wf.edges : JSON.parse((wf && wf.edges) || '[]'); }
    catch (e) { return []; }
  };
  const addStep = async () => {
    if (!selWf) return;
    const current = parsedNodes(selWf);
    const id = 'step-' + Date.now().toString(36);
    let data = {};
    if (stepType === 'bot_message') {
      const message = stepMessage.trim();
      const botId = stepBot || ((bots || []).find((b) => !b.archived) || {}).id;
      if (!botId) { Alert.alert('Create a Bot first', 'A message step needs an available Bot.'); return; }
      if (!message) { Alert.alert('Add a message', 'Write the instruction this step should send to the Bot.'); return; }
      data = { bot_id: botId, message };
    } else {
      const seconds = Number(waitSeconds);
      if (!Number.isFinite(seconds) || seconds < 0 || seconds > 300) { Alert.alert('Check wait duration', 'Use a value from 0 to 300 seconds.'); return; }
      data = { seconds };
    }
    const node = { id, type: stepType, data };
    const nodes = current.concat(node);
    const edges = parsedEdges(selWf);
    if (current.length) edges.push({ id: 'edge-' + id, source: String(current[current.length - 1].id), target: id });
    try {
      await api(`/api/workflows/${selWf.id}`, { method: 'PUT', body: JSON.stringify({ nodes, edges }) });
      const updated = { ...selWf, nodes: JSON.stringify(nodes), edges: JSON.stringify(edges) };
      setSelWf(updated);
      setWfs((old) => old.map((wf) => wf.id === updated.id ? updated : wf));
      setStepMessage('');
    } catch (e) { Alert.alert('Could not add step', String(e.message || e)); }
  };
  const removeStep = async (nodeId) => {
    const nodes = parsedNodes(selWf).filter((n) => String(n.id) !== String(nodeId));
    // Keep the remaining steps in a simple, deterministic sequence.
    const orderedEdges = nodes.slice(1).map((n, i) => ({ id: 'edge-' + n.id, source: String(nodes[i].id), target: String(n.id) }));
    try {
      await api(`/api/workflows/${selWf.id}`, { method: 'PUT', body: JSON.stringify({ nodes, edges: orderedEdges }) });
      const updated = { ...selWf, nodes: JSON.stringify(nodes), edges: JSON.stringify(orderedEdges) };
      setSelWf(updated);
      setWfs((old) => old.map((wf) => wf.id === updated.id ? updated : wf));
    } catch (e) { Alert.alert('Could not remove step', String(e.message || e)); }
  };
  const activeBots = (bots || []).filter((b) => !b.archived);
  const workflowNodes = parsedNodes(selWf);

  return (
    <View style={W.screen}>
      <WebTopBar title="Workflow Builder" showBack conn={conn} showSearch showNew={false}
        account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16, paddingTop: 10 }}>
          <View style={{ flexDirection: 'row', gap: 8, marginBottom: 14, alignItems: 'center' }}>
            <TextInput style={[W.rowInput, { flex: 1 }]} value={newName} onChangeText={setNewName} placeholder="New workflow name" placeholderTextColor={C.muted} />
            <Pressable onPress={createWf} style={[W.tlChip, { backgroundColor: C.solid }]}>
              <Text style={[W.tlChipT, { color: C.onSolid }]}>Create</Text>
            </Pressable>
            <Pressable onPress={loadWfs} style={W.tlChip}>
              <Text style={W.tlChipT}>Refresh</Text>
            </Pressable>
          </View>
          {selWf ? (
            <>
              <View style={[W.card, { backgroundColor: '#F2F6FF', borderColor: C.primaryBorder }]}>
                <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
                  <View style={[W.teamEmoji, { backgroundColor: '#E6EEFF' }]}><Icon name="swarm" size={19} color={C.primary} /></View>
                  <View style={{ flex: 1, minWidth: 0 }}>
                    <Text style={W.gName} numberOfLines={1}>{selWf.name}</Text>
                    <Text style={W.gSub}>Manual workflow · {workflowNodes.length} {workflowNodes.length === 1 ? 'step' : 'steps'}</Text>
                  </View>
                  <Pressable onPress={() => setSelWf(null)} style={W.pillBtn}><Text style={W.pillBtnT}>Back</Text></Pressable>
                </View>
              </View>
              <Text style={[W.section, { marginBottom: 8 }]}>Build steps</Text>
              {!workflowNodes.length ? (
                <View style={W.card}>
                  <Text style={W.gName}>Start with a Bot message</Text>
                  <Text style={[W.gSub, { marginTop: 5, lineHeight: 19 }]}>Add a message step or a timed wait. Steps run in order when you press Run.</Text>
                </View>
              ) : workflowNodes.map((node, i) => {
                const data = node.data || {};
                const bot = activeBots.find((b) => b.id === data.bot_id);
                const label = node.type === 'bot_message' ? `Send to ${bot ? bot.name : 'Bot'}` : `Wait ${Number(data.seconds || 0)} seconds`;
                return (
                  <View key={node.id || i} style={W.grow}>
                    <View style={{ width: 30, height: 30, borderRadius: 15, backgroundColor: C.primarySoft, alignItems: 'center', justifyContent: 'center' }}>
                      <Text style={{ color: C.primary, fontWeight: '800', fontSize: 12 }}>{i + 1}</Text>
                    </View>
                    <View style={{ flex: 1, minWidth: 0 }}>
                      <Text style={W.gName}>{label}</Text>
                      {node.type === 'bot_message' ? <Text style={W.gSub} numberOfLines={2}>{data.message || ''}</Text> : null}
                    </View>
                    <Pressable onPress={() => removeStep(node.id)} hitSlop={8}><Text style={{ color: C.bad, fontWeight: '800', padding: 5 }}>×</Text></Pressable>
                  </View>
                );
              })}
              <View style={W.card}>
                <Text style={[W.gName, { marginBottom: 10 }]}>Add a step</Text>
                <View style={{ flexDirection: 'row', gap: 8, marginBottom: 10 }}>
                  {[["bot_message", 'Bot message'], ['wait', 'Wait']].map(([type, label]) => (
                    <Pressable key={type} onPress={() => setStepType(type)} style={[W.pillBtn, stepType === type && { backgroundColor: C.primary }]}>
                      <Text style={[W.pillBtnT, stepType === type && { color: C.onSolid }]}>{label}</Text>
                    </Pressable>
                  ))}
                </View>
                {stepType === 'bot_message' ? (
                  <>
                    {activeBots.length > 1 ? <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginBottom: 8 }}>{activeBots.map((b) => (
                      <Pressable key={b.id} onPress={() => setStepBot(b.id)} style={[W.pillBtn, (stepBot || activeBots[0].id) === b.id && { backgroundColor: C.primary }]}>
                        <Text style={[W.pillBtnT, (stepBot || activeBots[0].id) === b.id && { color: C.onSolid }]}>{b.emoji || '🤖'} {b.name}</Text>
                      </Pressable>
                    ))}</View> : null}
                  <TextInput style={[W.input, { minHeight: 74, textAlignVertical: 'top' }]} value={stepMessage} onChangeText={setStepMessage} placeholder="What should the Bot do?" placeholderTextColor={C.muted} multiline />
                  </>
                ) : <TextInput style={W.input} value={waitSeconds} onChangeText={setWaitSeconds} keyboardType="number-pad" placeholder="Seconds (0–300)" placeholderTextColor={C.muted} />}
                <Pressable onPress={addStep} style={[W.wideBlack, { marginTop: 10 }]}><Text style={W.wideBlackT}>＋ Add step</Text></Pressable>
              </View>
              <View style={{ flexDirection: 'row', gap: 8, marginHorizontal: 14, marginTop: 2 }}>
                <Pressable onPress={runWf} disabled={loading || !workflowNodes.length} style={[W.wideBlack, { flex: 1, opacity: loading || !workflowNodes.length ? 0.5 : 1 }]}>
                  <Text style={W.wideBlackT}>{loading ? 'Loading…' : '▶ Run workflow'}</Text>
                </Pressable>
              </View>
              <Text style={W.section}>Recent runs</Text>
              {loading ? <Text style={W.mutedC}>Loading runs…</Text> : !runs.length ? <Text style={W.mutedC}>No runs yet.</Text> : runs.map((r) => (
                <View key={r.id} style={W.tlRow}>
                  <View style={[W.tlDot, { backgroundColor: r.status === 'completed' ? C.ok : r.status === 'running' ? C.work : C.bad }]} />
                  <View style={{ flex: 1, minWidth: 0 }}>
                    <Text style={W.tlWho} numberOfLines={1}>Run #{String(r.id).slice(-4)}</Text>
                    <Text style={W.tlWhen}>{r.status || 'unknown'} · {r.steps || workflowNodes.length} steps</Text>
                  </View>
                </View>
              ))}
            </>
          ) : (
          <>
          <Text style={[W.section, { marginBottom: 8 }]}>My workflows</Text>
          {wfs.length ? (
            wfs.map((w) => (
              <Pressable key={w.id} onPress={() => { setSelWf(w); setStepBot(''); }} style={W.grow}>
                <View style={[W.teamEmoji, { backgroundColor: C.primarySoft }]}><Icon name="swarm" size={18} color={C.primary} /></View>
                <View style={{ flex: 1, minWidth: 0 }}>
                  <Text style={W.gName} numberOfLines={1}>{w.name}</Text>
                  <Text style={W.gSub}>{parsedNodes(w).length} steps · {w.status || 'active'}</Text>
                </View>
                <Text style={{ color: C.primary, fontWeight: '800' }}>›</Text>
              </Pressable>
            ))
          ) : (
            <>
              <View style={W.card}>
                <View style={{ flexDirection: 'row', alignItems: 'center', gap: 12 }}>
                  <View style={[W.teamEmoji, { width: 50, height: 50, backgroundColor: C.primarySoft }]}><Icon name="swarm" size={24} color={C.primary} /></View>
                  <View style={{ flex: 1 }}>
                    <Text style={W.gName}>Build a workflow</Text>
                    <Text style={[W.gSub, { lineHeight: 18, marginTop: 4 }]}>Connect Bot messages and timed steps, then run the sequence from your phone.</Text>
                  </View>
                </View>
              </View>
              <Text style={W.mutedC}>Create your first workflow above to get started.</Text>
            </>
          )}
          </>
          )}
        </View>
      </ScrollView>
    </View>
  );
}

// ============================================================================
// PRIORITY: ANALYTICS DASHBOARD (Beats Both)
// ============================================================================
export function AnalyticsView({ bots, conn, account, onAvatar }) {
  const [botStats, setBotStats] = useState([]);
  const [sysStats, setSysStats] = useState(null);
  const [loading, setLoading] = useState(false);

  const loadBotStats = useCallback(async () => {
    try {
      const d = await api('/api/analytics/bots');
      setBotStats(d.bots || []);
    } catch (e) { setBotStats([]); }
  }, []);

  const loadSysStats = useCallback(async () => {
    try {
      const d = await api('/api/analytics/system');
      setSysStats(d);
    } catch (e) { setSysStats(null); }
  }, []);

  useEffect(() => { loadBotStats(); loadSysStats(); }, [loadBotStats, loadSysStats]);

  return (
    <View style={W.screen}>
      <WebTopBar title="Analytics" showBack conn={conn} showSearch showNew={false}
        account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16, paddingTop: 10 }}>
          <Text style={[W.section, { marginBottom: 8 }]}>System Overview</Text>
          <View style={{ flexDirection: 'row', gap: 8, flexWrap: 'wrap', marginBottom: 16 }}>
            {[sysStats ? [
              { label: 'Total Bots', val: sysStats.bots || 0 },
              { label: 'Threads', val: sysStats.threads || 0 },
              { label: 'Turns', val: sysStats.total_turns || 0 },
              { label: 'Actions', val: sysStats.total_actions || 0 },
              { label: 'Week Tokens', val: sysStats.week_tokens || 0 },
              { label: 'Uptime (h)', val: sysStats.uptime_hours || 0 },
            ] : []].map((item) => (
              <View key={item.label} style={[W.tlChip, { backgroundColor: C.solid }]}>
                <Text style={[W.tlChipT, { color: C.onSolid }]}>{item.label}</Text>
                <Text style={[W.tlChipT, { color: C.onSolid, fontWeight: '800' }]}>{item.val}</Text>
              </View>
            ))}
          </View>
          <Text style={[W.section, { marginBottom: 8 }]}>Bot Performance</Text>
          {!botStats.length ? <Text style={W.mutedC}>No bot data yet.</Text> : (
            botStats.map((b) => (
              <View key={b.bot_id} style={W.tlRow}>
                <View style={[W.tlDot, { backgroundColor: C.solid }]} />
                <View style={{ flex: 1, minWidth: 0 }}>
                  <Text style={W.tlWho} numberOfLines={1}>{b.name}</Text>
                  <Text style={W.tlWhen}>{b.success_rate}% done · {b.total_steps} steps · {b.total_tokens} tok</Text>
                </View>
                <View style={{ alignItems: 'flex-end' }}>
                  <Text style={{ color: C.text, fontWeight: '600' }}>{b.total_turns}</Text>
                  <Text style={{ color: C.muted, fontSize: 10 }}>turns</Text>
                </View>
              </View>
            ))
          )}
        </View>
      </ScrollView>
    </View>
  );
}

// ============================================================================
// PRIORITY: WEBHOOKS - External Integrations (Beats Both)
// ============================================================================
export function WebhookView({ conn, account, onAvatar }) {
  const [whs, setWhs] = useState([]);
  const [mode, setMode] = useState('outbound');
  const [triggers, setTriggers] = useState([]);
  const [bots, setBots] = useState([]);
  const [triggerName, setTriggerName] = useState('');
  const [triggerPrompt, setTriggerPrompt] = useState('');
  const [triggerBot, setTriggerBot] = useState('');
  const [triggerProvider, setTriggerProvider] = useState('token');
  const [triggerSecret, setTriggerSecret] = useState('');
  const [triggerBusy, setTriggerBusy] = useState('');
  const [loading, setLoading] = useState(false);
  const [whName, setWhName] = useState('');
  const [whUrl, setWhUrl] = useState('');

  const loadWhs = useCallback(async () => {
    try { const d = await api('/api/webhooks'); setWhs(d.webhooks || []); } catch (e) { setWhs([]); }
  }, []);
  const loadTriggers = useCallback(async () => {
    try {
      const [ts, bs] = await Promise.all([api('/api/triggers'), api('/api/bots')]);
      const botRows = Array.isArray(bs) ? bs : (bs.bots || []);
      setTriggers(Array.isArray(ts) ? ts : []);
      setBots(botRows.filter((b) => !b.archived));
      setTriggerBot((current) => current || (botRows.find((b) => !b.archived) || {}).id || '');
    } catch (e) { setTriggers([]); setBots([]); }
  }, []);

  const createWh = async () => {
    const name = (whName || '').trim();
    const url = (whUrl || '').trim();
    if (!name || !url) return;
    try {
      await api('/api/webhooks', { method: 'POST', body: JSON.stringify({ name, url, events: ['message', 'turn_done'] }) });
      setWhName('');
      setWhUrl('');
      await loadWhs();
    } catch (e) { Alert.alert('Error', String(e.message || e)); }
  };

  const testWh = async (id, url) => {
    try {
      const d = await api(`/api/webhooks/${id}/test`, { method: 'POST', body: JSON.stringify({}) });
      Alert.alert('Test Result', `Status: ${d.status}\n${d.body || ''}`);
    } catch (e) { Alert.alert('Error', String(e.message || e)); }
  };

  const createTrigger = async () => {
    if (!triggerBot || !triggerName.trim() || !triggerPrompt.trim() || (triggerProvider !== 'token' && !triggerSecret.trim())) {
      Alert.alert('Complete trigger details', 'Choose a bot and enter a name, instructions, and provider signing secret when using signed events.');
      return;
    }
    setTriggerBusy('create');
    try {
      await api('/api/triggers', { method: 'POST', body: JSON.stringify({ bot_id: triggerBot, name: triggerName.trim(), prompt: triggerPrompt.trim(), enabled: true, provider: triggerProvider, signing_secret: triggerSecret }) });
      setTriggerName(''); setTriggerPrompt(''); setTriggerSecret('');
      await loadTriggers();
    } catch (e) { Alert.alert('Could not create trigger', String(e.message || e)); }
    setTriggerBusy('');
  };
  const triggerAction = async (trigger, action) => {
    setTriggerBusy(trigger.id + action);
    try {
      if (action === 'rotate') {
        Alert.alert('Rotate webhook URL?', 'The old URL stops working immediately.', [
          { text: 'Cancel', style: 'cancel' },
          { text: 'Rotate', style: 'destructive', onPress: async () => {
            try { await api(`/api/triggers/${encodeURIComponent(trigger.id)}/rotate`, { method: 'POST' }); await loadTriggers(); }
            catch (e) { Alert.alert('Could not rotate URL', String(e.message || e)); }
            setTriggerBusy('');
          } },
        ]);
        return;
      }
      if (action === 'delete') {
        Alert.alert('Delete trigger?', 'Any systems using its webhook URL will stop triggering this bot.', [
          { text: 'Cancel', style: 'cancel' },
          { text: 'Delete', style: 'destructive', onPress: async () => {
            try { await api(`/api/triggers/${encodeURIComponent(trigger.id)}`, { method: 'DELETE' }); await loadTriggers(); }
            catch (e) { Alert.alert('Could not delete trigger', String(e.message || e)); }
            setTriggerBusy('');
          } },
        ]);
        return;
      }
      await api(`/api/triggers/${encodeURIComponent(trigger.id)}`, { method: 'PUT', body: JSON.stringify({ enabled: !trigger.enabled }) });
      await loadTriggers();
    } catch (e) { Alert.alert('Could not update trigger', String(e.message || e)); }
    setTriggerBusy('');
  };

  useEffect(() => { loadWhs(); loadTriggers(); }, [loadWhs, loadTriggers]);

  return (
    <View style={W.screen}>
      <WebTopBar title="Webhooks" showBack conn={conn} showSearch showNew={false}
        account={account} onAvatar={onAvatar} />
      <View style={{ flexDirection: 'row', gap: 8, paddingHorizontal: 16, paddingTop: 10 }}>
        {['outbound', 'triggers'].map((v) => <Pressable key={v} onPress={() => setMode(v)} style={[W.tlChip, mode === v && { backgroundColor: C.solid }]}><Text style={[W.tlChipT, mode === v && { color: C.onSolid }]}>{v === 'outbound' ? 'Outgoing webhooks' : 'Event triggers'}</Text></Pressable>)}
      </View>
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16, paddingTop: 10 }}>
          {mode === 'triggers' ? <>
            <View style={[W.museCard, { padding: 13, gap: 8, marginBottom: 14 }]}>
              <Text style={W.tlWho}>Start a bot from an external event</Text>
              <Text style={W.museSub}>Create a private webhook URL. A POST with JSON starts a new bot task. Treat its URL like a password.</Text>
              <ScrollView keyboardShouldPersistTaps="handled" horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 7 }}>
                {bots.map((b) => <Pressable key={b.id} onPress={() => setTriggerBot(b.id)} style={[W.tlChip, triggerBot === b.id && { backgroundColor: C.solid }]}><Text style={[W.tlChipT, triggerBot === b.id && { color: C.onSolid }]}>{b.name}</Text></Pressable>)}
              </ScrollView>
              {!bots.length && <Text style={W.mutedC}>Create a bot before adding a trigger.</Text>}
              <TextInput style={W.rowInput} value={triggerName} onChangeText={setTriggerName} placeholder="Trigger name" placeholderTextColor={C.muted} />
              <Text style={W.museSub}>Delivery authentication</Text>
              <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 7 }}>
                {[['token', 'Generic secret URL'], ['github', 'GitHub signature'], ['slack', 'Slack signature'], ['svix', 'Svix signature']].map(([provider, label]) => <Pressable key={provider} onPress={() => setTriggerProvider(provider)} style={[W.tlChip, triggerProvider === provider && { backgroundColor: C.solid }]}><Text style={[W.tlChipT, triggerProvider === provider && { color: C.onSolid }]}>{label}</Text></Pressable>)}
              </View>
              {triggerProvider !== 'token' ? <TextInput style={W.rowInput} value={triggerSecret} onChangeText={setTriggerSecret} placeholder={triggerProvider === 'svix' ? 'Provider signing secret (whsec_...)' : 'Provider signing secret'} placeholderTextColor={C.muted} autoCapitalize="none" secureTextEntry /> : null}
              <Text style={W.museSub}>{triggerProvider === 'token' ? 'Anyone with the private URL can trigger this Bot.' : 'Requests are checked against the provider signature and replay window; the signing secret is stored in the encrypted secret store.'}</Text>
              <TextInput style={[W.input, { minHeight: 82, textAlignVertical: 'top' }]} value={triggerPrompt} onChangeText={setTriggerPrompt} placeholder="What should the bot do when this event arrives?" placeholderTextColor={C.muted} multiline />
              <Pressable onPress={createTrigger} disabled={triggerBusy === 'create' || !bots.length} style={[W.tlChip, { backgroundColor: C.solid, alignSelf: 'flex-start', opacity: triggerBusy === 'create' || !bots.length ? 0.55 : 1 }]}><Text style={[W.tlChipT, { color: C.onSolid }]}>{triggerBusy === 'create' ? 'Creating…' : 'Create trigger'}</Text></Pressable>
            </View>
            {!triggers.length ? <Text style={W.mutedC}>No event triggers yet.</Text> : triggers.map((t) => {
              const base = String(conf().base || '').replace(/\/$/, '');
              const url = base + (t.url || '');
              return <View key={t.id} style={[W.museCard, { padding: 12, marginBottom: 8, gap: 5 }]}>
                <View style={{ flexDirection: 'row', alignItems: 'center', gap: 7 }}><View style={[W.tlDot, { backgroundColor: t.enabled ? C.ok : C.muted }]} /><Text style={[W.tlWho, { flex: 1 }]} numberOfLines={1}>{t.name}</Text><Text style={W.museSub}>{t.bot_name}</Text></View>
                <Text selectable style={[W.museSub, { color: C.primary }]}>{url}</Text>
                <Text style={W.museSub}>{t.signed ? `${String(t.provider || '').toUpperCase()} signed events · ` : 'Secret URL · '}{Number(t.fire_count || 0)} runs{t.last_fired_at ? ` · last ${new Date(Number(t.last_fired_at) * 1000).toLocaleString()}` : ''}</Text>
                <Text style={W.museSub} numberOfLines={3}>{t.prompt}</Text>
                <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 7, marginTop: 3 }}>
                  <Pressable onPress={() => triggerAction(t, 'toggle')} disabled={!!triggerBusy} style={W.tlChip}><Text style={W.tlChipT}>{t.enabled ? 'Disable' : 'Enable'}</Text></Pressable>
                  <Pressable onPress={() => triggerAction(t, 'rotate')} disabled={!!triggerBusy} style={W.tlChip}><Text style={W.tlChipT}>Rotate URL</Text></Pressable>
                  <Pressable onPress={() => triggerAction(t, 'delete')} disabled={!!triggerBusy} style={[W.tlChip, { backgroundColor: C.badSoft }]}><Text style={[W.tlChipT, { color: C.bad }]}>Delete</Text></Pressable>
                </View>
              </View>;
            })}
          </> : <>
          <View style={{ gap: 8, marginBottom: 14 }}>
            <TextInput style={W.rowInput} value={whName} onChangeText={setWhName} placeholder="Webhook name" placeholderTextColor={C.muted} />
            <TextInput style={W.rowInput} value={whUrl} onChangeText={setWhUrl} placeholder="https://hooks.example.com/..." placeholderTextColor={C.muted} autoCapitalize="none" />
            <Pressable onPress={createWh} style={[W.tlChip, { backgroundColor: C.solid, alignSelf: 'flex-start' }]}>
              <Text style={[W.tlChipT, { color: C.onSolid }]}>Create Webhook</Text>
            </Pressable>
          </View>
          <Text style={[W.section, { marginBottom: 8 }]}>Webhooks</Text>
          {!whs.length ? <Text style={W.mutedC}>No webhooks yet.</Text> : (
            whs.map((w) => (
              <View key={w.id} style={W.tlRow}>
                <View style={[W.tlDot, { backgroundColor: w.active ? C.ok : C.bad }]} />
                <View style={{ flex: 1, minWidth: 0 }}>
                  <Text style={W.tlWho} numberOfLines={1}>{w.name}</Text>
                  <Text style={W.tlWhen}>{w.url}</Text>
                </View>
                <Pressable onPress={() => testWh(w.id, w.url)} style={[W.tlChip, { backgroundColor: C.solid }]}>
                  <Text style={[W.tlChipT, { color: C.onSolid }]}>Test</Text>
                </Pressable>
              </View>
            ))
          )}
          </>}
        </View>
      </ScrollView>
    </View>
  );
}

// ============================================================================
// PRIORITY: MEMORY SYSTEM - Smart Memory Management
// ============================================================================
export function MemoryView({ bots, conn, account, onAvatar, onOpenThread }) {
  const [botId, setBotId] = useState(null);
  const [mem, setMem] = useState([]);
  const [q, setQ] = useState('');
  const [loading, setLoading] = useState(false);
  const [memText, setMemText] = useState('');
  const [memKind, setMemKind] = useState('fact');
  const [kindFilter, setKindFilter] = useState('all');
  const [stats, setStats] = useState(null);
  const [editing, setEditing] = useState(null);
  const [mode, setMode] = useState('memory');
  const [recallQuery, setRecallQuery] = useState('');
  const [recallResults, setRecallResults] = useState(null);

  const loadMem = useCallback(async (id) => {
    if (!id) return;
    setLoading(true);
    try {
      const [d, s] = await Promise.all([
        api(`/api/bots/${id}/memory/search?q=${encodeURIComponent(q)}`),
        api(`/api/bots/${id}/memory/stats`),
      ]);
      setMem(d.memories || []);
      setStats(s || null);
    } catch (e) { setMem([]); }
    setLoading(false);
  }, [q]);

  const addMem = async () => {
    if (!botId) return;
    const text = (memText || '').trim();
    if (!text) return;
    try {
      await api(`/api/bots/${botId}/memory/bulk`, { method: 'POST', body: JSON.stringify({ items: [{ text, kind: memKind || 'fact' }] }) });
      setMemText('');
      await loadMem(botId);
    } catch (e) { Alert.alert('Error', String(e.message || e)); }
  };

  useEffect(() => { if (botId) loadMem(botId); }, [botId, q, loadMem]);
  const shownMem = mem.filter((m) => {
    if (kindFilter === 'all') return true;
    const k = String(m.kind || '').toLowerCase();
    if (kindFilter === 'files') return /file|document|attachment/.test(k);
    return k === kindFilter || k === kindFilter.slice(0, -1);
  });
  const removeMemory = (m) => Alert.alert('Delete memory?', String(m.text || '').slice(0, 120), [
    { text: 'Cancel', style: 'cancel' },
    { text: 'Delete', style: 'destructive', onPress: async () => {
      try { await api(`/api/bots/${botId}/memory/${m.id}`, { method: 'DELETE' }); await loadMem(botId); }
      catch (e) { Alert.alert('Could not delete memory', String(e.message || e)); }
    } },
  ]);
  const saveMemory = async () => {
    if (!editing || !botId || !String(editing.text || '').trim()) return;
    try {
      await api(`/api/bots/${botId}/memory/${editing.id}`, { method: 'PUT', body: JSON.stringify({ text: editing.text, kind: editing.kind }) });
      setEditing(null); await loadMem(botId);
    } catch (e) { Alert.alert('Could not save memory', String(e.message || e)); }
  };
  const togglePinned = async (m) => {
    try { await api(`/api/bots/${botId}/memory/${m.id}`, { method: 'PUT', body: JSON.stringify({ pinned: !m.pinned }) }); await loadMem(botId); }
    catch (e) { Alert.alert('Could not update memory', String(e.message || e)); }
  };
  const recall = async () => {
    if (recallQuery.trim().length < 2) return;
    setRecallResults(null);
    try { const d = await api(`/api/search/global?q=${encodeURIComponent(recallQuery)}&kinds=messages,conversations&limit=40`); setRecallResults(d.results || []); }
    catch (e) { setRecallResults([]); Alert.alert('Conversation search failed', String(e.message || e)); }
  };

  return (
    <View style={W.screen}>
      <WebTopBar title="Memory & Knowledge" showBack conn={conn} showSearch showNew={false}
        account={account} onAvatar={onAvatar} />
      <ScrollView contentContainerStyle={{ paddingBottom: 30 }} showsVerticalScrollIndicator={false} keyboardShouldPersistTaps="handled">
        <View style={{ paddingHorizontal: 16, paddingTop: 10 }}>
          <View style={{ flexDirection: 'row', gap: 8, marginBottom: 12 }}>
            {['memory', 'recall'].map((v) => <Pressable key={v} onPress={() => setMode(v)} style={[W.tlChip, mode === v && { backgroundColor: C.solid }]}><Text style={[W.tlChipT, mode === v && { color: C.onSolid }]}>{v === 'memory' ? 'Agent memory' : 'Conversation recall'}</Text></Pressable>)}
          </View>
          {mode === 'recall' ? <>
            <View style={{ flexDirection: 'row', gap: 8, marginBottom: 12 }}><TextInput value={recallQuery} onChangeText={setRecallQuery} onSubmitEditing={recall} placeholder="Search past conversations…" placeholderTextColor={C.muted} style={[W.input, { flex: 1 }]} /><Pressable onPress={recall} style={[W.tlChip, { backgroundColor: C.solid }]}><Text style={[W.tlChipT, { color: C.onSolid }]}>Search</Text></Pressable></View>
            {recallResults === null ? <Text style={W.mutedC}>Search agent conversations and messages. Results are limited to your agents.</Text> : !recallResults.length ? <Text style={W.mutedC}>No matching conversation history.</Text> : recallResults.map((r) => <Pressable key={r.type + r.id} onPress={() => r.thread_id && onOpenThread && onOpenThread(r.thread_id, r.title, r.bot_id)} style={[W.museCard, { padding: 12, marginBottom: 8 }]}><Text style={W.tlWho}>{r.bot_name || 'Agent'} · {r.type}</Text><Text style={[W.museSub, { marginTop: 3 }]} numberOfLines={4}>{r.snippet || r.title}</Text><Text style={[W.museSub, { color: C.primary, marginTop: 5 }]}>{r.thread_id ? 'Open conversation →' : 'Conversation summary'}</Text></Pressable>)}
          </> : <>
          <ScrollView keyboardShouldPersistTaps="handled" horizontal showsHorizontalScrollIndicator={false} style={{ marginBottom: 14 }} contentContainerStyle={{ flexDirection: 'row', gap: 8 }}>
            <Pressable onPress={() => setBotId(null)} style={W.tlChip}>
              <Text style={W.tlChipT}>Select Bot</Text>
            </Pressable>
            {(bots || []).filter((b) => !b.archived).map((b) => (
              <Pressable key={b.id} onPress={() => setBotId(b.id)} style={[W.tlChip, botId === b.id && { backgroundColor: C.solid }]}>
                <Text style={[W.tlChipT, botId === b.id && { color: C.onSolid }]}>{b.name}</Text>
              </Pressable>
            ))}
          </ScrollView>
          {botId && (
            <>
              <View style={[W.museCard, { padding: 13, marginBottom: 10, backgroundColor: C.primarySoft }]}>
                <Text style={{ color: C.text, fontWeight: '800', fontSize: 16 }}>{Number(stats && stats.total || 0).toLocaleString()} memories</Text>
                <Text style={[W.museSub, { marginTop: 3 }]}>Pinned memories are included with every agent turn. Unpinned facts can be retrieved through memory search.</Text>
              </View>
              <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 7, marginBottom: 9 }}>
                {['fact', 'preference', 'context', 'file'].map((k) => <Pressable key={k} onPress={() => setMemKind(k)} style={[W.tlChip, memKind === k && { backgroundColor: C.solid }]}><Text style={[W.tlChipT, memKind === k && { color: C.onSolid }]}>{k[0].toUpperCase() + k.slice(1)}</Text></Pressable>)}
              </View>
              <View style={{ flexDirection: 'row', gap: 8, marginBottom: 10, alignItems: 'center' }}>
                <TextInput style={[W.rowInput, { flex: 1, minWidth: 0 }]} value={memText} onChangeText={setMemText} placeholder="Add a memory" placeholderTextColor={C.muted} />
                <Pressable onPress={addMem} style={[W.tlChip, { backgroundColor: C.solid }]}>
                  <Text style={[W.tlChipT, { color: C.onSolid }]}>Add</Text>
                </Pressable>
              </View>
              <TextInput
                placeholder="Search memories..."
                value={q}
                onChangeText={setQ}
                style={[W.input, { marginBottom: 10 }]}
              />
              <ScrollView keyboardShouldPersistTaps="handled" horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ flexDirection: 'row', gap: 7, marginBottom: 9 }}>
                {['all', 'facts', 'preferences', 'context', 'files'].map((k) => <Pressable key={k} onPress={() => setKindFilter(k)} style={[W.tlChip, kindFilter === k && { backgroundColor: C.primarySoft }]}><Text style={[W.tlChipT, kindFilter === k && { color: C.primary }]}>{k[0].toUpperCase() + k.slice(1)}</Text></Pressable>)}
              </ScrollView>
              {!shownMem.length ? <Text style={W.mutedC}>{loading ? 'Searching…' : 'No matching memories yet.'}</Text> : (
                shownMem.map((m) => (
                  <View key={m.id} style={[W.museCard, { padding: 12, marginBottom: 8 }]}>
                    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}><View style={[W.tlDot, { backgroundColor: m.pinned ? C.orangeT : C.primary }]} /><Text style={[W.tlWho, { flex: 1 }]}>{String(m.kind || 'fact').replace(/_/g, ' ')}{m.pinned ? ' · pinned' : ''}</Text><Pressable onPress={() => togglePinned(m)} style={W.tlChip}><Text style={W.tlChipT}>{m.pinned ? 'Unpin' : 'Pin'}</Text></Pressable></View>
                    {editing && String(editing.id) === String(m.id) ? <><TextInput value={editing.text} onChangeText={(text) => setEditing((x) => ({ ...x, text }))} multiline style={[W.input, { minHeight: 74, textAlignVertical: 'top', marginTop: 9 }]} /><View style={{ flexDirection: 'row', gap: 8, marginTop: 8 }}><Pressable onPress={saveMemory} style={[W.tlChip, { backgroundColor: C.solid }]}><Text style={[W.tlChipT, { color: C.onSolid }]}>Save</Text></Pressable><Pressable onPress={() => setEditing(null)} style={W.tlChip}><Text style={W.tlChipT}>Cancel</Text></Pressable></View></> : <Text style={[W.tlWhen, { marginTop: 5 }]}>{m.text}</Text>}
                    {!!m.source && <Text style={[W.museSub, { marginTop: 4 }]}>Source: {m.source}</Text>}
                    <View style={{ flexDirection: 'row', gap: 8, marginTop: 8 }}><Pressable onPress={() => setEditing({ id: m.id, text: m.text || '', kind: m.kind || 'fact' })} style={W.tlChip}><Text style={W.tlChipT}>Edit</Text></Pressable><Pressable onPress={() => removeMemory(m)} style={W.tlChip}><Text style={[W.tlChipT, { color: C.bad }]}>Delete</Text></Pressable></View>
                  </View>
                ))
              )}
            </>
          )}
          </>}
        </View>
      </ScrollView>
    </View>
  );
}
export function ComputerView({ bots, busy, conn, account, onAvatar, onScreen }) {
  const [st, setSt] = useState(null);
  const [cmd, setCmd] = useState('');
  const [busyT, setBusyT] = useState(false);
  const load = useCallback(async () => {
    try { setSt(await api('/api/computer')); } catch (e) { setSt({ error: String(e.message || e) }); }
  }, []);
  useEffect(() => { load(); }, [load]);
  const recover = async () => {
    try { await api('/api/computer/restart', { method: 'POST', body: '{}' }); Alert.alert('Recovered', 'Browser restarted.'); load(); }
    catch (e) { Alert.alert('Could not recover', String(e.message || e)); }
  };
  const reset = () => {
    Alert.alert('Reset computer', 'Erase the workspace and restart?', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Reset', style: 'destructive', onPress: async () => {
        try { await api('/api/computer/reset', { method: 'POST', body: '{}' }); Alert.alert('Reset done.'); load(); }
        catch (e) { Alert.alert('Could not reset', String(e.message || e)); }
      } },
    ]);
  };
  const runCmd = async () => {
    const c = (cmd || '').trim();
    if (!c) return;
    setBusyT(true);
    try {
      const d = await api('/api/computer/terminal', { method: 'POST', body: JSON.stringify({ command: c, timeout: 60 }) });
      Alert.alert('Exit ' + (d && d.exit != null ? d.exit : '?') + (d && d.sandbox ? ' · sandboxed' : ''), String((d && d.output) || '').slice(0, 300));
      setCmd('');
      load();
    } catch (e) { Alert.alert('Could not run', String(e.message || e)); }
    setBusyT(false);
  };
  const term = (st && Array.isArray(st.terminal) ? st.terminal : []).slice(-8).reverse();
  return (
    <View style={W.screen}>
      <WebTopBar title="Computer" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30 }} showsVerticalScrollIndicator={false}>
        <View style={{ flexDirection: 'row', gap: 8, paddingHorizontal: 14, paddingTop: 10 }}>
          <Pressable onPress={recover} style={W.pillBtn}><Text style={W.pillBtnT}>Recover browser</Text></Pressable>
          <Pressable onPress={reset} style={[W.pillBtn, { backgroundColor: C.badSoft }]}>
            <Text style={[W.pillBtnT, { color: C.bad }]}>Reset computer</Text>
          </Pressable>
        </View>
        {!!(st && st.error) && <Text style={[W.mutedC, { color: C.bad }]}>{st.error}</Text>}
        <Text style={W.section}>Bot screens</Text>
        <View style={[W.grid, { marginBottom: 4 }]}>
          {(bots || []).filter((b) => !b.archived).map((b) => {
            const info = st && st.browser && st.browser[b.id];
            const open = !!(info && info.open);
            const s = stateOf(busy, b.id);
            const chipLabel = s.key === 'work' ? 'working' : open ? 'no screen yet' : 'no screen yet';
            return (
              <View key={b.id} style={W.cpCard}>
                <View style={{ flexDirection: 'row', gap: 6, alignItems: 'center', marginBottom: 8 }}>
                  <Text style={{ fontSize: 16 }}>{b.emoji || '🤖'}</Text>
                  <Text style={{ color: C.text, fontWeight: '600', fontSize: 13, flex: 1 }} numberOfLines={1}>{b.name}</Text>
                  {s.key === 'work'
                    ? <Text style={[W.chip, { color: C.work, backgroundColor: '#e7f0ff' }]}>working</Text>
                    : <Text style={W.chip}>no screen yet</Text>}
                </View>
                <View style={W.cpThumb}>
                  {open ? (
                    <Image source={{ uri: imgUrl('/api/bots/' + b.id + '/screen.jpg?q=40'), width: '100%', height: 100 }} style={{ width: '100%', height: 100 }} resizeMode="cover" />
                  ) : <Text style={W.cpNo}>No browser tab open yet</Text>}
                </View>
                <View style={{ flexDirection: 'row', gap: 8 }}>
                  <Pressable onPress={() => onScreen(b.id, true)} style={[W.wideBlack, { flex: 1, paddingVertical: 9 }]}>
                    <Text style={{ color: '#fff', fontWeight: '700', fontSize: 12.5 }}>Take over</Text>
                  </Pressable>
                  <Pressable onPress={() => onScreen(b.id, false)} style={[W.pillBtn, { flex: 1 }]}>
                    <Text style={W.pillBtnT} numberOfLines={1}>Follow</Text>
                  </Pressable>
                </View>
              </View>
            );
          })}
        </View>
        {(bots || []).length === 0 ? <Text style={W.mutedC}>Create a Bot to give it a screen.</Text> : null}
        <Text style={W.section}>Terminal</Text>
        <View style={{ flexDirection: 'row', gap: 8, paddingHorizontal: 14, alignItems: 'center' }}>
          <TextInput
            style={[W.input, { flex: 1, fontFamily: 'monospace', paddingVertical: 9 }]}
            value={cmd}
            onChangeText={setCmd}
            placeholder="Run a command in the workspace…"
            placeholderTextColor={C.muted}
            autoCapitalize="none"
            autoCorrect={false}
            onSubmitEditing={runCmd}
          />
          <Pressable onPress={runCmd} disabled={busyT} style={[W.wideBlack, { paddingVertical: 10, opacity: busyT ? .5 : 1 }]}>
            <Text style={{ color: '#fff', fontWeight: '800', fontSize: 13 }}>{busyT ? '…' : 'Run'}</Text>
          </Pressable>
        </View>
        <View style={{ paddingHorizontal: 14, marginTop: 10 }}>
          {!term.length ? <Text style={W.mutedC}>No terminal history.</Text> : term.map((t, i) => (
            <View key={i} style={{ paddingVertical: 8, borderBottomWidth: 1, borderColor: C.line }}>
              <Text style={W.mono} numberOfLines={1}>[{t.who || 'bot'}] {t.cwd || '~'}&gt; {t.command}</Text>
              {!!t.output && <Text style={[W.mono, { color: C.muted, marginTop: 2 }]}>{String(t.output).slice(0, 400)}</Text>}
              <Text style={{ color: C.muted, fontSize: 11, marginTop: 2 }}>exit {t.exit}{t.sandbox === false ? ' · no sandbox' : ' · sandboxed'}</Text>
            </View>
          ))}
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- screen takeover
export function ScreenView({ bot, onClose, onHandback }) {
  const id = bot.id;
  const [url, setUrl] = useState('');
  const [typeText, setTypeText] = useState('');
  const [desktopErr, setDesktopErr] = useState('');
  // Live takeover ONLY (no screenshot mode): MJPEG stream served by the
  // backend on this origin — the publisher rejects WebSocket upgrades on
  // every port (502 VNC port / 403 on 8765, verified Dec 17), so noVNC
  // cannot work through it. Taps map through the REAL frame size reported
  // by the viewer page (1271x708 on the VM), never an assumed 1280x800.
  const [liveNonce, setLiveNonce] = useState(0);
  const [liveFailed, setLiveFailed] = useState(false);
  const [frameDims, setFrameDims] = useState({ w: 1280, h: 800 });
  const [shotBox, setShotBox] = useState({ w: 0, h: 0 });
  const liveTimerRef = useRef(null);
  const aliveRef = useRef(true);
  const post = async (body) => {
    try { await api('/api/bots/' + id + '/screen/input', { method: 'POST', body: JSON.stringify({ ...body, target: 'desktop' }) }); }
    catch (e) { /* ignore */ }
  };
  const ensureComputer = async () => {
    try {
      await api('/api/bots/' + encodeURIComponent(id) + '/computer', { method: 'POST', body: JSON.stringify({ action: 'open', takeover: true, viewOnly: false, ttl: 3600 }) });
      if (aliveRef.current) setDesktopErr('');
    } catch (e) {
      if (aliveRef.current) { setDesktopErr(String(e.message || e)); setLiveFailed(true); }
    }
  };
  useEffect(() => {
    aliveRef.current = true;
    api('/api/bots/' + id + '/takeover', { method: 'POST', body: JSON.stringify({ action: 'start' }) }).catch(() => {});
    ensureComputer();
    return () => { aliveRef.current = false; };
  }, [id]);
  useEffect(() => {
    setLiveFailed(false);
    const t = setTimeout(() => setLiveFailed(true), 14000);
    liveTimerRef.current = t;
    return () => clearTimeout(t);
  }, [liveNonce]);
  const onLiveMessage = (e) => {
    const m = String(e.nativeEvent.data || '');
    if (m === 'live-failed') { setLiveFailed(true); return; }
    const dm = m.match(/^live-dims:(\d+)x(\d+)$/);
    if (dm) {
      if (liveTimerRef.current) clearTimeout(liveTimerRef.current);
      setLiveFailed(false);
      setFrameDims({ w: Number(dm[1]), h: Number(dm[2]) });
    }
  };
  const retryLive = () => {
    setLiveFailed(false);
    setDesktopErr('');
    setLiveNonce((n) => n + 1);
    ensureComputer();
  };
  const hostType = async (text, enter) => {
    try { await api('/api/host/type', { method: 'POST', body: JSON.stringify({ text, enter: !!enter, bot_id: id }) }); } catch (e) { /* ignore */ }
  };
  const screenTap = async (e) => {
    const { w, h } = shotBox;
    const fw = frameDims.w || 1280;
    const fh = frameDims.h || 800;
    if (!w || !h) return;
    const scale = Math.min(w / fw, h / fh);
    if (!(scale > 0)) return;
    const x = Math.max(0, Math.min(fw - 1, Math.round((e.nativeEvent.locationX - (w - fw * scale) / 2) / scale)));
    const y = Math.max(0, Math.min(fh - 1, Math.round((e.nativeEvent.locationY - (h - fh * scale) / 2) / scale)));
    await post({ type: 'click', x, y });
  };
  const pasteFromPhone = async () => {
    // VNC-canvas paste is unreliable on mobile WebViews and the remote X
    // clipboard starts empty, so paste explicitly: phone clipboard -> the
    // same server-side typing path as the Type bar.
    try {
      const clip = await Clipboard.getStringAsync().catch(() => '');
      if (!String(clip || '').trim()) { Alert.alert('Clipboard is empty', 'Copy text on your phone first, then tap Paste.'); return; }
      await hostType(String(clip).slice(0, 4000), false);
    } catch (e) { Alert.alert('Paste failed', String(e.message || e)); }
  };
  const ins = useSafeAreaInsets();
  return (
    <View style={W.screen}>
      <View style={[W.screenBar, { paddingTop: 8 + (ins?.top || 0) }]}>
        <Pressable onPress={onClose} style={W.pillBtn}><Text style={W.pillBtnT}>‹ Back</Text></Pressable>
        <Pressable onPress={() => post({ type: 'reload' })} style={W.pillBtn}><Text style={W.pillBtnT}>⟳</Text></Pressable>
        <TextInput
          style={W.pillInput}
          value={url}
          onChangeText={setUrl}
          placeholder="Go to URL"
          placeholderTextColor={C.muted}
          autoCapitalize="none"
          autoCorrect={false}
          onSubmitEditing={() => post({ type: 'navigate', url })}
        />
        <Pressable onPress={() => post({ type: 'navigate', url })} style={W.pillBtn}><Text style={W.pillBtnT}>Go</Text></Pressable>
      </View>
      <View style={W.screenWrap} onLayout={(e) => setShotBox({ w: e.nativeEvent.layout.width, h: e.nativeEvent.layout.height })}>
        <WebView
          key={'live' + liveNonce}
          source={{ uri: imgUrl('/api/bots/' + id + '/desktop_live') }}
          style={{ flex: 1, backgroundColor: '#000' }}
          javaScriptEnabled
          domStorageEnabled
          allowsInlineMediaPlayback
          mediaPlaybackRequiresUserAction={false}
          setSupportMultipleWindows={false}
          mixedContentMode="always"
          originWhitelist={['*']}
          onMessage={onLiveMessage}
          onError={() => setLiveFailed(true)}
        />
        <Pressable style={{ position: 'absolute', top: 0, left: 0, right: 0, bottom: 0 }} onPress={screenTap} accessibilityLabel="Bot browser page. Tap to click at that point." />
        {liveFailed && (
          <View style={{ position: 'absolute', top: 0, left: 0, right: 0, bottom: 0, backgroundColor: 'rgba(0,0,0,0.85)', alignItems: 'center', justifyContent: 'center', padding: 20 }}>
            <ActivityIndicator color={C.muted} />
            <Text style={[W.mutedC, { color: '#fff', marginTop: 10, textAlign: 'center' }]}>VM is waking / reconnecting…</Text>
            {!!desktopErr && <Text style={[W.mutedC, { color: '#ffb4b4', marginTop: 6, textAlign: 'center' }]}>{desktopErr}</Text>}
            <Pressable onPress={retryLive} style={[W.pillBtn, { marginTop: 12, backgroundColor: C.primary }]}><Text style={[W.pillBtnT, { color: '#fff' }]}>Retry live stream</Text></Pressable>
          </View>
        )}
      </View>
      <Text style={[W.mutedC, { paddingHorizontal: 14, paddingTop: 4 }]}>Live browser · tap a field, then type below — text lands where the caret is</Text>
      <View style={W.screenBar}>
        <TextInput
          style={W.pillInput}
          value={typeText}
          onChangeText={setTypeText}
          placeholder="Type into the desktop…"
          placeholderTextColor={C.muted}
          autoCapitalize="none"
          autoCorrect={false}
        />
        <Pressable onPress={() => { hostType(typeText, false); setTypeText(''); }} style={W.pillBtn}><Text style={W.pillBtnT}>Type</Text></Pressable>
        <Pressable onPress={pasteFromPhone} style={W.pillBtn} accessibilityLabel="Paste phone clipboard into the desktop"><Text style={W.pillBtnT}>Paste</Text></Pressable>
        <Pressable onPress={() => hostType('', true)} style={W.pillBtn}><Text style={W.pillBtnT}>⏎</Text></Pressable>
      </View>
      <Pressable onPress={async () => {
        try { await api('/api/bots/' + id + '/takeover', { method: 'POST', body: JSON.stringify({ action: 'handback' }) }); } catch (e) { /* ignore */ }
        Alert.alert('Handed back', 'The Bot will continue.');
        onHandback && onHandback();
      }} style={[W.wideBlack, W.wide]}>
        <Text style={W.wideBlackT}>Hand back to the Bot</Text>
      </Pressable>
    </View>
  );
}

// ---------------------------------------------------------------- phone browser (in-app WebView)
// PRIMARY browser surface: the phone's own Chromium engine inside ZerotheBot —
// app-built address bar/tabs/back/forward/reload, native pinch zoom and phone
// keyboard typing into real fields, traffic via the phone's mobile/Wi-Fi IP.
// Bot tools drive this tab over the phonebrowser control channel
// (phoneBrowserBus) while this screen is open, and pause automatically while
// the user is interacting with the page. The VM MJPEG takeover (ScreenView)
// remains the fallback for when the app is closed. Tabs preserve URLs only in
// v1: switching tabs reloads that tab's page. No custom JavascriptInterface
// is exposed to web content (see phoneBrowserBus.js security note).
export function PhoneBrowserView({ conn, account, onAvatar }) {
  const ins = useSafeAreaInsets();
  const [tabs, setTabs] = useState([{ id: 1, url: 'https://example.com/', title: '' }]);
  const [activeId, setActiveId] = useState(1);
  const [addr, setAddr] = useState('https://example.com/');
  const nextId = useRef(2);
  const refs = useRef({});
  const activeRef = useRef(1);
  activeRef.current = activeId;
  const activeTab = tabs.find((t) => t.id === activeId) || tabs[0];

  const setTab = (id, url, title) => setTabs((ts) => ts.map((t) => (t.id === id ? { ...t, url: url || t.url, title: title || t.title } : t)));
  const goAddr = () => {
    let u = String(addr || '').trim();
    if (!u) return;
    if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(u)) u = 'https://' + u;
    setTab(activeId, u, '');
  };
  const newTab = () => {
    if (tabs.length >= 5) return;
    const id = nextId.current++;
    setTabs((ts) => [...ts, { id, url: 'about:blank', title: 'New tab' }]);
    setActiveId(id);
    setAddr('');
  };
  const closeTab = (id) => {
    if (tabs.length <= 1) return;
    const rest = tabs.filter((t) => t.id !== id);
    setTabs(rest);
    if (id === activeId) { setActiveId(rest[0].id); setAddr(rest[0].url || ''); }
  };
  const injectTouchBeacon = (id) => {
    const r = refs.current[id];
    if (r) r.injectJavaScript("(function(){if(window.__pbTouch)return;window.__pbTouch=true;var h=function(){window.ReactNativeWebView.postMessage(JSON.stringify({pbid:'interaction'}))};document.addEventListener('touchstart',h,true);document.addEventListener('mousedown',h,true)})();true;");
  };

  useEffect(() => {
    pbRegisterExecutor({
      inject: (js) => { const r = refs.current[activeRef.current]; if (r) r.injectJavaScript(js); },
    });
    return () => pbRegisterExecutor(null);
  }, []);

  return (
    <View style={W.screen}>
      <WebTopBar title="Browser (this phone)" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <View style={[W.screenBar, { paddingTop: 6 }]}>
        <Pressable onPress={() => { const r = refs.current[activeId]; if (r) r.goBack(); }} style={W.pillBtn}><Text style={W.pillBtnT}>‹</Text></Pressable>
        <Pressable onPress={() => { const r = refs.current[activeId]; if (r) r.goForward(); }} style={W.pillBtn}><Text style={W.pillBtnT}>›</Text></Pressable>
        <Pressable onPress={() => { const r = refs.current[activeId]; if (r) r.reload(); }} style={W.pillBtn}><Text style={W.pillBtnT}>⟳</Text></Pressable>
        <TextInput
          style={W.pillInput}
          value={addr}
          onChangeText={setAddr}
          autoCapitalize="none"
          autoCorrect={false}
          returnKeyType="go"
          onSubmitEditing={goAddr}
          placeholder="Search or type a URL"
          placeholderTextColor={C.muted}
        />
        <Pressable onPress={goAddr} style={W.pillBtn}><Text style={W.pillBtnT}>Go</Text></Pressable>
        <Pressable onPress={newTab} style={W.pillBtn} accessibilityLabel="New tab"><Text style={W.pillBtnT}>＋</Text></Pressable>
      </View>
      {tabs.length > 0 && (
        <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ paddingHorizontal: 8, paddingVertical: 5, gap: 6 }}>
          {tabs.map((t) => (
            <Pressable key={t.id} onPress={() => { setActiveId(t.id); setAddr(t.url || ''); }} style={{ flexDirection: 'row', alignItems: 'center', gap: 6, paddingHorizontal: 10, paddingVertical: 6, borderRadius: 999, borderWidth: 1, borderColor: C.line, backgroundColor: t.id === activeId ? C.solid : C.bg }}>
              <Text style={{ fontSize: 12, fontWeight: '600', color: t.id === activeId ? C.onSolid : C.text }} numberOfLines={1}>{String(t.title || t.url || 'New tab').slice(0, 24)}</Text>
              {tabs.length > 1 && (
                <Pressable onPress={() => closeTab(t.id)} hitSlop={6} accessibilityLabel="Close tab">
                  <Text style={{ fontSize: 12, fontWeight: '700', color: t.id === activeId ? C.onSolid : C.muted }}>×</Text>
                </Pressable>
              )}
            </Pressable>
          ))}
        </ScrollView>
      )}
      <View style={{ flex: 1, backgroundColor: '#fff' }}>
        {activeTab && (
          <WebView
            key={'tab' + activeTab.id}
            ref={(r) => { refs.current[activeTab.id] = r; }}
            source={{ uri: activeTab.url || 'about:blank' }}
            style={{ flex: 1, backgroundColor: '#fff' }}
            javaScriptEnabled
            domStorageEnabled
            allowsInlineMediaPlayback
            mediaPlaybackRequiresUserAction={false}
            setSupportMultipleWindows={false}
            mixedContentMode="always"
            originWhitelist={['*']}
            startInLoadingState={false}
            onNavigationStateChange={(s) => {
              if (s.url && s.url !== 'about:blank') {
                setTab(activeTab.id, s.url, s.title);
                if (activeRef.current === activeTab.id) setAddr(s.url);
              }
            }}
            onMessage={(e) => pbHandleMessage(e.nativeEvent.data)}
            onLoadEnd={() => injectTouchBeacon(activeTab.id)}
          />
        )}
      </View>
      <Text style={[W.mutedC, { paddingHorizontal: 14, paddingTop: 4, paddingBottom: 8 + (ins?.bottom || 0) }]}>Your real phone browser inside ZerotheBot. While you use it, your Bots can drive this tab for you — and pause the moment you touch the page.</Text>
    </View>
  );
}

// ---------------------------------------------------------------- skills
export function SkillsView({ bots, conn, account, onAvatar, onOpenThread }) {
  const [rows, setRows] = useState(null);
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('all');
  const [sel, setSel] = useState(null);            // {name, raw, status}
  const [showRecs, setShowRecs] = useState(false);
  const [recs, setRecs] = useState(null);
  const [newOpen, setNewOpen] = useState(false);
  const [nm, setNm] = useState(''); const [desc, setDesc] = useState(''); const [steps, setSteps] = useState('');
  const load = useCallback(async () => {
    try { const d = await api('/api/skills'); setRows(Array.isArray(d) ? d : (d.skills || d.items || [])); }
    catch (e) { setRows([]); }
  }, []);
  useEffect(() => { load(); }, [load]);
  const openSkill = async (s) => {
    try {
      const d = await api('/api/skills/' + encodeURIComponent(s.name));
      setSel({ name: s.name, raw: (d && d.raw) || '', status: (d && d.status) || s.status || '' });
    } catch (e) { setSel({ name: s.name, raw: '', status: s.status || '' }); }
  };
  const save = async () => {
    try { await api('/api/skills/' + encodeURIComponent(sel.name), { method: 'PUT', body: JSON.stringify({ raw: sel.raw }) }); Alert.alert('Saved'); load(); }
    catch (e) { Alert.alert('Could not save', String(e.message || e)); }
  };
  const setStatus = async () => {
    const next = sel.status === 'active' ? 'draft' : 'active';
    try {
      await api('/api/skills/' + encodeURIComponent(sel.name) + '/status', { method: 'POST', body: JSON.stringify({ status: next }) });
      setSel({ ...sel, status: next }); load();
    } catch (e) { Alert.alert('Could not set status', String(e.message || e)); }
  };
  const testSkill = async () => {
    const b = (bots || [])[0];
    if (!b) { Alert.alert('Create a Bot first'); return; }
    try {
      const d = await api('/api/skills/' + encodeURIComponent(sel.name) + '/test', { method: 'POST', body: JSON.stringify({ bot_id: b.id, dry_run: true }) });
      const th = d && d.thread;
      if (th && th.id) { setSel(null); onOpenThread && onOpenThread(th.id, 'Skill test', th.bot_id || b.id); }
      else Alert.alert('Test started');
    } catch (e) { Alert.alert('Test failed', String(e.message || e)); }
  };
  const del = () => {
    Alert.alert('Delete skill?', sel.name + ' will be removed.', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Delete', style: 'destructive', onPress: async () => {
        try { await api('/api/skills/' + encodeURIComponent(sel.name), { method: 'DELETE' }); setSel(null); load(); }
        catch (e) { Alert.alert('Could not delete', String(e.message || e)); }
      } },
    ]);
  };
  const loadRecs = async () => {
    setShowRecs(true);
    try { const d = await api('/api/recordings'); setRecs(Array.isArray(d) ? d : (d.recordings || d.items || [])); } catch (e) { setRecs([]); }
  };
  const visibleSkills = (rows || []).filter((skill) => {
    const matchesQuery = !query.trim() || `${skill.name || ''} ${skill.description || ''} ${skill.bot || ''}`.toLowerCase().includes(query.trim().toLowerCase());
    const status = String(skill.status || 'active').toLowerCase();
    return matchesQuery && (filter === 'all' || status === filter);
  });
  const create = async () => {
    const name = nm.trim().toLowerCase().replace(/[^a-z0-9-_]/g, '-').replace(/^-+|-+$/g, '');
    if (!name) { Alert.alert('Name is required'); return; }
    const raw = '---\nname: ' + name + '\ndescription: ' + (desc.trim() || name) + '\nstatus: draft\n---\n\n' + (steps.trim() || '') + '\n';
    try { await api('/api/skills/' + name, { method: 'PUT', body: JSON.stringify({ raw }) }); setNewOpen(false); setNm(''); setDesc(''); setSteps(''); load(); }
    catch (e) { Alert.alert('Could not create', String(e.message || e)); }
  };
  if (sel) {
    return (
      <View style={W.screen}>
        <WebTopBar title={sel.name} showBack onBack={() => setSel(null)} conn={conn} account={account} onAvatar={onAvatar} />
        <ScrollView keyboardShouldPersistTaps="handled" style={{ flex: 1 }} contentContainerStyle={{ padding: 14, gap: 10 }} showsVerticalScrollIndicator={false}>
          <TextInput
            style={[W.input, { fontFamily: 'monospace', minHeight: 320, textAlignVertical: 'top' }]}
            value={sel.raw}
            onChangeText={(t) => setSel({ ...sel, raw: t })}
            multiline
            autoCapitalize="none"
            autoCorrect={false}
          />
          <View style={{ flexDirection: 'row', gap: 8, flexWrap: 'wrap' }}>
            <Pressable onPress={save} style={[W.wideBlack, { flex: 1 }]}><Text style={{ color: '#fff', fontWeight: '800' }}>Save</Text></Pressable>
            <Pressable onPress={setStatus} style={W.pillBtn}><Text style={W.pillBtnT}>{sel.status === 'active' ? 'Set draft' : 'Activate'}</Text></Pressable>
            <Pressable onPress={testSkill} style={W.pillBtn}><Text style={W.pillBtnT}>Test</Text></Pressable>
            <Pressable onPress={del} style={[W.pillBtn, { backgroundColor: C.badSoft }]}><Text style={[W.pillBtnT, { color: C.bad }]}>Delete</Text></Pressable>
            <Pressable onPress={() => setSel(null)} style={W.pillBtn}><Text style={W.pillBtnT}>Close</Text></Pressable>
          </View>
        </ScrollView>
      </View>
    );
  }
  return (
    <View style={W.screen}>
      <WebTopBar title="Skills" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <View style={{ flexDirection: 'row', gap: 8, paddingHorizontal: 14, paddingTop: 10, paddingBottom: 4 }}>
        <Pressable onPress={() => setNewOpen(true)} style={W.pillBtn}><Text style={W.pillBtnT}>＋ New skill</Text></Pressable>
        <Pressable onPress={loadRecs} style={W.pillBtn}><Text style={W.pillBtnT}>Recordings</Text></Pressable>
      </View>
      {!showRecs ? (
        <>
        <TextInput style={[W.input, { marginHorizontal: 14, marginTop: 6, marginBottom: 8 }]} value={query} onChangeText={setQuery} placeholder="Search skills…" placeholderTextColor={C.muted} />
        <View style={{ flexDirection: 'row', gap: 8, paddingHorizontal: 14, paddingBottom: 8 }}>
          {['all', 'active', 'draft'].map((value) => (
            <Pressable key={value} onPress={() => setFilter(value)} style={[W.pillBtn, filter === value && { backgroundColor: C.primary }]}>
              <Text style={[W.pillBtnT, filter === value && { color: C.onSolid }]}>{value === 'all' ? 'All' : value[0].toUpperCase() + value.slice(1)}</Text>
            </Pressable>
          ))}
        </View>
        <FlatList
          data={visibleSkills}
          keyExtractor={(s, i) => s.name || String(i)}
          contentContainerStyle={{ paddingBottom: 30 }}
          renderItem={({ item: s }) => (
            <Pressable onPress={() => openSkill(s)} style={({ pressed }) => [W.grow, pressed && { backgroundColor: C.panel }]}>
              <View style={{ width: 36, height: 36, borderRadius: 12, backgroundColor: C.primarySoft, alignItems: 'center', justifyContent: 'center' }}>
                <Text style={{ color: C.primary, fontWeight: '900', fontSize: 15 }}>{String(s.name || 'S').slice(0, 1).toUpperCase()}</Text>
              </View>
              <View style={{ flex: 1, minWidth: 0 }}>
                <Text style={W.gName} numberOfLines={1}>{s.name}</Text>
                <Text style={W.gSub} numberOfLines={1}>{[s.description, s.bot].filter(Boolean).join(' · ') || 'Agent skill'}</Text>
              </View>
              <Text style={[W.chip, s.status === 'draft' ? W.chipWait : { backgroundColor: '#E8F7EF', color: C.ok }]}>{s.status || 'active'}</Text>
            </Pressable>
          )}
          ListEmptyComponent={<Text style={W.mutedC}>{rows === null ? 'Loading skills…' : query || filter !== 'all' ? 'No skills match this search.' : 'No skills yet — tap “New skill” to create one.'}</Text>}
        />
        </>
      ) : (
        <FlatList
          data={recs === null ? [] : recs}
          keyExtractor={(s, i) => String(s.id || s.file || s.name || 'r') + i}
          contentContainerStyle={{ paddingBottom: 30 }}
          renderItem={({ item: s }) => (
            <View style={[W.museCard, { marginHorizontal: 14, marginVertical: 5, padding: 12 }]}>
              <Text style={[W.gName, { flex: 1 }]} numberOfLines={1}>{s.name || s.file || 'Recording'}</Text>
              <Text style={{ color: C.muted, fontSize: 11, marginTop: 3 }}>{(bots || []).find((b) => b.id === s.bot_id)?.name || s.bot_id || 'Bot'} · {s.status || 'recorded'} · {(s.steps || []).length} steps</Text>
              {!!s.annotation && <Text style={{ color: C.text, fontSize: 12, marginTop: 7 }}>{s.annotation}</Text>}
              <View style={{ flexDirection: 'row', gap: 8, flexWrap: 'wrap', marginTop: 10 }}>
                <Pressable disabled={!s.id || !(s.steps || []).length} onPress={async () => {
                  try {
                    const d = await api('/api/recordings/' + encodeURIComponent(s.id) + '/draft_skill', { method: 'POST', body: JSON.stringify({ name: s.name }) });
                    setShowRecs(false); load();
                    if (d && d.name) openSkill(d);
                    else Alert.alert('Draft created', 'Review the draft skill before activating it.');
                  } catch (e) { Alert.alert('Could not create draft', String(e.message || e)); }
                }} style={[W.pillBtn, (!s.id || !(s.steps || []).length) && { opacity: 0.45 }]}><Text style={W.pillBtnT}>Create draft skill</Text></Pressable>
                <Pressable disabled={!s.id} onPress={() => Alert.alert('Delete recording?', 'This removes the saved demonstration.', [
                  { text: 'Cancel', style: 'cancel' },
                  { text: 'Delete', style: 'destructive', onPress: async () => { try { await api('/api/recordings/' + encodeURIComponent(s.id), { method: 'DELETE' }); loadRecs(); } catch (e) { Alert.alert('Delete failed', String(e.message || e)); } } },
                ])} style={W.pillBtn}><Text style={W.pillBtnT}>Delete</Text></Pressable>
              </View>
            </View>
          )}
          ListHeaderComponent={recs === null ? <Text style={W.mutedC}>Loading…</Text> : null}
          ListEmptyComponent={<Text style={W.mutedC}>No recordings yet.</Text>}
        />
      )}
      {newOpen && (
        <Modal transparent visible animationType="slide" onRequestClose={() => setNewOpen(false)}>
          <View style={{ flex: 1, backgroundColor: 'rgba(17,17,17,.32)', justifyContent: 'flex-end' }}>
            <View style={[W.sheet, { paddingBottom: 30 }]}>
              <View style={W.grip} />
              <View style={{ padding: 16, gap: 10 }}>
                <Text style={{ color: C.text, fontSize: 16, fontWeight: '800' }}>New skill</Text>
                <TextInput style={W.input} placeholder="Name (letters, dashes, numbers)" placeholderTextColor={C.muted} autoCapitalize="none" value={nm} onChangeText={setNm} />
                <TextInput style={W.input} placeholder="What it does" placeholderTextColor={C.muted} value={desc} onChangeText={setDesc} />
                <TextInput style={[W.input, { minHeight: 120, textAlignVertical: 'top' }]} placeholder="Steps…" placeholderTextColor={C.muted} value={steps} onChangeText={setSteps} multiline />
                <View style={{ flexDirection: 'row', gap: 10 }}>
                  <Pressable onPress={() => setNewOpen(false)} style={[W.pillBtn, { flex: 1 }]}><Text style={W.pillBtnT}>Cancel</Text></Pressable>
                  <Pressable onPress={create} style={[W.wideBlack, { flex: 1 }]}><Text style={{ color: '#fff', fontWeight: '800' }}>Create</Text></Pressable>
                </View>
              </View>
            </View>
          </View>
        </Modal>
      )}
    </View>
  );
}

// Per-Bot Pages and artifacts in one Library, grouped by recency.
export function LibraryView({ bots, conn, account, onAvatar, onOpenFile }) {
  const [data, setData] = useState(null);
  const [botId, setBotId] = useState('');
  const [page, setPage] = useState(null);
  const [editors, setEditors] = useState([]);
  const [busy, setBusy] = useState(false);
  const [pagePreview, setPagePreview] = useState(false);
  const [sharePageOpen, setSharePageOpen] = useState(false);
  const load = useCallback(async () => {
    try {
      const q = botId ? '?bot_id=' + encodeURIComponent(botId) : '';
      const d = await api('/api/library' + q);
      setData(d && d.groups ? d.groups : { today: d.items || [], this_week: [], older: [] });
    } catch (e) { setData({ today: [], this_week: [], older: [] }); Alert.alert('Library unavailable', String(e.message || e)); }
  }, [botId]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!page || !page.id || pagePreview) return undefined;
    const pid = page.id;
    let alive = true;
    const beat = async (leaving = false) => {
      try {
        const r = await api('/api/pages/' + encodeURIComponent(pid) + '/presence', { method: 'POST', body: JSON.stringify(leaving ? { leaving: true } : {}) });
        if (alive && r && Array.isArray(r.editors)) setEditors(r.editors);
      } catch (e) { /* presence is best-effort */ }
    };
    beat(false);
    const t = setInterval(() => beat(false), 30000);
    return () => { alive = false; clearInterval(t); beat(true); };
  }, [page && page.id, pagePreview]);
  const openPage = async (id) => {
    try { setPage(await api('/api/pages/' + encodeURIComponent(id))); setPagePreview(false); }
    catch (e) { Alert.alert('Could not open Page', String(e.message || e)); }
  };
  const savePage = async () => {
    if (!page) return;
    setBusy(true);
    try {
      const saved = await api('/api/pages/' + encodeURIComponent(page.id), { method: 'PUT', body: JSON.stringify({ title: page.title, content: page.content, pinned: !!page.pinned, expected_version: page.version || 1 }) });
      if (saved && saved.version) setPage({ ...page, version: saved.version });
      setPage(null); await load();
    } catch (e) { Alert.alert('Could not save Page', String(e.message || e)); }
    finally { setBusy(false); }
  };
  const exportPage = async () => {
    if (!page) return;
    try {
      const { base, token } = conf();
      const target = (FileSystem.cacheDirectory || FileSystem.documentDirectory || '') + (String(page.title || 'page').replace(/[^A-Za-z0-9._-]+/g, '-') || 'page') + '-' + Date.now() + '.md';
      const url = base + '/api/pages/' + encodeURIComponent(page.id) + '/export?token=' + encodeURIComponent(token);
      const result = await FileSystem.downloadAsync(url, target);
      if (result.status < 200 || result.status >= 300) throw new Error('The Page export could not be downloaded.');
      if (await Sharing.isAvailableAsync()) await Sharing.shareAsync(result.uri, { mimeType: 'text/markdown', dialogTitle: 'Export Page' });
      else await Linking.openURL(url);
    } catch (e) { Alert.alert('Could not export Page', String(e.message || e)); }
  };
  const setPageAudience = async (targetBotId) => {
    if (!page) return;
    setBusy(true);
    try { await api('/api/pages/' + encodeURIComponent(page.id), { method: 'PUT', body: JSON.stringify({ bot_id: targetBotId || '' }) }); setPage({ ...page, bot_id: targetBotId || '' }); setSharePageOpen(false); await load(); }
    catch (e) { Alert.alert('Could not update Page access', String(e.message || e)); }
    finally { setBusy(false); }
  };
  const sharePageLink = async () => {
    if (!page) return;
    try {
      const r = await api('/api/pages/' + encodeURIComponent(page.id) + '/share', { method: 'POST', body: '{}' });
      const { base } = conf();
      const url = base + (r.url_path || ('/api/pages/shared/' + r.token));
      Alert.alert('Read-only share link created', url + '\n\nAnyone with this link can read the Page. Revoke it from the Page menu.', [
        { text: 'Copy link', onPress: () => { try { require('react-native').Clipboard?.setString?.(url); } catch (e) {} } },
        { text: 'Revoke link', style: 'destructive', onPress: async () => { try { await api('/api/pages/' + encodeURIComponent(page.id) + '/share', { method: 'DELETE' }); } catch (e) {} } },
        { text: 'Done', style: 'cancel' },
      ]);
    } catch (e) { Alert.alert('Could not create share link', String(e.message || e)); }
  };
  const printPage = async () => {
    if (!page) return;
    const { base, token } = conf();
    const url = base + '/api/pages/' + encodeURIComponent(page.id) + '/print?token=' + encodeURIComponent(token || '');
    Linking.openURL(url).catch(() => Alert.alert('Print view', 'Open the Page URL in a browser to print: ' + url));
  };
  const createPage = async () => {
    try {
      const d = await api('/api/pages', { method: 'POST', body: JSON.stringify({ title: 'Untitled Page', content: '', bot_id: botId }) });
      await load(); if (d && d.id) await openPage(d.id);
    } catch (e) { Alert.alert('Could not create Page', String(e.message || e)); }
  };
  const pinFile = async (it) => {
    try { await api('/api/files/' + encodeURIComponent(it.id) + '/pin', { method: 'PUT', body: JSON.stringify({ pinned: !it.pinned }) }); await load(); }
    catch (e) { Alert.alert('Could not update pin', String(e.message || e)); }
  };
  const openItem = (it) => {
    if (it.kind === 'page') return openPage(it.id);
    if (it.kind === 'link') return Linking.openURL(it.url).catch((e) => Alert.alert('Could not open link', String(e.message || e)));
    return onOpenFile ? onOpenFile(it.path) : Alert.alert(it.name || 'File', it.path || 'Open Files to view this item.');
  };
  const renderPage = (content) => uiSplit(content || '').map(([kind, value], index) => {
    if (kind === 'text') return <View key={'text:' + index}>{md(value, { color: C.text, fontSize: 14, lineHeight: 21 })}</View>;
    const visualTypes = ['chart', 'table', 'stats', 'steps'];
    if (value && visualTypes.includes(value.type)) return <View key={'widget:' + index}>{uiBlock(value, () => {}, 'page-' + (page && page.id) + '-' + index)}</View>;
    return <Text key={'unsupported:' + index} style={W.muted}>This interactive widget is not available in Page preview. Edit the Page to review its source.</Text>;
  });
  const removePage = async () => {
    if (!page) return;
    Alert.alert('Delete Page?', 'This permanently removes this Page.', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Delete', style: 'destructive', onPress: async () => { try { await api('/api/pages/' + encodeURIComponent(page.id), { method: 'DELETE' }); setPage(null); load(); } catch (e) { Alert.alert('Could not delete Page', String(e.message || e)); } } },
    ]);
  };
  if (page) return <View style={W.screen}>
    <WebTopBar title="Edit Page" showBack onBack={() => setPage(null)} conn={conn} account={account} onAvatar={onAvatar} />
    <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ padding: 14, gap: 10 }}>
      <TextInput style={W.input} value={page.title || ''} onChangeText={(title) => setPage({ ...page, title })} placeholder="Page title" placeholderTextColor={C.muted} />
      {!!editors.length && !pagePreview ? <Text style={W.gSub}>Also editing now: {editors.join(', ')}</Text> : null}
      {pagePreview
        ? <View style={[W.input, { minHeight: 350, gap: 8 }]}>{renderPage(page.content || '')}</View>
        : <TextInput style={[W.input, { minHeight: 350, textAlignVertical: 'top' }]} value={page.content || ''} onChangeText={(content) => setPage({ ...page, content })} multiline placeholder="Write or edit Page content…" placeholderTextColor={C.muted} />}
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
        <Pressable onPress={() => setPagePreview(!pagePreview)} style={W.pillBtn}><Text style={W.pillBtnT}>{pagePreview ? 'Edit' : 'Preview'}</Text></Pressable>
        <Pressable onPress={exportPage} style={W.pillBtn}><Text style={W.pillBtnT}>Export .md</Text></Pressable>
        <Pressable onPress={sharePageLink} style={W.pillBtn}><Text style={W.pillBtnT}>Share link</Text></Pressable>
        <Pressable onPress={printPage} style={W.pillBtn}><Text style={W.pillBtnT}>Print</Text></Pressable>
        <Pressable onPress={() => setSharePageOpen(true)} style={W.pillBtn}><Text style={W.pillBtnT}>Share</Text></Pressable>
        <Pressable onPress={savePage} disabled={busy} style={[W.wideBlack, { flex: 1 }]}><Text style={{ color: '#fff', fontWeight: '800' }}>{busy ? 'Saving…' : 'Save Page'}</Text></Pressable>
        <Pressable onPress={() => setPage({ ...page, pinned: !page.pinned })} style={W.pillBtn}><Text style={W.pillBtnT}>{page.pinned ? 'Unpin' : 'Pin'}</Text></Pressable>
        <Pressable onPress={removePage} style={[W.pillBtn, { backgroundColor: C.badSoft }]}><Text style={[W.pillBtnT, { color: C.bad }]}>Delete</Text></Pressable>
      </View>
    </ScrollView>
    <Modal visible={sharePageOpen} transparent animationType="fade" onRequestClose={() => setSharePageOpen(false)}>
      <View style={{ flex: 1, backgroundColor: '#0007', justifyContent: 'center', padding: 20 }}>
        <View style={[W.card, { maxHeight: '75%', padding: 16 }]}>
          <Text style={[W.gName, { marginBottom: 4 }]}>Page access</Text>
          <Text style={[W.gSub, { marginBottom: 12 }]}>Choose which Bot can use this Page. All Bots means it is shared across this account.</Text>
          <ScrollView keyboardShouldPersistTaps="handled">
            <Pressable onPress={() => setPageAudience('')} style={[W.museCard, { padding: 12, marginBottom: 7 }]}><Text style={W.gName}>All Bots</Text></Pressable>
            {(bots || []).map((bot) => <Pressable key={bot.id} onPress={() => setPageAudience(bot.id)} style={[W.museCard, { padding: 12, marginBottom: 7 }]}><Text style={W.gName}>{bot.name}</Text></Pressable>)}
          </ScrollView>
          <Pressable onPress={() => setSharePageOpen(false)} style={[W.pillBtn, { marginTop: 10, alignSelf: 'flex-end' }]}><Text style={W.pillBtnT}>Close</Text></Pressable>
        </View>
      </View>
    </Modal>
  </View>;
  const groups = data || { today: [], this_week: [], older: [] };
  return <View style={W.screen}>
    <WebTopBar title="Library" showBack conn={conn} showSearch={false} showNew={false} account={account} onAvatar={onAvatar} />
    <View style={{ flexDirection: 'row', gap: 7, padding: 12, alignItems: 'center' }}>
      <ScrollView keyboardShouldPersistTaps="handled" horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 7, alignItems: 'center' }}>
        <Pressable onPress={() => setBotId('')} style={[W.pillBtn, !botId && { backgroundColor: C.primary }]}><Text style={[W.pillBtnT, !botId && { color: C.onSolid }]}>All Bots</Text></Pressable>
        {(bots || []).map((b) => <Pressable key={b.id} onPress={() => setBotId(b.id)} style={[W.pillBtn, botId === b.id && { backgroundColor: C.primary }]}><Text style={[W.pillBtnT, botId === b.id && { color: C.onSolid }]}>{b.name}</Text></Pressable>)}
      </ScrollView>
      <Pressable onPress={createPage} style={W.pillBtn}><Text style={W.pillBtnT}>＋ Page</Text></Pressable>
    </View>
    <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingHorizontal: 14, paddingBottom: 28 }}>
      {data === null && <Text style={W.mutedC}>Loading Library…</Text>}
      {[['pinned', 'Pinned'], ['today', 'Today'], ['this_week', 'This week'], ['older', 'Older']].map(([key, title]) => {
        const items = groups[key] || [];
        return <View key={key}>
          {!!items.length && <Text style={W.museSection}>{title}</Text>}
          {items.map((it) => <Pressable key={it.kind + ':' + it.id} onPress={() => openItem(it)} onLongPress={() => it.kind === 'file' ? Alert.alert(it.pinned ? 'Unpin file?' : 'Pin file?', it.name || 'File', [{ text: 'Cancel', style: 'cancel' }, { text: it.pinned ? 'Unpin' : 'Pin', onPress: () => pinFile(it) }]) : undefined} delayLongPress={450} style={[W.museCard, { marginBottom: 8, padding: 12, flexDirection: 'row', alignItems: 'center', gap: 10 }]}>
            <View style={{ width: 38, height: 38, borderRadius: 12, alignItems: 'center', justifyContent: 'center', backgroundColor: C.primarySoft }}><Text style={{ color: C.primary, fontWeight: '900' }}>{it.kind === 'page' ? 'P' : it.kind === 'link' ? '↗' : 'F'}</Text></View>
            <View style={{ flex: 1, minWidth: 0 }}><Text style={W.gName} numberOfLines={1}>{it.title || it.name || 'Artifact'}</Text><Text style={W.gSub} numberOfLines={1}>{it.kind === 'page' ? 'Page' : it.kind === 'link' ? it.url : (it.mime || 'File')} · {(bots || []).find((b) => b.id === it.bot_id)?.name || 'Shared'}</Text></View>
            {!!it.pinned && <Text style={{ color: C.primary }}>Pinned</Text>}
          </Pressable>)}
        </View>;
      })}
      {data && !Object.values(groups).some((items) => items && items.length) && <Text style={W.mutedC}>No Pages or files yet.</Text>}
    </ScrollView>
  </View>;
}

// ---------------------------------------------------------------- usage
export function UsageView({ conn, account, onAvatar }) {
  const [us, setUs] = useState(null);
  const [finance, setFinance] = useState({ expenses: [], invoices: [], purchase_orders: [], quotes: [], candidates: [], leads: [], cases: [], purchases: [], travel: [], paid_media: [], meetings: [] });
  const [team, setTeam] = useState({ members: [], computers: [], chats: [] });
  const [pairCode, setPairCode] = useState('');
  const [planInfo, setPlanInfo] = useState(null);
  const [daysRange, setDaysRange] = useState(7);
  const [loadErr, setLoadErr] = useState('');
  const load = useCallback(async (days = daysRange) => {
    try { setLoadErr(''); const [history, me] = await Promise.all([api('/api/usage/history?days=' + days), api('/api/me').catch(() => null)]); setUs(history); setPlanInfo(me); }
    catch (e) {
      setLoadErr(readableError(e, 'Usage data could not be loaded. Check your connection and try again.')); setUs({});
    }
  }, [daysRange]);
  useEffect(() => { load(daysRange); }, [daysRange, load]);
  useEffect(() => { Promise.all([api('/api/expenses'), api('/api/invoices'), api('/api/purchase-orders'), api('/api/quotes'), api('/api/candidates'), api('/api/sales-leads'), api('/api/support-cases'), api('/api/purchases'), api('/api/travel-plans'), api('/api/paid-media'), api('/api/meetings')]).then(([e, i, p, q, c, l, sc, pu, tr, pm, mt]) => setFinance({ expenses: e.expenses || [], invoices: i.invoices || [], purchase_orders: p.purchase_orders || [], quotes: q.quotes || [], candidates: c.candidates || [], leads: l.leads || [], cases: sc.cases || [], purchases: pu.purchases || [], travel: tr.plans || [], paid_media: [...(pm.metrics || []), ...(pm.proposals || [])], meetings: mt.meetings || [] })).catch(() => setFinance({ expenses: [], invoices: [], purchase_orders: [], quotes: [], candidates: [], leads: [], cases: [], purchases: [], travel: [], paid_media: [], meetings: [] })); }, []);
  useEffect(() => { Promise.all([api('/api/team/members'), api('/api/local-computers'), api('/api/team/chats')]).then(([tm, lc, tc]) => setTeam({ members: tm.members || [], computers: lc.computers || [], chats: tc.chats || [] })).catch(() => setTeam({ members: [], computers: [], chats: [] })); }, []);
  const makePairCode = async () => {
    try { const r = await api('/api/local-computers/pair-code', { method: 'POST', body: JSON.stringify({ name: 'My computer' }) }); setPairCode(r.code || ''); }
    catch (e) { setPairCode(readableError(e, 'Could not create a pairing code.')); }
  };
  const setComputerPermission = async (cid, permission) => {
    try {
      await api('/api/local-computers/' + encodeURIComponent(cid) + '/permission', { method: 'PUT', body: JSON.stringify({ permission }) });
      const lc = await api('/api/local-computers').catch(() => null);
      if (lc) setTeam((t) => ({ ...t, computers: lc.computers || [] }));
    } catch (e) { Alert.alert('Could not update permission', String(e.message || e)); }
  };
  const removeComputer = async (cid) => {
    try {
      await api('/api/local-computers/' + encodeURIComponent(cid), { method: 'DELETE' });
      const lc = await api('/api/local-computers').catch(() => null);
      if (lc) setTeam((t) => ({ ...t, computers: lc.computers || [] }));
    } catch (e) { Alert.alert('Could not remove computer', String(e.message || e)); }
  };
  const models = us && us.cost_estimate && Array.isArray(us.cost_estimate.per_model) ? us.cost_estimate.per_model : [];
  const agents = us && Array.isArray(us.per_bot) ? us.per_bot : [];
  const days = us && Array.isArray(us.daily) ? us.daily : [];
  const total = Number((us && us.total) || 0);
  const totalCost = us && us.cost_estimate && us.cost_estimate.total;
  const currency = (us && us.cost_estimate && us.cost_estimate.currency) || '$';
  const turns = agents.reduce((n, b) => n + Number(b.turns || 0), 0);
  const limit = Number((planInfo && planInfo.weekly_tokens) || (us && us.limit) || 0);
  const costByAgent = us && us.cost_estimate && us.cost_estimate.per_bot || {};
  const maxDay = Math.max(1, ...days.map((d) => Number(d.tokens || 0)));
  const chartDays = days.length > 14 ? days.filter((_, i) => i % Math.ceil(days.length / 14) === 0).slice(-14) : days;
  const providers = us && Array.isArray(us.per_provider) ? us.per_provider : [];
  const Tile = ({ cap, val, tint }) => (
    <View style={[W.tile, { borderWidth: 1, borderColor: C.line, backgroundColor: C.card }]}>
      <Text style={W.tileCap}>{cap}</Text>
      <Text style={[W.tileVal, tint ? { color: tint } : null]} numberOfLines={1}>{val}</Text>
    </View>
  );
  return (
    <View style={W.screen}>
      <WebTopBar title="Usage" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <ScrollView keyboardShouldPersistTaps="handled" horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 8, paddingHorizontal: 16, paddingBottom: 10 }}>
          {[7, 30, 90, 365].map((n) => <Pressable key={n} onPress={() => setDaysRange(n)} style={[W.tlChip, daysRange === n && { backgroundColor: C.solid }]}><Text style={[W.tlChipT, daysRange === n && { color: C.onSolid }]}>{n === 365 ? '1Y' : n + 'D'}</Text></Pressable>)}
        </ScrollView>
        {!!loadErr && <View style={{ paddingHorizontal: 16, paddingBottom: 8, flexDirection: 'row', alignItems: 'center', gap: 10 }}><Text style={{ color: C.bad, flex: 1 }}>{loadErr}</Text><Pressable onPress={() => load(daysRange)} style={W.tlChip}><Text style={W.tlChipT}>Retry</Text></Pressable></View>}
        {!us ? <Text style={W.mutedC}>Loading…</Text> : (
          <>
            <View style={[W.banner, { alignItems: 'flex-start', flexDirection: 'column', gap: 4, padding: 16 }]}>
              <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', width: '100%' }}>
                <Text style={W.tileCap}>Recorded tokens · last {daysRange} days</Text>
                <Text style={[W.chip, { color: C.primary, backgroundColor: C.primarySoft }]}>{daysRange === 365 ? '1Y' : daysRange + 'D'}</Text>
              </View>
              <Text style={{ color: C.text, fontSize: 30, fontWeight: '900', letterSpacing: -0.8 }}>{total.toLocaleString()}</Text>
              <Text style={W.muted}>Input {Number(us.input_tokens || 0).toLocaleString()} · Output {Number(us.output_tokens || 0).toLocaleString()}</Text>
              {limit > 0 ? <Text style={W.muted}>{planInfo && planInfo.plan_label ? planInfo.plan_label + ' plan · ' : ''}Weekly account limit · {limit.toLocaleString()} tokens</Text> : null}
            </View>
            <View style={W.grid}>
              <Tile cap="Estimated cost" val={totalCost == null ? '—' : currency + Number(totalCost).toFixed(2)} />
              <Tile cap="Turns" val={turns.toLocaleString()} tint={C.ok} />
              <Tile cap="Models" val={String(models.length)} tint={C.primary} />
              <Tile cap="Agents" val={String(agents.length)} tint={C.work} />
            </View>
            <View style={W.card}>
              <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
                <Text style={W.gName}>Token trend</Text>
                <Text style={W.muted}>Daily · {daysRange} days</Text>
              </View>
              {!days.length ? <Text style={W.mutedC}>Daily usage will appear here when tokens are recorded.</Text> : (
                <View style={{ flexDirection: 'row', alignItems: 'flex-end', justifyContent: 'space-between', height: 104, gap: 6 }}>
                  {chartDays.map((d, i) => {
                    const value = Number(d.tokens || 0);
                    const h = value ? Math.max(5, Math.round(value / maxDay * 66)) : 3;
                    return (
                      <View key={d.day || i} style={{ flex: 1, alignItems: 'center', justifyContent: 'flex-end', height: '100%' }}>
                        <Text style={{ color: C.muted, fontSize: 9, marginBottom: 4 }} numberOfLines={1}>{value ? value.toLocaleString() : '0'}</Text>
                        <View style={{ width: '72%', maxWidth: 24, height: h, minHeight: 3, borderRadius: 6, backgroundColor: value ? C.primary : C.line }} />
                        <Text style={{ color: C.muted, fontSize: 9, marginTop: 5 }}>{d.day || ''}</Text>
                      </View>
                    );
                  })}
                </View>
              )}
              {limit > 0 ? (
                <View style={{ marginTop: 14 }}>
                  <View style={{ height: 6, borderRadius: 4, backgroundColor: C.panel2, overflow: 'hidden' }}>
                    <View style={{ width: Math.min(100, Math.round(total / limit * 100)) + '%', height: '100%', backgroundColor: C.primary, borderRadius: 4 }} />
                  </View>
                  <Text style={[W.muted, { marginTop: 5 }]}>{Math.min(100, Math.round(total / limit * 100))}% of weekly token limit</Text>
                </View>
              ) : null}
            </View>
            <Text style={W.section}>Top agents</Text>
            {!agents.length ? <Text style={W.mutedC}>No agent usage in this period.</Text> : agents.slice(0, 5).map((b, i) => {
              const tokens = Number(b.input_tokens || 0) + Number(b.output_tokens || 0);
              return (
                <View key={b.bot_id || i} style={W.grow}>
                  <Text style={{ fontSize: 20 }}>{b.emoji || '🤖'}</Text>
                  <View style={{ flex: 1, minWidth: 0 }}>
                    <Text style={W.gName} numberOfLines={1}>{b.name || 'Agent'}</Text>
                    <Text style={W.gSub}>{Number(b.turns || 0).toLocaleString()} turns · {tokens.toLocaleString()} tokens · {currency}{Number(costByAgent[b.bot_id] || 0).toFixed(2)} estimated</Text>
                    {Number(b.daily_limit || 0) > 0 ? <Text style={[W.gSub,{color:Number(b.today_tokens||0)>=Number(b.daily_limit)?C.bad:C.muted}]}>Today {Number(b.today_tokens||0).toLocaleString()} / {Number(b.daily_limit).toLocaleString()} token budget</Text> : null}
                  </View>
                  <Text style={{ color: C.primary, fontSize: 12, fontWeight: '800' }}>{total ? Math.round(tokens / total * 100) : 0}%</Text>
                </View>
              );
            })}
            <Text style={W.section}>By model</Text>
            {!models.length ? <Text style={W.mutedC}>No model usage in this period.</Text> : models.map((m, i) => {
              const tokens = Number(m.input_tokens || 0) + Number(m.output_tokens || 0);
              return (
                <View key={(m.profile || '') + (m.model || i)} style={W.grow}>
                  <View style={{ flex: 1, minWidth: 0 }}>
                    <Text style={W.gName} numberOfLines={1}>{m.model || 'Unknown model'}</Text>
                    <Text style={W.gSub}>{m.profile || 'Provider'} · {Number(m.input_tokens || 0).toLocaleString()} in · {Number(m.output_tokens || 0).toLocaleString()} out</Text>
                  </View>
                  <Text style={{ color: C.text, fontSize: 12, fontWeight: '700' }}>{tokens.toLocaleString()}</Text>
                </View>
              );
            })}
            <Text style={W.section}>By provider</Text>
            {!providers.length ? <Text style={W.mutedC}>No provider usage in this period.</Text> : providers.map((p, i) => <View key={p.profile || i} style={W.grow}><View style={{ flex: 1 }}><Text style={W.gName}>{p.profile || 'Provider'}</Text><Text style={W.gSub}>{Number(p.calls || 0).toLocaleString()} calls · {Number(p.input_tokens || 0).toLocaleString()} input · {Number(p.output_tokens || 0).toLocaleString()} output</Text></View></View>)}
            <View style={[W.museCard, { padding: 12, marginTop: 10 }]}><Text style={{ color: C.text, fontWeight: '800' }}>About cost figures</Text><Text style={[W.museSub, { marginTop: 4 }]}>Costs are estimates calculated from configured model prices. Unpriced models are excluded and listed by the server; provider invoices may differ.</Text>{us.cost_estimate && us.cost_estimate.unpriced && us.cost_estimate.unpriced.length ? <Text style={[W.museSub, { color: C.warn, marginTop: 5 }]}>No price configured: {us.cost_estimate.unpriced.join(', ')}</Text> : null}</View>
            <Text style={W.section}>Business records</Text>
            <View style={[W.museCard, { padding: 12, marginTop: 8 }]}>
              <Text style={{ color: C.text, fontWeight: '800', marginBottom: 8 }}>Expense review · {finance.expenses.length}</Text>
              {!finance.expenses.length ? <Text style={W.muted}>Expense drafts from Bots will appear here.</Text> : finance.expenses.slice(0, 5).map((x) => <View key={'expense:' + x.id} style={[W.grow, { paddingHorizontal: 0 }]}><View style={{ flex: 1, minWidth: 0 }}><Text style={W.gName} numberOfLines={1}>{x.merchant || x.category || 'Expense'} · {x.currency || 'USD'} {Number(x.amount || 0).toFixed(2)}</Text><Text style={W.gSub} numberOfLines={2}>{x.description || x.expense_date || 'Date unknown'} · {x.status || 'review'}{x.receipt_file_id ? ' · receipt attached' : ''}</Text></View></View>)}
              <Text style={{ color: C.text, fontWeight: '800', marginTop: 12, marginBottom: 8 }}>Invoice review · {finance.invoices.length}</Text>
              {!finance.invoices.length ? <Text style={W.muted}>Invoice drafts from Bots will appear here.</Text> : finance.invoices.slice(0, 5).map((x) => <View key={'invoice:' + x.id} style={[W.grow, { paddingHorizontal: 0 }]}><View style={{ flex: 1, minWidth: 0 }}><Text style={W.gName} numberOfLines={1}>{x.client || 'Supplier'} · {x.currency || 'USD'} {Number(x.amount || 0).toFixed(2)}</Text><Text style={W.gSub} numberOfLines={2}>{x.invoice_number || x.id} · {x.status || 'draft'}{x.due_date ? ' · due ' + x.due_date : ''}</Text></View></View>)}
              <Text style={{ color: C.text, fontWeight: '800', marginTop: 12, marginBottom: 8 }}>Purchase orders · {finance.purchase_orders.length}</Text>
              {!finance.purchase_orders.length ? <Text style={W.muted}>Purchase-order records from Bots will appear here.</Text> : finance.purchase_orders.slice(0, 5).map((x) => <View key={'po:' + x.id} style={[W.grow, { paddingHorizontal: 0 }]}><View style={{ flex: 1, minWidth: 0 }}><Text style={W.gName} numberOfLines={1}>{x.order_number} · {x.currency || 'USD'} {Number(x.amount || 0).toFixed(2)}</Text><Text style={W.gSub} numberOfLines={1}>{x.supplier || 'Supplier unknown'} · {x.status || 'open'}</Text></View></View>)}
              <Text style={{ color: C.text, fontWeight: '800', marginTop: 12, marginBottom: 8 }}>Quote drafts · {finance.quotes.length}</Text>
              {!finance.quotes.length ? <Text style={W.muted}>Quote drafts from Bots will appear here.</Text> : finance.quotes.slice(0, 5).map((x) => <View key={'quote:' + x.id} style={[W.grow, { paddingHorizontal: 0 }]}><View style={{ flex: 1, minWidth: 0 }}><Text style={W.gName} numberOfLines={1}>{x.customer || 'Customer'} · {x.currency || 'USD'} {Number(x.total || 0).toFixed(2)}</Text><Text style={W.gSub} numberOfLines={1}>{x.status || 'draft'} · {x.expires_at ? 'expires ' + x.expires_at : 'no expiry set'} · {(() => { try { return JSON.parse(x.sources || '[]').length + ' sources'; } catch (_e) { return 'source count unavailable'; } })()}</Text></View></View>)}
              <Text style={{ color: C.text, fontWeight: '800', marginTop: 12, marginBottom: 8 }}>Candidate review · {finance.candidates.length}</Text>
              {!finance.candidates.length ? <Text style={W.muted}>Talent Scout candidates waiting for review will appear here.</Text> : finance.candidates.slice(0, 5).map((x) => <View key={'candidate:' + x.id} style={[W.grow, { paddingHorizontal: 0 }]}><View style={{ flex: 1, minWidth: 0 }}><Text style={W.gName} numberOfLines={1}>{x.name || 'Candidate'} · {Number(x.fit_score || 0)}/100</Text><Text style={W.gSub} numberOfLines={2}>{x.status || 'review'} · {x.email || 'no email captured'} · {x.source_url || 'source missing'}</Text></View></View>)}
              <Text style={{ color: C.text, fontWeight: '800', marginTop: 12, marginBottom: 8 }}>Sales lead review · {finance.leads.length}</Text>
              {!finance.leads.length ? <Text style={W.muted}>Evidence-backed leads and email drafts will appear here.</Text> : finance.leads.slice(0, 5).map((x) => <View key={'lead:' + x.id} style={[W.grow, { paddingHorizontal: 0 }]}><View style={{ flex: 1, minWidth: 0 }}><Text style={W.gName} numberOfLines={1}>{x.company || x.contact_name || 'Lead'} · {Number(x.score || 0)}/100</Text><Text style={W.gSub} numberOfLines={2}>{x.status || 'review'} · {x.signal || 'signal unknown'}{x.draft_id ? ' · draft created' : ''}</Text></View></View>)}
              <Text style={{ color: C.text, fontWeight: '800', marginTop: 12, marginBottom: 8 }}>Support review · {finance.cases.length}</Text>
              {!finance.cases.length ? <Text style={W.muted}>Escalated support cases and answer drafts will appear here.</Text> : finance.cases.slice(0, 5).map((x) => <View key={'case:' + x.id} style={[W.grow, { paddingHorizontal: 0 }]}><View style={{ flex: 1, minWidth: 0 }}><Text style={W.gName} numberOfLines={1}>{x.title || x.ticket_id || 'Support case'}</Text><Text style={W.gSub} numberOfLines={2}>{x.provider || 'manual'} · {x.status || 'review'} · {x.ticket_id || x.id}</Text></View></View>)}
              <Text style={{ color: C.text, fontWeight: '800', marginTop: 12, marginBottom: 8 }}>Purchase review · {finance.purchases.length}</Text>
              {!finance.purchases.length ? <Text style={W.muted}>Seller options and order status will appear here.</Text> : finance.purchases.slice(0, 5).map((x) => <View key={'purchase:' + x.id} style={[W.grow, { paddingHorizontal: 0 }]}><View style={{ flex: 1, minWidth: 0 }}><Text style={W.gName} numberOfLines={1}>{x.title || x.seller || 'Purchase'} · {x.currency || 'USD'} {Number(x.total || 0).toFixed(2)}</Text><Text style={W.gSub} numberOfLines={2}>{x.status || 'review'} · {x.seller || 'Seller unknown'}{x.order_id ? ' · order ' + x.order_id : ''}{x.tracking_url ? ' · shipment tracked' : ''}</Text></View>{x.source_url ? <Pressable onPress={() => Linking.openURL(x.source_url).catch(() => {})}><Text style={{ color: C.primary, fontWeight: '700' }}>Source ↗</Text></Pressable> : null}</View>)}
              <Text style={{ color: C.text, fontWeight: '800', marginTop: 12, marginBottom: 8 }}>Travel & dining · {finance.travel.length}</Text>
              {!finance.travel.length ? <Text style={W.muted}>Sourced flight, hotel, car, restaurant and activity options will appear here.</Text> : finance.travel.slice(0, 5).map((x) => <View key={'travel:' + x.id} style={[W.grow, { paddingHorizontal: 0 }]}><View style={{ flex: 1, minWidth: 0 }}><Text style={W.gName} numberOfLines={1}>{x.title || x.kind || 'Travel option'} · {x.currency || 'USD'} {Number(x.total || 0).toFixed(2)}</Text><Text style={W.gSub} numberOfLines={2}>{x.status || 'review'} · {x.kind || 'trip'} · {x.starts_at || 'dates not set'}{x.confirmation_id ? ' · confirmation ' + x.confirmation_id : ''}</Text></View>{x.source_url ? <Pressable onPress={() => Linking.openURL(x.source_url).catch(() => {})}><Text style={{ color: C.primary, fontWeight: '700' }}>Source ↗</Text></Pressable> : null}</View>)}
              <Text style={{ color: C.text, fontWeight: '800', marginTop: 12, marginBottom: 8 }}>Paid media · {finance.paid_media.length}</Text>
              {!finance.paid_media.length ? <Text style={W.muted}>Channel metrics and budget reallocation proposals will appear here.</Text> : finance.paid_media.slice(0, 5).map((x) => <View key={'paidmedia:' + x.id} style={[W.grow, { paddingHorizontal: 0 }]}><View style={{ flex: 1, minWidth: 0 }}><Text style={W.gName} numberOfLines={1}>{x.channel ? `${x.channel} · ${x.currency || 'USD'} ${Number(x.spend || 0).toFixed(2)} spend` : `${x.from_channel || 'Channel'} → ${x.to_channel || 'channel'} · ${x.currency || 'USD'} ${Number(x.amount || 0).toFixed(2)}`}</Text><Text style={W.gSub} numberOfLines={2}>{x.channel ? `${x.period || 'period not set'} · ${Number(x.conversions || 0)} conversions · CPA ${Number(x.cpa || 0).toFixed(2)}${x.source_url ? ' · ' + x.source_url : ''}` : `${x.status || 'draft'} · ${x.rationale || 'no rationale recorded'}${x.approval_id ? ' · approval ' + x.approval_id : ''}`}</Text></View></View>)}
              <Text style={{ color: C.text, fontWeight: '800', marginTop: 12, marginBottom: 8 }}>Meetings · {finance.meetings.length}</Text>
              {!finance.meetings.length ? <Text style={W.muted}>Requested and completed meeting joins will appear here.</Text> : finance.meetings.slice(0, 5).map((x) => <View key={'meeting:' + x.id} style={[W.grow, { paddingHorizontal: 0 }]}><View style={{ flex: 1, minWidth: 0 }}><Text style={W.gName} numberOfLines={1}>{x.title || 'Meeting'} · {x.provider || 'provider'}</Text><Text style={W.gSub} numberOfLines={2}>{x.status || 'requested'} · {x.starts_at || 'time not set'}{x.transcript_file_id ? ' · transcript attached' : ''}{x.summary_page_id ? ' · summary Page linked' : ''}</Text></View></View>)}
              <Text style={[W.muted, { marginTop: 10 }]}>These are owner-scoped review records. They do not claim a booking, order, payment or provider submission without confirmation evidence.</Text>
            </View>
            <View style={W.card}>
              <Text style={W.gName}>Team</Text>
              {!team.members.length ? <Text style={[W.muted, { marginTop: 6 }]}>No teammates yet. Ask a Bot to add a manager or collaborator by email, or use the API.</Text> : team.members.slice(0, 8).map((m) => <View key={'member:' + m.id} style={[W.grow, { paddingHorizontal: 0 }]}><View style={{ flex: 1, minWidth: 0 }}><Text style={W.gName} numberOfLines={1}>{m.member}</Text><Text style={W.gSub} numberOfLines={1}>{m.role} · {m.status} · Bots are shared individually</Text></View></View>)}
              {!!team.chats.length && <Text style={[W.muted, { marginTop: 8 }]}>Private teammate conversations: {team.chats.length}. They are visible only to the two participants.</Text>}
              <Text style={{ color: C.text, fontWeight: '800', marginTop: 14, marginBottom: 6 }}>Local computers</Text>
              {!team.computers.length ? <Text style={W.muted}>Pair your own computer with the companion script to let a Bot run commands there. The hosted desktop is separate.</Text> : team.computers.slice(0, 6).map((c) => <View key={'computer:' + c.id} style={[W.grow, { paddingHorizontal: 0 }]}><View style={{ flex: 1, minWidth: 0 }}><Text style={W.gName} numberOfLines={1}>{c.name} · {c.online ? 'online' : 'offline'}</Text><Text style={W.gSub} numberOfLines={1}>{c.platform || 'platform unknown'} · permission {c.permission}</Text><View style={{ flexDirection: 'row', gap: 6, marginTop: 6, flexWrap: 'wrap' }}>{['ask', 'always', 'never'].map((p) => <Pressable key={p} onPress={() => setComputerPermission(c.id, p)} style={[W.tlChip, c.permission === p && { backgroundColor: C.solid }]}><Text style={[W.tlChipT, c.permission === p && { color: C.onSolid }]}>{p === 'ask' ? 'Ask every time' : p === 'always' ? 'Always allow' : 'Never allow'}</Text></Pressable>)}<Pressable onPress={() => removeComputer(c.id)} style={W.tlChip}><Text style={W.tlChipT}>Remove</Text></Pressable></View></View></View>)}
              <Pressable onPress={makePairCode} style={[W.tlChip, { alignSelf: 'flex-start', marginTop: 10 }]}><Text style={W.tlChipT}>Create pairing code</Text></Pressable>
              {!!pairCode && <Text style={{ color: C.primary, fontWeight: '800', marginTop: 8 }}>{pairCode.length === 8 ? 'Pairing code ' + pairCode + ' · expires in 10 minutes' : pairCode}</Text>}
              <Text style={[W.muted, { marginTop: 8 }]}>Run: python work/local_companion.py --server &lt;backend&gt; --api-token &lt;token&gt; --pair &lt;code&gt;</Text>
            </View>
          </>
        )}
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- home connection (residential egress wizard)
export function HomeProxyView({ bots, conn, account, onAvatar }) {
  const [botId, setBotId] = useState('');
  const [proxyText, setProxyText] = useState('');
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState('');
  const [msg, setMsg] = useState('');
  const botList = (bots || []).filter((b) => !b.archived);
  useEffect(() => { if (!botId && botList.length) setBotId(botList[0].id); }, [botList.length]);
  useEffect(() => {
    if (!botId) return;
    api('/api/bots/' + encodeURIComponent(botId)).then((b) => { if (b && b.net_proxy !== undefined) setProxyText(b.net_proxy || ''); }).catch(() => {});
    setResult(null); setMsg('');
  }, [botId]);
  const saveProxy = async () => {
    if (!botId) return;
    setBusy('save'); setMsg('');
    try {
      await api('/api/bots/' + encodeURIComponent(botId), { method: 'PUT', body: JSON.stringify({ net_proxy: proxyText.trim() }) });
      setMsg('Saved. New browser sessions for this Bot use this connection.');
    } catch (e) { setMsg('Could not save: ' + String(e.message || e)); }
    setBusy('');
  };
  const testProxy = async () => {
    if (!botId) return;
    setBusy('test'); setMsg('');
    try {
      const r = await api('/api/bots/' + encodeURIComponent(botId) + '/network/test-proxy', { method: 'POST', body: JSON.stringify(proxyText.trim() ? { proxy: proxyText.trim() } : {}) });
      setResult(r);
    } catch (e) { setResult({ classification: 'error', detail: String(e.message || e) }); }
    setBusy('');
  };
  const classColor = result ? (result.classification && result.classification.startsWith('residential') ? C.ok
    : result.classification === 'mobile' ? C.ok
    : result.classification === 'hosting' ? C.bad
    : result.classification === 'error' ? C.bad : C.warn) : C.muted;
  return (
    <View style={W.screen}>
      <WebTopBar title="Home connection" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ padding: 16, paddingBottom: 40, gap: 10 }} showsVerticalScrollIndicator={false}>
        <Text style={W.muted}>Sites like LinkedIn flag logins from cloud/server IPs. Route this Bot's browser through **your own home internet** and LinkedIn simply sees you at home — free, no business papers, no paid proxies. Login-sensitive sites are **blocked from cloud IPs by policy** until this is set up.</Text>
        {!!botList.length && <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 6 }}>
          {botList.slice(0, 8).map((b) => <Pressable key={b.id} onPress={() => setBotId(b.id)} style={[W.tlChip, botId === b.id && { backgroundColor: C.solid }]}><Text style={[W.tlChipT, botId === b.id && { color: C.onSolid }]}>{b.name}</Text></Pressable>)}
        </View>}
        <View style={W.card}>
          <Text style={W.gName}>Connection status</Text>
          {result ? (
            <View style={{ marginTop: 6, gap: 2 }}>
              <Text style={[W.gName, { color: classColor }]}>{result.classification === 'error' ? 'Test failed' : result.classification}</Text>
              {!!result.ip && <Text style={W.gSub}>{result.ip} · {result.city || ''}{result.country ? ', ' + result.country : ''} · {result.isp || result.org || ''}</Text>}
              {!!result.detail && <Text style={W.gSub}>{result.detail}</Text>}
              <Text style={W.gSub}>{result.classification === 'residential' || result.classification === 'mobile' ? '✓ Residential exit — safe for LinkedIn logins.' : result.classification === 'hosting' ? '✗ Datacenter/hosting IP — LinkedIn may flag sign-ins from here.' : 'Check the proxy address and try again.'}</Text>
            </View>
          ) : <Text style={[W.muted, { marginTop: 4 }]}>Not tested yet for this Bot.</Text>}
          <View style={{ flexDirection: 'row', gap: 8, marginTop: 10 }}>
            <Pressable onPress={testProxy} disabled={!botId || busy === 'test'} style={W.tlChip}><Text style={W.tlChipT}>{busy === 'test' ? 'Testing…' : 'Test connection'}</Text></Pressable>
          </View>
        </View>
        <View style={W.card}>
          <Text style={W.gName}>Setup in 3 steps (free)</Text>
          <Text style={[W.muted, { marginTop: 6 }]}>1) On your home computer, install Tailscale (tailscale.com/download, free) and sign in. Note its 100.x.x.x address (tailscale ip -4).</Text>
          <Text style={[W.muted, { marginTop: 6 }]}>2) Run the free proxy on that computer (Python 3, from your ZerotheBot folder):</Text>
          <Text selectable style={{ fontFamily: 'monospace', fontSize: 12, color: C.text, backgroundColor: C.panel2, borderRadius: 10, padding: 10, marginTop: 6 }}>{'python work/local_companion.py --socks 1080 --socks-token CHOOSE-A-LONG-SECRET --bind YOUR_100.X.X.X'}</Text>
          <Text style={[W.muted, { marginTop: 6 }]}>3) Paste the proxy below and Save, then Test. Already have a VPN/proxy? Paste any socks5 URL you personally control — templates work: use {'{session}'} for a sticky per-Bot session and {'{country}'} for country code.</Text>
        </View>
        <View style={W.card}>
          <Text style={W.gName}>This Bot's proxy</Text>
          <TextInput value={proxyText} onChangeText={setProxyText} placeholder="socks5://home:YOUR_SECRET@100.x.x.x:1080" placeholderTextColor={C.muted} autoCapitalize="none" autoCorrect={false} style={[W.input, { marginTop: 8 }]} />
          <Text style={[W.muted, { marginTop: 6 }]}>Leave empty for direct cloud browsing (public, non-login sites only).</Text>
          <View style={{ flexDirection: 'row', gap: 8, marginTop: 10 }}>
            <Pressable onPress={saveProxy} disabled={!botId || busy === 'save'} style={[W.tlChip, { backgroundColor: C.solid }]}><Text style={[W.tlChipT, { color: C.onSolid }]}>{busy === 'save' ? 'Saving…' : 'Save for this Bot'}</Text></Pressable>
          </View>
          {!!msg && <Text style={[W.gSub, { marginTop: 8 }]}>{msg}</Text>}
        </View>
        <View style={W.card}>
          <Text style={W.gName}>If a site refuses the connection</Text>
          <Text style={[W.muted, { marginTop: 6 }]}>1) The Bot stops, screenshots the refusal, and locks LinkedIn actions for 1 hour — it never argues with the site.{'\n'}2) You clear the check yourself via **Take control** (solve CAPTCHA / confirm identity).{'\n'}3) Still refused? Switch the exit: restart the home proxy on mobile data instead of Wi-Fi (new IP), retest, then continue.{'\n'}4) For posting/messaging, use the official API rail instead (LinkedIn/Facebook token) — no browser IP involved at all.</Text>
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- action log
export function ActionLogView({ bots, conn, account, onAvatar }) {
  const [rows, setRows] = useState(null);
  useEffect(() => { (async () => {
    try {
      const d = await api('/api/actions?limit=120');
      setRows(Array.isArray(d) ? d : (d.actions || d.items || []));
    } catch (e) { setRows([]); }
  })(); }, []);
  const botName = (id) => ((bots || []).find((b) => b.id === id) || {}).name || '';
  return (
    <View style={W.screen}>
      <WebTopBar title="Action log" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <FlatList
        data={rows === null ? [] : rows}
        keyExtractor={(a, i) => (a.id || 'a') + i}
        contentContainerStyle={{ paddingBottom: 30 }}
        renderItem={({ item: a }) => (
          <View style={[W.feedRow, { alignItems: 'flex-start' }]}>
            <View style={[W.feedDot, { backgroundColor: dotColor(a.status), marginTop: 9 }]} />
            <View style={{ flex: 1, minWidth: 0 }}>
              <Text style={{ color: C.text, fontSize: 12, fontWeight: '600' }} numberOfLines={1}>{(botName(a.bot_id) || a.bot_name || 'Bot').toUpperCase()} · {(a.tool || 'ACTION').toUpperCase()}</Text>
              <Text style={W.feedWhen} numberOfLines={2}>{a.url || a.path || a.summary || a.title || ''}</Text>
              <Text style={W.feedWhen}>{fmtTime(a.ts)}</Text>
            </View>
          </View>
        )}
        ListEmptyComponent={<Text style={W.mutedC}>{rows === null ? 'Loading…' : 'Nothing yet. Bot actions show up here as they happen.'}</Text>}
      />
    </View>
  );
}

// ---------------------------------------------------------------- search palette
export function SearchPalette({ onClose, onOpenBot, onOpenThread, onGoView }) {
  const [q, setQ] = useState('');
  const [res, setRes] = useState(null);
  const ins = useSafeAreaInsets();
  useEffect(() => {
    const t = setTimeout(async () => {
      const s = q.trim();
      if (!s) { setRes(null); return; }
      try {
        const d = await api('/api/search/global?q=' + encodeURIComponent(s) + '&limit=8');
        setRes({ results: d.results || [] });
      } catch (e) { setRes({ error: String(e.message || e), results: [] }); }
    }, 180);
    return () => clearTimeout(t);
  }, [q]);
  const botRow = (b) => (
    <Pressable key={'b' + b.id} onPress={() => { onClose(); onOpenBot(b); }} style={[W.tabRow, { paddingVertical: 9, paddingHorizontal: 16 }]}>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 12, flex: 1, minWidth: 0 }}>
        <Avatar bot={b} size={34} />
        <View style={{ flex: 1, minWidth: 0 }}>
          <Text style={{ color: C.text, fontSize: 14, fontWeight: '600' }} numberOfLines={1}>{b.name}</Text>
          <Text style={W.gSub} numberOfLines={1}>{b.job || 'Bot'}</Text>
        </View>
      </View>
    </Pressable>
  );
  const sec = (label, rows) => (!rows || !rows.length) ? null : (
    <View key={label}>
      <Text style={{ color: C.muted, fontSize: 12, fontWeight: '600', paddingHorizontal: 16, paddingTop: 12, paddingBottom: 4 }}>{label}</Text>
      {rows}
    </View>
  );
  const openResult = (r) => {
    onClose();
    if (r.type === 'agent' && onOpenBot) return onOpenBot({ id: r.bot_id || r.id, name: r.title, job: r.snippet });
    if (['message', 'conversation'].includes(r.type) && r.thread_id && onOpenThread) return onOpenThread(r.thread_id, r.title, r.bot_id);
    const dest = { file: 'files', workspace_file: 'files', goal: 'goals', task: 'routines', activity: 'actionlog', memory: 'memory', skill: 'skills' }[r.type];
    if (dest && onGoView) return onGoView(dest);
  };
  return (
    <Modal transparent visible onRequestClose={onClose} animationType="fade">
      <View style={{ flex: 1, backgroundColor: 'rgba(17,17,17,.32)' }}>
        <Pressable style={{ flex: 1 }} onPress={onClose} />
        <View style={{ backgroundColor: C.bg, marginHorizontal: 10, marginBottom: 200, borderRadius: 20, paddingTop: (ins.top || 0) + 8, overflow: 'hidden', maxHeight: '70%' }}>
          <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8, paddingHorizontal: 14, paddingBottom: 10 }}>
            <Text style={{ fontSize: 18, color: C.muted }}>⌕</Text>
            <TextInput
              style={[W.input, { flex: 1, borderRadius: 999, paddingVertical: 9 }]}
              placeholder="Search Bots, chats, files, routines…"
              placeholderTextColor={C.muted}
              autoFocus
              value={q}
              onChangeText={setQ}
            />
            <Pressable onPress={onClose} hitSlop={6}><Text style={{ color: C.muted, fontSize: 14, fontWeight: '700' }}>✕</Text></Pressable>
          </View>
          <ScrollView keyboardShouldPersistTaps="handled" showsVerticalScrollIndicator={false} style={{ maxHeight: '100%' }} contentContainerStyle={{ paddingBottom: 12 }}>
            {!q.trim() ? <Text style={W.mutedC}>Type to search everything.</Text> : res === null ? (
              <View style={{ padding: 16 }}><ActivityIndicator /></View>
            ) : (
              <>
                {(res.results || []).map((r, i) => <Pressable key={r.type + ':' + r.id + ':' + i} onPress={() => openResult(r)} style={[W.tabRow, { paddingVertical: 9, paddingHorizontal: 16 }]}>
                  <Icon name={r.type === 'agent' ? 'bots' : ['message', 'conversation'].includes(r.type) ? 'message' : r.type === 'file' || r.type === 'workspace_file' ? 'file' : 'search'} size={17} color={C.muted} />
                  <View style={{ flex: 1, minWidth: 0 }}>
                    <Text style={{ color: C.text, fontWeight: '700', fontSize: 13.5 }} numberOfLines={1}>{r.title}</Text>
                    <Text style={W.gSub} numberOfLines={1}>{r.type}{r.bot_name ? ' · ' + r.bot_name : ''}{r.snippet ? ' · ' + r.snippet : ''}</Text>
                  </View>
                  <Icon name="chevron" size={14} color={C.muted} />
                </Pressable>)}
                {!res.error && !(res.results || []).length ? <Text style={W.mutedC}>No matching workspace results.</Text> : null}
              </>
            )}
          </ScrollView>
        </View>
      </View>
    </Modal>
  );
}

// ---------------------------------------------------------------- plan (billing)
const PLAN_LABEL = { free: 'Free', starter: 'Starter $2/mo', pro: 'Pro $5/mo', team: 'Team $10/mo', business: 'Business $20/mo' };
const PLAN_DESC = {
  free: '3 bots · 50K tokens/week · community support',
  starter: '10 bots · 200K tokens/week · email support · Google sign-in',
  pro: '50 bots · 1M tokens/week · priority email · API access · routines',
  team: '100 bots · 5M tokens/week · 5 team members · Discord support',
  business: 'Unlimited bots · 20M tokens/week · unlimited team · phone support',
};

export function PlanScreen({ me: meProp, onUpgrade }) {
  const [plan, setPlan] = useState(meProp.plan || 'free');
  const limits = auth_mod_plan_limits(plan);
  const saving = useRef(false);
  const currentPrice = auth_mod_plan_limits(meProp.plan || 'free').price_usd || 0;
  const canUpgradeCurrent = (auth_mod_plan_limits(plan).price_usd || 0) > currentPrice;
  const doUpgrade = async () => {
    if (saving.current) return;
    saving.current = true;
    try {
      await onUpgrade(plan);
      setPlan(plan);
      Alert.alert('Plan updated', 'Your plan is now ' + PLAN_LABEL[plan] + '.');
    } catch (e) {
      Alert.alert('Upgrade failed', String(e.message || e));
    } finally { saving.current = false; }
  };
  return (
    <View style={W.screen}>
      <WebTopBar title="Plan & billing" showBack conn={false} account={meProp.email} onAvatar={() => {}} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          <Text style={{ color: C.muted, fontSize: 12, fontWeight: '600', textTransform: 'uppercase', letterSpacing: 1, marginBottom: 10 }}>Current plan</Text>
          <View style={[W.card, { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 14, marginBottom: 16, borderLeftWidth: 4, borderColor: C.ok }]}>
            <Text style={{ color: C.text, fontSize: 17, fontWeight: '800' }}>{PLAN_LABEL[plan]}</Text>
            <Text style={{ color: C.muted, fontSize: 12 }}>{limits.price_usd === 0 ? 'Free forever' : '$' + limits.price_usd + '/' + limits.interval}</Text>
          </View>
          <Text style={{ color: C.muted, fontSize: 12, fontWeight: '600', textTransform: 'uppercase', letterSpacing: 1, marginBottom: 10 }}>Upgrade to</Text>
          {Object.entries(auth_mod_all_plans()).map(([key, p]) => {
            const isCurrent = key === plan;
            const canUpgrade = p.price_usd > (limits.price_usd || 0);
            return (
              <Pressable key={key} onPress={isCurrent ? undefined : () => setPlan(key)} disabled={isCurrent || !canUpgrade}
                style={[W.card, { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 14, marginBottom: 10, opacity: (!canUpgrade && !isCurrent) ? 0.55 : 1, borderWidth: isCurrent ? 2 : 0, borderColor: isCurrent ? C.ok : 'transparent' }]}>
                <View style={{ flex: 1, minWidth: 0 }}>
                  <Text style={{ color: C.text, fontSize: 15, fontWeight: '700' }}>{PLAN_LABEL[key]}</Text>
                  <Text style={W.gSub} numberOfLines={2}>{PLAN_DESC[key]}</Text>
                </View>
                <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
                  {isCurrent ? <Text style={{ color: C.ok, fontWeight: '800' }}>Current</Text> :
                   !canUpgrade ? <Text style={{ color: C.muted, fontSize: 11 }}>Included</Text> :
                   <Text style={{ color: C.ok, fontWeight: '700' }}>${'$' + p.price_usd + '/mo'}</Text>}
                </View>
                {!isCurrent && canUpgrade ? <Text style={{ color: C.muted, fontSize: 11 }}>▸</Text> : null}
              </Pressable>
            );
          })}
          <View style={{ marginTop: 14, paddingHorizontal: 4 }}>
            <Pressable onPress={doUpgrade} disabled={saving.current || !canUpgradeCurrent()}
              style={[W.wideBlack, { marginTop: 8, opacity: (saving.current || !canUpgradeCurrent()) ? 0.5 : 1 }]}>
              <Text style={{ color: '#fff', fontWeight: '800', fontSize: 15 }}>
                {saving.current ? 'Updating…' : 'Switch to ' + PLAN_LABEL[plan]}
              </Text>
            </Pressable>
          </View>
          <View style={{ marginTop: 12, alignItems: 'center' }}>
            <Pressable onPress={() => Alert.alert('Billing', 'Upgrades are handled by the server admin. Pick a plan above and tap Switch — your server owner will activate it (Stripe checkout comes next).')}>
              <Text style={{ color: C.muted, fontSize: 12, fontWeight: '600' }}>How paid plans work</Text>
            </Pressable>
          </View>
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- admin: stats
export function AdminStatsScreen({ stats, onRefresh, onOpenEngineering }) {
  const [d, setD] = useState(stats || null);
  const [loading, setLoading] = useState(!d);
  useEffect(() => { (async () => {
    if (loading) {
      try { setD(await api('/api/admin/stats')); } catch (e) { setD({}); }
      finally { setLoading(false); }
    } else if (onRefresh) { onRefresh(); }
  })(); }, []);
  const big = (cap, val, sub) => (
    <View style={[W.card, { flex: 1, minWidth: 0, padding: 14, gap: 6 }]}>
      <Text style={W.tileCap}>{cap}</Text>
      <Text style={{ color: C.text, fontSize: 26, fontWeight: '800' }}>{Number(val || 0).toLocaleString()}</Text>
      {sub && <Text style={W.gSub}>{sub}</Text>}
    </View>
  );
  return (
    <View style={W.screen}>
      <WebTopBar title="Admin · stats" showBack conn={false} account="admin" onAvatar={() => {}} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          {loading ? <View style={{ padding: 20 }}><ActivityIndicator /></View> : (
            <>
              <View style={{ flexDirection: 'row', gap: 10, marginBottom: 16 }}>
                {big('Accounts', d.accounts, 'signed up')}
                {big('Bots', d.bots, 'across all users')}
                {big('Threads', d.threads, 'conversations')}
                {big('Tokens this week', d.week_tokens, d.today_tokens != null ? ('· ' + Number(d.today_tokens).toLocaleString() + ' today') : '')}
              </View>
              <Text style={W.section}>Server</Text>
              <View style={[W.card, { padding: 14, marginBottom: 10 }]}>
                <Text style={{ color: C.text, fontSize: 13, fontWeight: '600' }}>Version</Text>
                <Text style={{ color: C.muted, fontSize: 12 }}>{d.version || '—'}</Text>
              </View>
              <Pressable onPress={runCheck} style={[W.card, { padding: 14, marginBottom: 10 }]}>
                <Text style={{ color: C.ok, fontWeight: '700' }}>Check for app update</Text>
              </Pressable>
              <Pressable onPress={onOpenEngineering} style={[W.card, { padding: 14, marginBottom: 10, flexDirection: 'row', alignItems: 'center', gap: 12 }]}>
                <Icon name="tools" size={22} color={C.primary} />
                <View style={{ flex: 1 }}>
                  <Text style={{ color: C.text, fontWeight: '800', fontSize: 14 }}>Admin Engineering Bot</Text>
                  <Text style={W.gSub}>Create an isolated coding workspace and open its chat</Text>
                </View>
                <Icon name="chevron" size={18} color={C.muted} />
              </Pressable>
            </>
          )}
        </View>
      </ScrollView>
    </View>
  );
  function runCheck() { onRefresh && onRefresh(); }
}

// ---------------------------------------------------------------- admin: engineering agent setup
export function AdminEngineeringScreen({ onOpenBot }) {
  const [data, setData] = useState(null);
  const [machineId, setMachineId] = useState('');
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [savingConfig, setSavingConfig] = useState(false);
  const [error, setError] = useState('');
  const load = async () => {
    setLoading(true); setError('');
    try { const next = await api('/api/admin/engineering'); setData(next); setMachineId(next?.deployment?.machine_id || ''); }
    catch (e) { setError(String(e.message || e)); }
    finally { setLoading(false); }
  };
  const saveConfig = async () => {
    if (savingConfig) return;
    setSavingConfig(true); setError('');
    try { setData(await api('/api/admin/engineering/config', { method: 'PUT', body: JSON.stringify({ machine_id: machineId.trim() }) })); }
    catch (e) { setError(String(e.message || e)); }
    finally { setSavingConfig(false); }
  };
  useEffect(() => { load(); }, []);
  const openEngineer = async () => {
    if (creating) return;
    setCreating(true); setError('');
    try {
      const result = await api('/api/admin/engineering/bot', { method: 'POST', body: '{}' });
      if (result && result.bot && onOpenBot) onOpenBot(result.bot);
      else setError('The server did not return the Engineering Bot.');
    } catch (e) { setError(String(e.message || e)); }
    finally { setCreating(false); }
  };
  return (
    <View style={W.screen}>
      <WebTopBar title="Admin · engineering" showBack conn={false} account="admin" onAvatar={() => {}} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ padding: 16, paddingBottom: 32, gap: 12 }} showsVerticalScrollIndicator={false}>
        <View style={[W.card, { padding: 16, gap: 8 }]}>
          <Text style={{ color: C.text, fontSize: 18, fontWeight: '900' }}>Fix ZerotheBot with an engineering agent</Text>
          <Text style={W.gSub}>The Admin Engineer works in a private copy of the source. It can inspect files, make edits, run a short list of isolated checks, and show you the diff in chat.</Text>
          <Text style={W.gSub}>It cannot use the shared computer or other users’ integrations. Release builds are separate and always ask for your approval.</Text>
          {loading ? <ActivityIndicator style={{ marginVertical: 8 }} /> : (
            <>
              <View style={{ padding: 12, borderRadius: 12, backgroundColor: data?.source?.available ? C.okSoft : C.warnSoft }}>
                <Text style={{ color: C.text, fontWeight: '800', fontSize: 12 }}>Source checkout</Text>
                <Text style={W.gSub}>{data?.source?.available ? `${data.source.root_name || 'ZerotheBot'} · private copy per task` : (data?.source?.reason || 'Unavailable')}</Text>
              </View>
              <View style={{ padding: 12, borderRadius: 12, backgroundColor: data?.source?.sandbox_available ? C.okSoft : C.warnSoft }}>
                <Text style={{ color: C.text, fontWeight: '800', fontSize: 12 }}>Isolated checks</Text>
                <Text style={W.gSub}>{data?.source?.sandbox_available ? 'Available · Python compile, backend tests, Android JS bundle' : (data?.source?.sandbox_reason || 'Sandbox unavailable; checks will fail closed')}</Text>
              </View>
              <Pressable disabled={!data?.source?.available || creating} onPress={openEngineer} style={[W.wideBlack, { marginTop: 4, opacity: !data?.source?.available || creating ? 0.55 : 1 }]}>
                <Text style={{ color: '#fff', fontWeight: '800', textAlign: 'center' }}>{creating ? 'Opening…' : data?.bot ? 'Open Admin Engineer chat' : 'Create Admin Engineer'}</Text>
              </Pressable>
            </>
          )}
          {error ? <Text style={{ color: C.bad, fontSize: 12 }}>{error}</Text> : null}
        </View>
        <View style={[W.card, { padding: 16, gap: 9 }]}>
          <Text style={{ color: C.text, fontWeight: '800', fontSize: 14 }}>InstaBox release target</Text>
          <Text style={W.gSub}>Use the running ZerotheBot InstaBox build/service machine. Its ID can be detected from the current Android build configuration. The API key stays in the server’s encrypted connector vault.</Text>
          <TextInput value={machineId} onChangeText={setMachineId} autoCapitalize="none" autoCorrect={false}
            placeholder="m_…" placeholderTextColor={C.faint}
            style={{ minHeight: 44, borderWidth: 1, borderColor: C.line, borderRadius: 12, backgroundColor: C.panel, color: C.text, paddingHorizontal: 12, fontSize: 13 }} />
          <Text style={W.gSub}>{data?.deployment?.configured ? 'Deployment is configured · every release still asks you to approve.' : 'Deployment is not configured yet.'}</Text>
          <Pressable onPress={saveConfig} disabled={savingConfig} style={[W.pillBtn, { alignItems: 'center', opacity: savingConfig ? 0.55 : 1 }]}>
            <Text style={{ color: C.primary, fontWeight: '800' }}>{savingConfig ? 'Saving…' : 'Save release target'}</Text>
          </Pressable>
        </View>
        <View style={[W.card, { padding: 16, gap: 8 }]}>
          <Text style={{ color: C.text, fontWeight: '800', fontSize: 14 }}>Recent engineering tasks</Text>
          {!data?.tasks?.length ? <Text style={W.gSub}>No workspaces yet.</Text> : data.tasks.map((task) => (
            <View key={task.id} style={{ paddingVertical: 8, borderTopWidth: 1, borderColor: C.line }}>
              <Text style={{ color: C.text, fontWeight: '700', fontSize: 12 }}>{task.title}</Text>
              <Text style={W.gSub}>{task.status} · {task.last_check ? `${task.last_check}: ${task.last_check_status}` : 'checks not run'}</Text>
            </View>
          ))}
        </View>
        <View style={[W.card, { padding: 16, gap: 8 }]}>
          <Text style={{ color: C.text, fontWeight: '800', fontSize: 14 }}>Release receipts</Text>
          {!data?.releases?.length ? <Text style={W.gSub}>Published releases will show their exact files, check result, APK hash, and link here.</Text> : data.releases.map((release) => (
            <View key={release.id} style={{ paddingVertical: 9, borderTopWidth: 1, borderColor: C.line, gap: 3 }}>
              <Text style={{ color: C.text, fontWeight: '700', fontSize: 12 }}>{new Date((release.created_at || 0) * 1000).toLocaleString()} · {release.status}</Text>
              <Text style={W.gSub}>{(release.files || []).length} changed files · {release.check_id || 'no check'}: {release.check_status || 'unknown'} · restart {release.backend_restart || 'unknown'}</Text>
              <Text style={W.gSub} numberOfLines={1}>SHA-256 · {release.apk_sha256 || 'not returned'}</Text>
              <View style={{ flexDirection: 'row', gap: 7, flexWrap: 'wrap' }}>
                {!!release.apk_url && <Pressable onPress={() => Linking.openURL(release.apk_url).catch(() => Alert.alert('Could not open APK link'))} style={[W.pillBtn, { alignSelf: 'flex-start', marginTop: 3 }]}><Text style={W.pillBtnT}>Download this APK</Text></Pressable>}
                {!!release.bundle_url && <Pressable onPress={() => { const { base, token } = conf(); Linking.openURL(base + release.bundle_url + '?token=' + encodeURIComponent(token)).catch(() => Alert.alert('Could not open review bundle')); }} style={[W.pillBtn, { alignSelf: 'flex-start', marginTop: 3 }]}><Text style={W.pillBtnT}>Download source and report</Text></Pressable>}
              </View>
            </View>
          ))}
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- admin: users list
export function AdminUsersScreen({ users: usersProp, onSetPlan, onSetAdmin, onOpenUser }) {
  const [d, setD] = useState(usersProp || null);
  const [loading, setLoading] = useState(!d);
  useEffect(() => { (async () => {
    if (loading) {
      try { setD(await api('/api/admin/users')); } catch (e) { setD({ users: [] }); }
      finally { setLoading(false); }
    } else if (usersProp) { setD(usersProp); }
  })(); }, []);
  const us = (d && d.users) || [];
  return (
    <View style={W.screen}>
      <WebTopBar title="Admin · users" showBack conn={false} account="admin" onAvatar={() => {}} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          <View style={{ flexDirection: 'row', gap: 8, marginBottom: 10, paddingBottom: 8, borderBottomWidth: 1, borderColor: C.line }}>
            <View style={{ flex: 1, minWidth: 0 }}><Text style={W.tileCap}>Account</Text></View>
            <View style={{ minWidth: 70 }}><Text style={W.tileCap}>Plan</Text></View>
            <View style={{ minWidth: 60 }}><Text style={W.tileCap}>Admin</Text></View>
            <View style={{ minWidth: 70 }}><Text style={W.tileCap}>Tokens wk</Text></View>
            <View style={{ minWidth: 70 }}><Text style={W.tileCap}>Bots</Text></View>
          </View>
          {loading ? <View style={{ padding: 20 }}><ActivityIndicator /></View> : (
            us.length === 0 ? <Text style={[W.mutedC, { paddingHorizontal: 16 }]}>No users.</Text> :
            us.map((u) => {
              const isMe = u.email === (usersProp && usersProp.current_admin);
              const isSelfAdmin = u.is_admin && isMe;
              return (
                <Pressable key={u.email} onPress={() => onOpenUser(u)}
                  style={[W.tabRow, { paddingVertical: 10, paddingHorizontal: 14, borderBottomWidth: 1, borderColor: C.line, alignItems: 'center' }]}>
                  <View style={{ flex: 1, minWidth: 0, flexDirection: 'row', alignItems: 'center', gap: 10 }}>
                    <Text style={{ color: C.text, fontWeight: '700', fontSize: 13, minWidth: 0 }}>{u.email}</Text>
                    {u.is_admin ? <Text style={{ color: C.ok, fontSize: 10, fontWeight: '800' }}>ADMIN</Text> : null}
                  </View>
                  <View style={{ minWidth: 70 }}>
                    <Text style={{ color: C.muted, fontSize: 11, fontWeight: '600' }}>{(auth_mod_plan_label(u.plan || 'free'))}</Text>
                  </View>
                  <View style={{ minWidth: 60, alignItems: 'center' }}>
                    {u.is_admin ? <Text style={{ color: C.ok, fontSize: 11 }}>●</Text> : <Text style={{ color: C.muted, fontSize: 11 }}>○</Text>}
                  </View>
                  <View style={{ minWidth: 70, alignItems: 'flex-end' }}>
                    <Text style={{ color: C.text, fontSize: 11, fontWeight: '600' }}>{Number(u.week_tokens || 0).toLocaleString()}</Text>
                  </View>
                  <View style={{ minWidth: 70, alignItems: 'flex-end' }}>
                    <Text style={{ color: C.text, fontSize: 11, fontWeight: '600' }}>{u.bots_count}</Text>
                  </View>
                  <Pressable onPress={() => onOpenUser(u)} hitSlop={20}
                    style={{ padding: 6 }}><Text style={{ color: C.ok, fontWeight: '700' }}>▸</Text></Pressable>
                </Pressable>
              );
            })
          )}
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- admin: user detail
export function AdminUserDetailScreen({ user: userProp, onSetPlan, onSetAdmin }) {
  const [d, setD] = useState(userProp || null);
  const [saving, setSaving] = useState(false);
  useEffect(() => { if (userProp && (!d || d.email !== userProp.email)) setD(userProp); }, [userProp]);
  const pl = d ? auth_mod_plan_limits(d.plan || 'free') : null;
  const doSetPlan = async (p) => {
    if (!d || saving) return;
    setSaving(true);
    try { await onSetPlan(d.email, p); setD({ ...d, plan: p }); Alert.alert('Plan set', d.email + ' → ' + pl.label); }
    catch (e) { Alert.alert('Failed', String(e.message || e)); }
    finally { setSaving(false); }
  };
  const doToggleAdmin = async () => {
    if (!d || saving) return;
    setSaving(true);
    try { await onSetAdmin(d.email, !d.is_admin); setD({ ...d, is_admin: !d.is_admin }); Alert.alert('Admin', d.is_admin ? 'revoked' : 'granted'); }
    catch (e) { Alert.alert('Failed', String(e.message || e)); }
    finally { setSaving(false); }
  };
  return (
    <View style={W.screen}>
      <WebTopBar title={"Admin · " + (d ? d.email : 'user') + " account"} showBack conn={false} account="admin" onAvatar={() => {}} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          {!d ? <View style={{ padding: 20 }}><ActivityIndicator /></View> : (
            <>
              <View style={[W.card, { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 14, marginBottom: 16 }]}>
                <Avatar bot={{ name: d.email, emoji: '👤' }} size={44} />
                <View style={{ flex: 1, minWidth: 0 }}>
                  <Text style={{ color: C.text, fontSize: 18, fontWeight: '800' }}>{d.email}</Text>
                  <Text style={W.gSub} numberOfLines={2}>{d.is_admin ? 'Server administrator' : 'Standard user'} · {d.google_only ? 'Google sign-in only' : 'Email + password'}</Text>
                </View>
                <Pressable onPress={doToggleAdmin} disabled={saving}
                  style={[W.pillBtn, { backgroundColor: d.is_admin ? '#b00020' : C.solid, paddingHorizontal: 14 }]}>
                  <Text style={{ color: '#fff', fontWeight: '800' }}>{d.is_admin ? 'Revoke admin' : 'Make admin'}</Text>
                </Pressable>
              </View>
              <Text style={{ color: C.muted, fontSize: 12, fontWeight: '600', textTransform: 'uppercase', letterSpacing: 1, marginBottom: 10 }}>Plan</Text>
              <View style={{ paddingHorizontal: 2 }}>
                {Object.entries(PLANS).map(([key, p]) => (
                  <Pressable key={key} onPress={() => doSetPlan(key)} disabled={saving || key === d.plan}
                    style={[W.card, { flexDirection: 'row', alignItems: 'center', gap: 10, padding: 12, marginBottom: 8, opacity: key === d.plan ? 1 : 0.9, borderWidth: key === d.plan ? 2 : 0, borderColor: C.ok }]}>
                    <View style={{ flex: 1, minWidth: 0 }}>
                      <Text style={{ color: C.text, fontWeight: '700', fontSize: 14 }}>{p.label}</Text>
                      <Text style={W.gSub} fontSize={11}>{p.price_usd === 0 ? 'Free' : '$' + p.price_usd + '/mo'}</Text>
                    </View>
                    <View style={{ minWidth: 56, alignItems: 'flex-end' }}>
                      <Text style={{ color: key === d.plan ? C.ok : C.muted, fontWeight: '800' }}>{key === d.plan ? 'Current' : p.price_usd === 0 ? 'Free' : '$' + p.price_usd}</Text>
                    </View>
                  </Pressable>
                ))}
              </View>
              <View style={[W.card, { padding: 14, marginTop: 14 }]}>
                <Text style={W.tileCap}>Usage</Text>
                <View style={{ flexDirection: 'row', gap: 12, marginTop: 8 }}>
                  <View style={{ flex: 1, minWidth: 0 }}>
                    <Text style={W.tileCap}>Today</Text>
                    <Text style={{ color: C.text, fontSize: 20, fontWeight: '800' }}>{Number(d.today_tokens || 0).toLocaleString()}</Text>
                  </View>
                  <View style={{ flex: 1, minWidth: 0 }}>
                    <Text style={W.tileCap}>This week</Text>
                    <Text style={{ color: C.text, fontSize: 20, fontWeight: '800' }}>{Number(d.week_tokens || 0).toLocaleString()}</Text>
                  </View>
                  <View style={{ flex: 1, minWidth: 0 }}>
                    <Text style={W.tileCap}>Bots</Text>
                    <Text style={{ color: C.text, fontSize: 20, fontWeight: '800' }}>{d.bots_count}</Text>
                  </View>
                </View>
              </View>
              <Text style={W.section}>Bots owned by this user</Text>
              {!d.bots || d.bots.length === 0 ? <Text style={[W.mutedC, { paddingHorizontal: 4, marginTop: 6 }]}>No bots yet.</Text> :
                d.bots.map((b) => (
                  <Pressable key={b.id} style={[W.tabRow, { paddingVertical: 8, paddingHorizontal: 4, borderBottomWidth: 1, borderColor: C.line }]}>
                    <View style={{ flex: 1, minWidth: 0 }}>
                      <Text style={{ color: C.text, fontWeight: '600', fontSize: 13 }}>{b.name}</Text>
                      <Text style={W.gSub} fontSize={11}>{(b.job || 'Bot') + ' · ' + (b.approval_mode || 'ask')}</Text>
                    </View>
                    <View style={{ minWidth: 56, alignItems: 'flex-end' }}>
                      <Text style={{ color: C.muted, fontSize: 11 }}>{b.owner || '—'}</Text>
                    </View>
                  </Pressable>
                ))}
              </>
            )}
          </View>
        </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- admin: settings
export function AdminSettingsScreen({ settings: settingsProp, onRefresh }) {
  const [d, setD] = useState(settingsProp || null);
  const [loading, setLoading] = useState(!d);
  useEffect(() => { (async () => {
    if (loading) {
      try { setD(await api('/api/admin/settings')); } catch (e) { setD({}); }
      finally { setLoading(false); }
    } else if (settingsProp) { setD(settingsProp); }
  })(); }, []);
  const s = (d && d.settings) || {};
  const kv = (k, v) => (
    <Pressable key={k} style={[W.tabRow, { paddingVertical: 8, paddingHorizontal: 4, borderBottomWidth: 1, borderColor: C.line }]}>
      <View style={{ flex: 1, minWidth: 0 }}>
        <Text style={{ color: C.text, fontWeight: '600', fontSize: 12 }}>{k}</Text>
      </View>
      <View style={{ minWidth: 120, alignItems: 'flex-end' }}>
        <Text style={{ color: C.muted, fontSize: 11 }}>{v === undefined || v === null || v === '' ? '—' : String(v).length > 40 ? String(v).slice(0, 37) + '…' : String(v)}</Text>
      </View>
    </Pressable>
  );
  return (
    <View style={W.screen}>
      <WebTopBar title="Admin · settings" showBack conn={false} account="admin" onAvatar={() => {}} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          <View style={[W.card, { padding: 14, marginBottom: 10 }]}>
            <Text style={{ color: C.text, fontWeight: '700', fontSize: 13 }}>{d.api_base || '—'}</Text>
            <Text style={W.gSub} fontSize={11}>Server API base</Text>
          </View>
          {Object.entries(s).map(([section, val]) => {
            if (typeof val !== 'object' || val === null || Array.isArray(val)) return null;
            return (
              <View key={section} style={{ marginBottom: 10 }}>
                <Text style={{ color: C.muted, fontSize: 12, fontWeight: '600', textTransform: 'uppercase', letterSpacing: 1 }}>{section}</Text>
                {Object.entries(val).map(([k, v]) => kv(section + '.' + k, typeof v === 'object' ? JSON.stringify(v) : v))}
              </View>
            );
          })}
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- approval center (Muse-style Allow/Deny)
export function ApprovalCenterView({ conn, account, onAvatar, onOpenThread }) {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [deciding, setDeciding] = useState({});

  useEffect(() => { (async () => {
    try {
      const d = await api('/api/approvals/center');
      setItems(d.approvals || []);
    } catch (e) { setItems([]); }
    finally { setLoading(false); }
  })(); }, []);

  const decide = async (item, approve) => {
    setDeciding((prev) => ({ ...prev, [item.id]: true }));
    try {
      await approvalDecide(item.id, approve);
      setItems(items.filter((i) => i.id !== item.id));
      if (onOpenThread && item.thread_id) {
        // handled by parent navigation
      }
    } catch (e) {
      Alert.alert('Decision failed', String(e.message || e));
    }
    finally { setDeciding((prev) => { const n = { ...prev }; delete n[item.id]; return n; }); }
  };

  const priceText = (item) => {
    if (item.category === 'access') return '';
    const c = item.currency || '$';
    const p = item.price || '';
    return p ? c + ' ' + p : (c === '$' ? 'Price not shown' : '');
  };

  return (
    <View style={W.screen}>
      <WebTopBar title="Approvals" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          {loading ? <View style={{ padding: 20 }}><ActivityIndicator /></View> :
            items.length === 0 ? (
              <View style={[W.card, { alignItems: 'center', padding: 30 }]}>
                <Icon name="check" size={38} color={C.ok} width={2.6} />
                <Text style={{ color: C.text, fontWeight: '700', marginTop: 10 }}>All caught up</Text>
                <Text style={W.gSub} textAlign='center'>No actions waiting for your approval.</Text>
              </View>
            ) : (
              items.map((item) => (
                <Pressable key={item.id} style={[W.card, { flexDirection: 'row', gap: 12, padding: 14, marginBottom: 12 }]}>
                  {item.image_url ? (
                    <Image source={{ uri: item.image_url }} style={{ width: 70, height: 70, borderRadius: 10 }} />
                  ) : (
                    <View style={{ width: 70, height: 70, borderRadius: 10, backgroundColor: C.panel2, alignItems: 'center', justifyContent: 'center' }}>
                      <Icon name="robot" size={28} color={C.muted} />
                    </View>
                  )}
                  <View style={{ flex: 1, minWidth: 0 }}>
                    <Text style={{ color: C.text, fontWeight: '700', fontSize: 15, minWidth: 0 }} numberOfLines={2}>
                      {item.item || item.summary || item.title}
                    </Text>
                    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 4 }}>
                      {item.merchant ? <Text style={{ color: C.muted, fontSize: 11, fontWeight: '600' }}>{item.merchant}</Text> : null}
                      <Text style={{ color: C.muted, fontSize: 11 }}>{item.action || item.category}</Text>
                    </View>
                    {item.category === 'access' && (item.resources || []).length > 1 ? <Text style={{ color: C.muted, fontSize: 11, marginTop: 5 }} numberOfLines={2}>{item.resources.map((r) => r.title || r.resource).join(' · ')}</Text> : null}
                    {!!priceText(item) && <Text style={{ color: priceText(item).includes('not') ? C.muted : C.ok, fontWeight: '800', fontSize: 16, marginTop: 6 }}>{priceText(item)}</Text>}
                  </View>
                  <View style={{ gap: 8 }}>
                    <Pressable onPress={() => decide(item, false)} disabled={deciding[item.id]}
                      style={[W.pillBtn, { backgroundColor: '#b00020', paddingHorizontal: 14, paddingVertical: 8, minWidth: 60 }]}>
                      <Text style={{ color: '#fff', fontWeight: '800', fontSize: 13 }}>
                        {deciding[item.id] ? '…' : 'Deny'}
                      </Text>
                    </Pressable>
                    {item.category === 'access' && (item.resources || []).length > 1 ? (
                      <Pressable onPress={() => onOpenThread && onOpenThread(item.thread_id, item.bot_name + ' · access request', item.bot_id)}
                        style={[W.wideBlack, { paddingHorizontal: 12, paddingVertical: 8, minWidth: 80 }]}>
                        <Text style={{ color: '#fff', fontWeight: '800', fontSize: 12 }}>Choose in chat</Text>
                      </Pressable>
                    ) : (
                      <Pressable onPress={() => decide(item, true)} disabled={deciding[item.id]}
                        style={[W.wideBlack, { paddingHorizontal: 16, paddingVertical: 8, minWidth: 70 }]}>
                        <Text style={{ color: '#fff', fontWeight: '800', fontSize: 13 }}>
                          {deciding[item.id] ? '…' : 'Allow once'}
                        </Text>
                      </Pressable>
                    )}
                  </View>
                </Pressable>
              ))
            )}
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- muse: agent profile / home
export function MuseProfileView({ conn, account, onAvatar, onGoView }) {
  return (
    <View style={W.screen}>
      <View style={W.museHeader}>
        <View style={W.museAvatar}>
          <Icon name="robot" size={22} color={C.muted} />
        </View>
        <Text style={W.museName}>Muse</Text>
        <View style={W.museStatus}>
          <View style={W.museDot} />
          <Text>Connected</Text>
        </View>
        <View style={W.museActionRow}>
          <Pressable style={W.museActionBtn}><Icon name="tools" size={17} color={C.text} /><Text style={W.museActionT}>All</Text></Pressable>
          <Pressable style={W.museActionBtn}><Icon name="shield" size={17} color={C.text} /><Text style={W.museActionT}>Protect</Text></Pressable>
          <Pressable style={W.museActionBtn}><Icon name="routines" size={17} color={C.text} /><Text style={W.museActionT}>History</Text></Pressable>
          <Pressable style={W.museActionBtn}><Icon name="info" size={17} color={C.text} /><Text style={W.museActionT}>ID</Text></Pressable>
        </View>
      </View>
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 2 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
            <Text style={W.museSection}>Needs review</Text>
            <Text style={{ color: C.muted, fontSize: 11, fontWeight: '600' }}>…</Text>
          </View>
          <View style={[W.museCard, { flexDirection: 'row', gap: 12, padding: 14 }]}>
            <View style={{ width: 48, height: 48, borderRadius: 12, backgroundColor: '#f6f9ff', alignItems: 'center', justifyContent: 'center' }}>
              <Icon name="mail" size={22} color={C.primary} />
            </View>
            <View style={{ flex: 1, minWidth: 0 }}>
              <Text style={W.museTitle}>Allow Muse to send emails in Gmail?</Text>
              <Text style={W.museSub}>Hatch wants to send a follow up email to your golf group to revise the course for Thursday.</Text>
              <Text style={W.museDetails}>Details ▸</Text>
            </View>
          </View>
          <View style={W.museBtnRow}>
            <Pressable style={W.museBtnPrimary}><Text style={W.museBtnPrimaryT}>Allow once</Text></Pressable>
          </View>
          <View style={W.museBtnRow2}>
            <Pressable style={W.museBtnGhost2}><Text style={W.museBtnGhost2T}>Allow for this task</Text></Pressable>
            <Pressable style={W.museBtnGhost2}><Text style={W.museBtnGhost2T}>Deny</Text></Pressable>
          </View>
          <View style={{ marginTop: 18 }}>
            <Text style={W.museSection}>Approvals history</Text>
            <View style={[W.museCard, { padding: 0 }]}>
              <View style={[W.museHistoryItem, { borderBottomWidth: 0 }]}>
                <View style={W.museHistoryIcon}><Icon name="cart" size={19} color={C.primary} /></View>
                <View style={W.museHistoryText}>
                  <Text style={W.museHistoryTitle}>Create a spend request</Text>
                  <Text style={W.museHistorySub}>To buy new headcovers for $56.00 at Dor…</Text>
                </View>
                <Text style={W.museHistoryRight}>Allowed for this task · 3:34pm</Text>
              </View>
              <View style={W.museHistoryItem}>
                <View style={W.museHistoryIcon}><Icon name="camera" size={19} color={C.primary} /></View>
                <View style={W.museHistoryText}>
                  <Text style={W.museHistoryTitle}>Post to Instagram</Text>
                  <Text style={W.museHistorySub}>Share 3 photos as a post to your account</Text>
                </View>
                <Text style={W.museHistoryRight}>Allowed for this task · 11:44am</Text>
              </View>
            </View>
          </View>
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- muse: connectors (live)
// Wired to the real /api/plugins + /api/mcp endpoints. OAuth connectors open
// the vendor's sign-in in the system browser; the server deep-links back to
// zerothebot://plugins/... once the grant is done.
const CONNECTOR_ICONS = {
  gmail: 'gmail', google_calendar: 'googlecalendar', gcal: 'googlecalendar',
  gdocs: 'googledocs', gdrive: 'googledrive', slack: 'slack', notion: 'notion', linear: 'linear',
  'google-calendar': 'googlecalendar', 'google-drive': 'googledrive', 'google-analytics': 'googleanalytics',
  jira: 'jira', github: 'github', 'atlassian-rovo': 'atlassian', 'monday-com': 'mondaydotcom',
  'next-js': 'nextdotjs', 'microsoft-learn-docs': 'microsoft', 'microsoft-work-iq-outlook-teams-m365': 'microsoft',
};
const DIRECTORY_PROVIDER_ALIASES = {
  'google mail': ['gmail'], 'gmail': ['gmail'], 'google calendar': ['google_calendar', 'gcal'],
  'google drive': ['gdrive'], 'google docs': ['gdocs'], 'google sheets': ['gdocs'],
  'google workspace': ['gmail', 'google_calendar', 'gdrive', 'gdocs'],
  'microsoft teams': ['teams'], 'teams': ['teams'], 'microsoft outlook': ['outlook'],
  'hubspot crm': ['hubspot'], 'salesforce crm': ['salesforce'], 'quickbooks online': ['quickbooks'],
  'xero accounting': ['xero'], 'zoom meetings': ['zoom'], 'whatsapp business': ['whatsapp'],
};
function directoryKey(value) { return String(value || '').toLowerCase().replace(/[^a-z0-9]/g, ''); }
const PROVIDER_ALIASES = {
  googlemail: 'gmail', googlegmail: 'gmail', googlecalendar: 'googlecalendar',
  googledrive: 'googledrive', googledocs: 'googledocs', microsoftteams: 'teams',
  microsoftoutlook: 'outlook', whatsappbusiness: 'whatsapp', xeroaccounting: 'xero',
  quickbooksonline: 'quickbooks', salesforcecrm: 'salesforce', jira: 'atlassian',
  jiraconfluence: 'atlassian',
};
function providerKey(value) {
  const k = directoryKey(value);
  return PROVIDER_ALIASES[k] || k;
}
function isVerifiedDirectoryMcp(entry) {
  const registry = (entry && entry.registry) || {};
  return registry.verified === 'vendor-docs'
    || (registry.verified_registry === true && registry.verified_vendor_server === true);
}
// Connection status proven by a real MCP handshake, keyed "<catalog-kind>:<id>".
const LIVE_ENTRIES = (ConnectorLive && ConnectorLive.entries) || {};
function liveEntry(kind, entry, entries = LIVE_ENTRIES) {
  const bucket = kind === 'mcp' ? 'mcps' : kind;
  return entries[bucket + ':' + String((entry && entry.id) || '')] || null;
}
function liveLabel(live) {
  if (!live) return '';
  if (live.status === 'ready') return 'Ready' + (live.tools ? ' · ' + live.tools + ' tools' : '');
  if (live.status === 'needs_auth') return 'Sign-in required';
  if (live.status === 'needs_credentials') return 'Credential required';
  if (live.status === 'blocked') return 'Blocked · not the publisher';
  if (live.status === 'dead') return 'Unavailable';
  return '';
}
function liveCountsFor(kind, entries = LIVE_ENTRIES) {
  const k = kind === 'mcp' ? 'mcps' : kind;
  const by = entries === LIVE_ENTRIES ? ((ConnectorLive && ConnectorLive.by_kind && ConnectorLive.by_kind[k]) || null) : null;
  if (by) return by;
  const out = {};
  Object.keys(entries).forEach((key) => {
    if (!key.startsWith(k + ':')) return;
    const s = (entries[key] && entries[key].status) || 'no_endpoint';
    out[s] = (out[s] || 0) + 1;
  });
  return out;
}
function liveSummary(kind, entries = LIVE_ENTRIES) {
  const c = liveCountsFor(kind, entries);
  const parts = [];
  if (c.ready) parts.push(c.ready + ' ready');
  if (c.needs_auth) parts.push(c.needs_auth + ' sign-in');
  if (c.needs_credentials) parts.push(c.needs_credentials + ' need credentials');
  if (c.blocked) parts.push(c.blocked + ' blocked');
  return parts.join(' · ');
}
function findDirectoryConnector(entry, plugins) {
  const names = [entry && entry.name, ...(DIRECTORY_PROVIDER_ALIASES[String(entry && entry.name || '').toLowerCase()] || [])];
  const keys = new Set(names.map(directoryKey).filter(Boolean));
  return (plugins || []).find((p) => keys.has(directoryKey(p.id)) || keys.has(directoryKey(p.name))) || null;
}
function ConnectorIcon({ plugin, size = 19 }) {
  const id = String(plugin && plugin.id || '').toLowerCase();
  const brand = BrandIcons[CONNECTOR_ICONS[id] || id];
  if (!brand) {
    // Do not invent a logo from the provider name. Unknown providers remain
    // usable only when their endpoint/auth contract is verified, and use a
    // neutral connector glyph until an official brand asset is available.
    return <View style={{ width: size + 12, height: size + 12, borderRadius: (size + 12) / 3, alignItems: 'center', justifyContent: 'center', backgroundColor: C.panel2 }}><Icon name="plug" size={size * .8} color={C.muted} /></View>;
  }
  return <Svg width={size} height={size} viewBox="0 0 24 24">{brand.paths.map((d, i) => <Path key={i} d={d} fill={brand.color} />)}</Svg>;
}
function mcpDot(status) {
  if (status === 'connected') return C.ok;
  if (status === 'error') return C.bad;
  if (status === 'disabled') return C.muted;
  return C.warn;
}

// Curated from vendor documentation. These are configuration starters, not claims
// that credentials or provider-side permissions have already been granted.
// Verified 2026-11 against each vendor's own docs (no third-party proxies).
const MCP_STARTERS = [
  { name: 'Microsoft Learn', transport: 'Streamable HTTP', auth: 'No sign-in needed — public docs service', noauth: true, url: 'https://learn.microsoft.com/api/mcp', docs: 'https://learn.microsoft.com/en-us/training/support/mcp', config: null },
  { name: 'Cloudinary', transport: 'Streamable HTTP', auth: 'OAuth sign-in (or API-key headers)', oauth: true, url: 'https://asset-management.mcp.cloudinary.com/mcp', docs: 'https://cloudinary.com/documentation/cloudinary_llm_mcp', config: null },
  { name: 'Replicate', transport: 'Streamable HTTP', auth: 'Sign-in supplies your Replicate API token', oauth: true, url: 'https://mcp.replicate.com', docs: 'https://replicate.com/docs/reference/mcp', config: null },
  { name: 'LaunchDarkly', transport: 'Streamable HTTP', auth: 'OAuth sign-in (2h tokens, re-auth ~90 days)', oauth: true, url: 'https://mcp.launchdarkly.com/mcp', docs: 'https://launchdarkly.com/docs/home/getting-started/mcp-hosted.md', config: null },
  { name: 'Jam', transport: 'Streamable HTTP', auth: 'OAuth sign-in', oauth: true, url: 'https://mcp.jam.dev/mcp', docs: 'https://jam.dev/docs/jam-mcp', config: null },
  { name: 'Buildkite', transport: 'Streamable HTTP', auth: 'OAuth sign-in', oauth: true, url: 'https://mcp.buildkite.com/mcp', docs: 'https://buildkite.com/docs/apis/mcp-servers', config: null },
  { name: 'Netlify', transport: 'Streamable HTTP', auth: 'OAuth sign-in', oauth: true, url: 'https://mcp.netlify.com/mcp', docs: 'https://docs.netlify.com/build/zaraz/configure/mcp', config: null },
  { name: 'Expo (EAS)', transport: 'Streamable HTTP', auth: 'OAuth sign-in', oauth: true, url: 'https://mcp.expo.dev/mcp', docs: 'https://docs.expo.dev/mcp/', config: null },
  { name: 'Prisma', transport: 'Streamable HTTP', auth: 'OAuth sign-in', oauth: true, url: 'https://mcp.prisma.io/mcp', docs: 'https://www.prisma.io/docs/postgres/mcp', config: null },
  { name: 'PlanetScale', transport: 'Streamable HTTP', auth: 'OAuth sign-in', oauth: true, url: 'https://mcp.pscale.dev/mcp/planetscale', docs: 'https://planetscale.com/docs/mcp', config: null },
  { name: 'Sanity', transport: 'Streamable HTTP', auth: 'OAuth sign-in or Bearer token', oauth: true, url: 'https://mcp.sanity.io', docs: 'https://www.sanity.io/docs/mcp', config: null },
  { name: 'Upstash', transport: 'Streamable HTTP', auth: 'OAuth sign-in', oauth: true, url: 'https://mcp.upstash.com/mcp', docs: 'https://upstash.com/docs/index/mcp', config: null },
  { name: 'Asana', transport: 'Streamable HTTP', auth: 'OAuth sign-in', oauth: true, url: 'https://mcp.asana.com/v2/mcp', docs: 'https://developers.asana.com/docs/asana-mcp', config: null },
  { name: 'Trello (Atlassian)', transport: 'Streamable HTTP', auth: 'OAuth sign-in', oauth: true, url: 'https://mcp.trello.com/v1/mcp', docs: 'https://developer.atlassian.com/cloud/trello/mcp/', config: null },
  { name: 'Twilio', transport: 'Streamable HTTP', auth: 'OAuth sign-in or API key', url: 'https://mcp.twilio.com/mcp', oauth: true, docs: 'https://www.twilio.com/docs/mcp', config: null },
  { name: 'Plaid Dashboard', transport: 'Streamable HTTP', auth: 'Bearer dashboard/API token', url: 'https://api.dashboard.plaid.com/mcp/', oauth: false, docs: 'https://plaid.com/docs/mcp-dashboard/', config: null },
  { name: 'Cloudflare', transport: 'Streamable HTTP', auth: 'OAuth sign-in, or a scoped API token', oauth: true, url: 'https://mcp.cloudflare.com/mcp', docs: 'https://developers.cloudflare.com/agents/model-context-protocol/cloudflare/servers-for-cloudflare/', config: { mcpServers: { cloudflare: { url: 'https://mcp.cloudflare.com/mcp', headers: { Authorization: 'Bearer YOUR_CLOUDFLARE_API_TOKEN' } } } } },
  { name: 'Webflow', transport: 'Streamable HTTP', auth: 'Webflow OAuth sign-in', oauth: true, url: 'https://mcp.webflow.com/mcp', docs: 'https://developers.webflow.com/mcp/reference/getting-started', config: null },
  { name: 'Google Analytics', transport: 'Local stdio', auth: 'Google ADC or service-account credentials on the backend', url: '', docs: 'https://developers.google.com/analytics/devguides/MCP', config: { mcpServers: { 'google-analytics': { command: 'uvx', args: ['--from', 'analytics-mcp', 'google-analytics-mcp'], env: { GOOGLE_APPLICATION_CREDENTIALS: '/absolute/path/on/backend/credentials.json', GOOGLE_CLOUD_PROJECT: 'YOUR_PROJECT_ID' } } } } },
  { name: 'Google Notebook', transport: 'Streamable HTTP', auth: 'Google OAuth access token with the notebook scope + project ID', url: 'https://notebook.googleapis.com/mcp', docs: 'https://developers.google.com/notebook/docs/mcp', config: { mcpServers: { 'google-notebook': { url: 'https://notebook.googleapis.com/mcp', headers: { Authorization: 'Bearer YOUR_GOOGLE_NOTEBOOK_ACCESS_TOKEN', 'x-goog-user-project': 'YOUR_PROJECT_ID' } } } } },
  // Vendors that (per their docs) currently ship a local server only — config JSON,
  // run on your backend; the process capability already exists there (stdio transport).
  { name: 'Firebase', transport: 'Local stdio', auth: 'Firebase CLI login on the backend', url: '', docs: 'https://firebase.google.com/docs/ai-assistance/mcp-server', config: { mcpServers: { firebase: { command: 'npx', args: ['-y', 'firebase-tools@latest', 'mcp'], env: {} } } } },
  { name: 'Snyk', transport: 'Local stdio', auth: 'Snyk CLI login or SNYK_TOKEN on the backend', url: '', docs: 'https://docs.snyk.io/agent-security/agentic-security-with-snyk-studio/getting-started-with-snyk-studio', config: { mcpServers: { snyk: { command: 'snyk', args: ['mcp'], env: { SNYK_TOKEN: 'YOUR_SNYK_TOKEN' } } } } },
  { name: 'Convex', transport: 'Local stdio', auth: 'Convex CLI session on the backend', url: '', docs: 'https://docs.convex.dev/ai/convex-mcp-server', config: { mcpServers: { convex: { command: 'npx', args: ['-y', 'convex@latest', 'mcp', 'start'], env: {} } } } },
  { name: 'GitGuardian', transport: 'Local stdio', auth: 'GitGuardian API key (env) on the backend', url: '', docs: 'https://docs.gitguardian.com/ggmcp-docs/overview', config: { mcpServers: { gitguardian: { command: 'uvx', args: ['--from', 'git+https://github.com/GitGuardian/gg-mcp.git', 'developer-mcp-server'], env: { GITGUARDIAN_API_KEY: 'YOUR_GG_KEY' } } } } },
];

export function ConnectorsView({ conn, account, onAvatar, returnBot = '', returnThread = '' }) {
  const [connectorTab, setConnectorTab] = useState('apps');
  const [plugins, setPlugins] = useState([]);
  const [catalog, setCatalog] = useState([]);
  const [installAllowed, setInstallAllowed] = useState(false);
  const [liveStatuses, setLiveStatuses] = useState(LIVE_ENTRIES);
  const [mcps, setMcps] = useState([]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState('');            // plugin id mid-connect/disconnect
  const [q, setQ] = useState('');
  const [cfg, setCfg] = useState(null);            // plugin whose fields are being edited
  const [cfgVals, setCfgVals] = useState({});
  const [cfgBusy, setCfgBusy] = useState(false);
  const [mcpAdd, setMcpAdd] = useState(false);
  const [mcpJson, setMcpJson] = useState('');
  const [mcpBusy, setMcpBusy] = useState(false);
  const [customSource, setCustomSource] = useState('');
  const [directoryCategory, setDirectoryCategory] = useState('All');
  const [directoryLimit, setDirectoryLimit] = useState(36);
  const [registryResults, setRegistryResults] = useState([]);
  const [registryQuery, setRegistryQuery] = useState('');
  const [registryOpen, setRegistryOpen] = useState(false);
  const [authEntry, setAuthEntry] = useState(null);
  const [authHeaderName, setAuthHeaderName] = useState('Authorization');
  const [authHeaderValue, setAuthHeaderValue] = useState('');

  const refreshRef = useRef(false);
  const refresh = useCallback(async () => {
    // One refresh at a time: the public tunnel is slow and a second pass would
    // queue behind the first, making the screen look frozen.
    if (refreshRef.current) return;
    refreshRef.current = true;
    try {
      // The plugin list is the screen's primary content. Show it as soon as it
      // lands instead of waiting for the MCP/live-status calls underneath.
      try {
        const pl = await pluginsList();
        setPlugins((pl && pl.plugins) || []);
        setCatalog((pl && pl.catalog) || []);
        setInstallAllowed(!!(pl && pl.install_allowed));
        setErr('');
      } catch (e) {
        setErr(String(e.message || e));
      } finally {
        setLoading(false);
      }
      // Enrich with MCP servers and live handshake status in parallel. These
      // must never keep the connector list hidden.
      const [mcRes, liveRes] = await Promise.allSettled([
        mcpList(),
        connectorLive(undefined, '', ''),
      ]);
      if (mcRes.status === 'fulfilled') {
        setMcps(Array.isArray(mcRes.value) ? mcRes.value : []);
      }
      if (liveRes.status === 'fulfilled') {
        const live = liveRes.value;
        const entries = {};
        (live && live.entries || []).forEach((row) => { entries[row.kind + ':' + row.id] = row; });
        setLiveStatuses((previous) => ({ ...previous, ...entries }));
      }
    } finally {
      refreshRef.current = false;
    }
  }, []);

  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => { setDirectoryLimit(36); setDirectoryCategory('All'); }, [connectorTab]);
  useEffect(() => { setDirectoryLimit(36); }, [q]);

  // Back from the OAuth browser: the server deep-links zerothebot://plugins/go?pid=…
  useEffect(() => {
    const handle = (u) => {
      const url = String(u || '');
      if (url.startsWith('zerothebot://plugins')) refresh();
      if (url.startsWith('zerothebot://mcp-auth')) setTimeout(refresh, 1200);
    };
    let sub = null;
    try { sub = Linking.addEventListener('url', handle); } catch (e) { /* older RN */ }
    Linking.getInitialURL().then((u) => { if (u) handle(u); }).catch(() => {});
    return () => { try { if (sub) sub.remove(); } catch (e) { /* ignore */ } };
  }, [refresh]);

  const needle = q.trim().toLowerCase();
  // A provider can be listed as an App, Plugin and MCP. Pick one canonical
  // entry across all three buckets so the user never sees duplicate setup
  // cards. Connected adapters outrank verified ready handshakes, which outrank
  // OAuth candidates; vendor-owned sources outrank generic directory records.
  const bestDirectory = {};
  ['apps', 'plugins', 'mcp'].forEach((bucket) => {
    (ConnectorDirectory[bucket] || []).forEach((item) => {
      const live = liveEntry(bucket, item, liveStatuses);
      const provider = bucket === 'apps' && findDirectoryConnector(item, plugins);
      const status = provider && provider.connected ? 'connected' : (live && live.status);
      const bundle = Number(item.skillCount || 0) > 0;
      if (!['connected', 'ready', 'needs_auth'].includes(status) && !bundle) return;
      const source = String((live && live.source) || '');
      const score = (status === 'connected' ? 1000 : status === 'ready' ? 700 : status === 'needs_auth' ? 500 : 300)
        + (source === 'vendor-docs' ? 30 : source === 'registry' ? 20 : 0)
        + (Number(item.skillCount || 0) > 0 ? 15 : 0)
        + Number((live && live.tools) || 0);
      const key = providerKey(item.name || item.id);
      if (!key || !bestDirectory[key] || score > bestDirectory[key].score) {
        bestDirectory[key] = { bucket, id: item.id, score };
      }
    });
  });
  const directoryItems = (ConnectorDirectory[connectorTab] || []).filter((item) => {
    const live = liveEntry(connectorTab, item, liveStatuses);
    const provider = connectorTab === 'apps' && findDirectoryConnector(item, plugins);
    // The APK should show only a real, verified provider connection. Directory
    // names with no endpoint, dead endpoints, or blocked proxies stay hidden.
    const usable = !!provider || !!(live && ['ready', 'needs_auth'].includes(live.status)) || Number(item.skillCount || 0) > 0;
    const winner = bestDirectory[providerKey(item.name || item.id)];
    return usable && !!winner && winner.bucket === connectorTab && winner.id === item.id;
  });
  const directoryCategories = ['All', ...Array.from(new Set(directoryItems.map((item) => item.category).filter(Boolean)))];
  const matchedDirectory = directoryItems.filter((item) => {
    const matchesQuery = !needle || [item.name, item.description, item.publisher, item.category].some((v) => String(v || '').toLowerCase().includes(needle));
    const matchesCategory = directoryCategory === 'All' || item.category === directoryCategory;
    return matchesQuery && matchesCategory;
  });
  const visibleDirectory = matchedDirectory.slice(0, directoryLimit);
  const shown = needle
    ? plugins.filter((p) => String(p.name || '').toLowerCase().includes(needle) || String(p.description || '').toLowerCase().includes(needle))
    : plugins;
  const connected = shown.filter((p) => p.connected);
  const available = shown.filter((p) => !p.connected);

  const shownCatalog = (needle
    ? catalog.filter((p) => String(p.name || '').toLowerCase().includes(needle) || String(p.description || '').toLowerCase().includes(needle))
    : catalog).filter((p) => !p.installed);

  const openCfg = (p) => {
    const vals = {};
    (p.fields || []).forEach((f) => { vals[f.key] = f.value || ''; });
    setCfgVals(vals);
    setCfg(p);
  };

  const doConnect = async (p) => {
    if (busy) return;
    if (!p.oauth) { openCfg(p); return; }   // field-based connector: ask for keys first
    setBusy(p.id);
    try {
      const d = await pluginConnect(undefined, p.id, true, returnBot ? { bot: returnBot, thread: returnThread } : null);
      if (d && d.url) await Linking.openURL(d.url);
      else await refresh();
    } catch (e) {
      Alert.alert('Could not connect', String(e.message || e));
    } finally {
      setBusy('');
    }
  };

  const doDisconnect = async (p) => {
    if (busy) return;
    setBusy(p.id);
    try {
      await pluginDisconnect(undefined, p.id);
      await refresh();
    } catch (e) {
      Alert.alert('Could not disconnect', String(e.message || e));
    } finally {
      setBusy('');
    }
  };

  const testConnector = async (p) => {
    setBusy('test:' + p.id);
    try {
      const result = await pluginTest(undefined, p.id);
      Alert.alert(p.name || p.id, result.message || 'Connection test passed.');
      await refresh();
    } catch (e) { Alert.alert('Connection test failed', String(e.message || e)); }
    finally { setBusy(''); }
  };

  const installCatalogPlugin = (entry) => Alert.alert('Install ' + (entry.name || entry.id) + '?',
    'This installs the connector on the ZerotheBot backend. Review its publisher, source, permissions and required credentials before connecting it.',
    [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Install', onPress: async () => {
        setBusy('install:' + entry.id);
        try { await pluginInstall(undefined, entry.source || entry.sourceUrl); await refresh(); }
        catch (e) { Alert.alert('Could not install connector', String(e.message || e)); }
        finally { setBusy(''); }
      } },
    ]);

  const installCustomPlugin = () => {
    const source = customSource.trim();
    if (!source || busy) return;
    Alert.alert('Install custom connector?', 'Connector code will run on the ZerotheBot backend. Only install code from a source you trust.', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Install', onPress: async () => {
        setBusy('install:custom');
        try { await pluginInstall(undefined, source); setCustomSource(''); await refresh(); }
        catch (e) { Alert.alert('Could not install connector', String(e.message || e)); }
        finally { setBusy(''); }
      } },
    ]);
  };

  const saveCfg = async () => {
    if (cfgBusy || !cfg) return;
    setCfgBusy(true);
    try {
      await pluginConfig(undefined, cfg.id, cfgVals);
      setCfg(null);
      await refresh();
    } catch (e) {
      Alert.alert('Could not save', String(e.message || e));
    } finally {
      setCfgBusy(false);
    }
  };

  const addMcp = async () => {
    if (mcpBusy) return;
    setMcpBusy(true);
    try {
      await mcpSave(undefined, { import_json: mcpJson });
      setMcpJson('');
      setMcpAdd(false);
      await refresh();
    } catch (e) {
      Alert.alert('Could not add server', String(e.message || e));
    } finally {
      setMcpBusy(false);
    }
  };

  const connectMcpOAuth = async (provider) => {
    if (!provider || !provider.url || mcpBusy) return;
    setMcpBusy(true);
    try {
      const existing = (mcps || []).find((server) => server.url === provider.url || server.name === provider.name);
      const saved = await mcpSave(undefined, {
        ...(existing ? { id: existing.id } : {}),
        name: provider.name, transport: 'http', url: provider.url,
        auth_mode: 'oauth', enabled: true,
      });
      const serverId = saved && saved.id;
      if (!serverId) throw new Error('The server was saved, but no MCP server ID was returned.');
      const flow = await mcpAuthStart(undefined, serverId);
      if (flow && flow.auth_url) {
        await Linking.openURL(flow.auth_url);
      } else if (flow && flow.status === 'connected') {
        Alert.alert('Already connected', provider.name + ' is authorized and connected.');
      } else {
        Alert.alert('Provider sign-in', 'The MCP server is ' + String((flow && flow.status) || 'starting') + '. Check its status in MCP servers.');
      }
      await refresh();
    } catch (e) {
      Alert.alert('Could not start provider sign-in', String(e.message || e));
    } finally {
      setMcpBusy(false);
    }
  };

  // Public, credential-free MCP servers (e.g. Microsoft Learn docs): no sign-in at all.
  const connectMcpNoauth = async (provider) => {
    if (!provider || !provider.url || mcpBusy) return;
    setMcpBusy(true);
    try {
      const existing = (mcps || []).find((server) => server.url === provider.url || server.name === provider.name);
      await mcpSave(undefined, {
        ...(existing ? { id: existing.id } : {}),
        name: provider.name, transport: 'http', url: provider.url,
        auth_mode: 'none', enabled: true,
      });
      Alert.alert('Connected', provider.name + ' was added and connects without a sign-in.');
      await refresh();
    } catch (e) {
      Alert.alert('Could not connect server', String(e.message || e));
    } finally {
      setMcpBusy(false);
    }
  };

  const connectAllReady = async () => {
    setMcpBusy(true);
    try {
      const res = await connectorConnectAll(undefined, 40);
      const added = (res && res.added) || [];
      const failed = (res && res.failed) || [];
      Alert.alert('Verified connectors',
        added.length + ' connected' + (failed.length ? ', ' + failed.length + ' could not start' : '') + '.');
      await refresh();
    } catch (e) {
      Alert.alert('Could not connect verified connectors', String(e.message || e));
    } finally { setMcpBusy(false); }
  };

  const connectLiveConnector = async (entry, kind, headers = null) => {
    if (!entry || mcpBusy) return;
    const bucket = kind === 'mcp' ? 'mcps' : kind;
    setMcpBusy(true);
    try {
      const res = await connectorConnect(undefined, bucket, entry.id, headers);
      if (res && res.auth && res.auth.auth_url) {
        await Linking.openURL(res.auth.auth_url);
      } else if (res && res.auth_required) {
        Alert.alert('Sign-in needed', (entry.name || 'This connector') + ' was added. Finish its sign-in in MCP servers.');
      } else {
        const server = res && res.server;
        if (server && server.status === 'connected') {
          Alert.alert('Connected', (entry.name || 'Connector') + ' is connected and its tools are available to your Bots.');
        } else if (server && server.status === 'error') {
          Alert.alert('Connection failed', (entry.name || 'Connector') + ' was saved, but its MCP handshake failed. Check the provider credential and server status in MCP servers.');
        } else {
          Alert.alert('Connecting', (entry.name || 'Connector') + ' was saved. ZerotheBot is checking the server connection; see MCP servers for its live status.');
        }
      }
      if (headers) { setAuthEntry(null); setAuthHeaderValue(''); }
      await refresh();
      setTimeout(() => refresh(), 1500);
    } catch (e) {
      Alert.alert('Could not connect ' + (entry.name || 'connector'), String(e.message || e));
    } finally { setMcpBusy(false); }
  };

  const verifyLiveConnector = async (entry, kind) => {
    const bucket = kind === 'mcp' ? 'mcps' : kind;
    setMcpBusy(true);
    try {
      const res = await connectorVerify(undefined, bucket, entry.id);
      setLiveStatuses((previous) => ({ ...previous, [bucket + ':' + entry.id]: res }));
      const msg = res.status === 'ready' ? 'Verified: ' + (res.tools || 0) + ' tools available.'
        : res.status === 'needs_auth' ? 'This server is live and needs a sign-in to use.'
        : res.status === 'needs_credentials' ? 'This provider does not advertise redirect sign-in yet. ZerotheBot will not ask you to paste a key; use a provider endpoint that supports OAuth.'
        : 'Not usable: ' + (res.reason || res.status);
      Alert.alert(entry.name || 'Connector', msg);
    } catch (e) { Alert.alert('Verification failed', String(e.message || e)); }
    finally { setMcpBusy(false); }
  };

  const saveConnectorCredentials = () => {
    const name = String(authHeaderName || '').trim();
    const value = String(authHeaderValue || '').trim();
    if (!authEntry || !name || !value) {
      Alert.alert('Credentials required', 'Enter the authentication header and value supplied by this provider.');
      return;
    }
    connectLiveConnector(authEntry.entry, authEntry.kind, { [name]: value });
  };

  const findMcpOptions = async (entry, kind) => {
    // A proven handshake always wins: connect it directly instead of guessing.
    const live = liveEntry(kind || 'mcp', entry, liveStatuses);
    if (live && ['ready', 'needs_auth', 'needs_credentials'].includes(live.status) && live.endpoint) {
      await connectLiveConnector(entry, kind || 'mcp');
      return;
    }
    // Catalog matching can produce candidate URLs from third-party records or
    // fuzzy name matches. Only vendor-documented or vendor-verified Registry
    // endpoints are safe to launch directly. Resolve all other entries against
    // the live official MCP Registry and let the user choose a returned server.
    if (entry && entry.registry && entry.registry.endpoint && isVerifiedDirectoryMcp(entry)) {
      await connectMcpOAuth({ name: entry.name, url: entry.registry.endpoint });
      return;
    }
    setMcpBusy(true);
    setRegistryQuery(entry.name);
    try {
      const result = await mcpRegistrySearch(undefined, entry.name);
      setRegistryResults((result && result.results) || []);
      setRegistryOpen(true);
    } catch (e) { Alert.alert('MCP discovery failed', String(e.message || e)); }
    finally { setMcpBusy(false); }
  };

  const connectRegistryRemote = async (server, remote) => {
    if (!server || !remote || !remote.url || mcpBusy) return;
    if (remote.transport === 'sse') {
      setMcpBusy(true);
      try {
        await mcpSave(undefined, { name: server.name, transport: 'sse', url: remote.url, enabled: true, auth_mode: 'none' });
        setRegistryOpen(false); await refresh();
      } catch (e) { Alert.alert('Could not connect MCP server', String(e.message || e)); }
      finally { setMcpBusy(false); }
      return;
    }
    await connectMcpOAuth({ name: server.name, url: remote.url });
    setRegistryOpen(false);
  };

  const installRegistryPackage = async (server, pkg) => {
    if (!server || !pkg || mcpBusy) return;
    const envs = pkg.environment || [];
    if (envs.some((e) => e.isRequired && !e.value)) {
      Alert.alert('Provider credentials needed', 'This server requires provider credentials. Use the provider’s OAuth connector when available; otherwise its required credential fields must be configured before the server can start.');
      return;
    }
    const args = (pkg.runtime_arguments || []).map((a) => a.value).filter((v) => typeof v === 'string');
    const version = pkg.version && pkg.version !== 'latest' ? '@' + pkg.version : '';
    args.push(pkg.identifier + version);
    for (const a of pkg.package_arguments || []) if (a.default != null) args.push(String(a.default));
    Alert.alert('Install MCP server on your backend?', server.name + ' will run as a backend process so your Bots can use its tools. Install only if you trust this publisher.', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Install', onPress: async () => {
        setMcpBusy(true);
        try {
          await mcpSave(undefined, { name: server.name, transport: 'stdio', command: pkg.runtime, args, env: {}, enabled: true });
          setRegistryOpen(false); await refresh();
        } catch (e) { Alert.alert('Could not install MCP runtime', String(e.message || e)); }
        finally { setMcpBusy(false); }
      } },
    ]);
  };

  const mcpRestartOne = async (s) => {
    try { await mcpRestart(undefined, s.id); await refresh(); }
    catch (e) { Alert.alert('MCP server', String(e.message || e)); }
  };
  const mcpDeleteOne = async (s) => {
    try { await mcpDelete(undefined, s.id); await refresh(); }
    catch (e) { Alert.alert('MCP server', String(e.message || e)); }
  };

  const openDirectorySource = (entry) => {
    if (!entry || !entry.sourceUrl) return;
    Linking.openURL(entry.sourceUrl).catch((e) => Alert.alert('Could not open source', String(e.message || e)));
  };

  const directoryCard = (entry, kind) => {
    const providerPlugin = findDirectoryConnector(entry, plugins);
    const providerIsAvailable = !!providerPlugin;
    const installablePlugin = (catalog || []).find((p) => directoryKey(p.id) === directoryKey(entry.id) || directoryKey(p.name) === directoryKey(entry.name));
    const skillPackCount = Number(entry.skillCount || 0);
    const importableOpenAiSkill = kind === 'plugins' && skillPackCount > 0;
    const configuredMcp = kind === 'mcp' && (mcps || []).find((s) => String(s.name || '').toLowerCase() === String(entry.name || '').toLowerCase());
    const verifiedMcpEndpoint = isVerifiedDirectoryMcp(entry);
    const hasUnverifiedEndpoint = !!(entry.registry && entry.registry.endpoint && !verifiedMcpEndpoint);
    const live = liveEntry(kind, entry, liveStatuses);
    const liveText = liveLabel(live);
    const referenceStatus = configuredMcp ? ' · ' + configuredMcp.status
      : liveText ? ' · ' + liveText
      : providerIsAvailable ? ' · App connection available'
      : hasUnverifiedEndpoint ? ' · MCP endpoint needs verification'
      : ' · Reference listing';
    const liveReady = !!live && live.status === 'ready';
    const liveAuth = !!live && live.status === 'needs_auth';
    const liveCredentials = !!live && live.status === 'needs_credentials';
    const liveBlocked = !!live && live.status === 'blocked';
    const liveDead = !!live && live.status === 'dead';
    const liveActionLabel = liveReady ? 'Connect' : liveAuth ? 'Sign in' : liveCredentials ? 'Check OAuth' : liveBlocked ? 'Blocked' : liveDead ? 'Retry' : (verifiedMcpEndpoint ? 'Connect' : hasUnverifiedEndpoint ? 'Verify' : 'Find');
    const liveAction = () => {
      if (liveReady || liveAuth) return connectLiveConnector(entry, kind);
      if (liveCredentials) {
        // Re-verify first. The backend upgrades the entry to redirect OAuth
        // when the provider publishes RFC 9728 metadata; never force users
        // to paste a key from a catalogue card.
        return verifyLiveConnector(entry, kind);
      }
      if (liveBlocked) return Alert.alert('Blocked for your safety', 'This endpoint is not operated by ' + (entry.name || 'the publisher') + '. ZerotheBot refuses it so your data cannot be routed through a third party.');
      if (liveDead) return verifyLiveConnector(entry, kind);
      return findMcpOptions(entry, kind);
    };
    return (
      <View key={kind + ':' + entry.id} style={[W.museCard, { padding: 11 }]}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
          <View style={{ width: 36, height: 36, borderRadius: 11, backgroundColor: C.panel2, alignItems: 'center', justifyContent: 'center' }}>
            <ConnectorIcon plugin={entry} size={20} />
          </View>
          <View style={{ flex: 1, minWidth: 0 }}>
            <Text style={{ color: C.text, fontWeight: '700', fontSize: 13.5 }} numberOfLines={1}>{entry.name}</Text>
            {!!entry.description && <Text style={{ color: C.muted, fontSize: 11, marginTop: 2 }} numberOfLines={2}>{entry.description}</Text>}
            <Text style={{ color: liveBlocked ? C.bad : C.muted, fontSize: 10, marginTop: 3 }} numberOfLines={1}>{entry.publisher ? entry.publisher + ' · ' : ''}{entry.category || 'Directory'}{referenceStatus}{entry.remote ? ' · Remote' : ''}{entry.tools ? ' · ' + entry.tools + ' tools' : ''}{entry.skillCount ? ' · ' + entry.skillCount + ' skills' : ''}{entry.stars ? ' · ' + entry.stars + ' stars' : ''}{entry.archived ? ' · Archived' : ''}</Text>
          </View>
          {kind === 'mcp' && !configuredMcp ? <Pressable disabled={!!mcpBusy || liveBlocked} onPress={liveAction} style={{ backgroundColor: liveBlocked ? C.panel2 : C.primary, borderRadius: 9, paddingHorizontal: 10, paddingVertical: 7, opacity: mcpBusy ? .6 : 1 }}><Text style={{ color: liveBlocked ? C.muted : '#fff', fontWeight: '800', fontSize: 11 }}>{mcpBusy ? 'Working…' : liveActionLabel}</Text></Pressable> : null}
          {kind === 'apps' && providerPlugin && !providerPlugin.connected ? <Pressable disabled={!!busy} onPress={() => doConnect(providerPlugin)} style={{ backgroundColor: C.primary, borderRadius: 9, paddingHorizontal: 10, paddingVertical: 7 }}><Text style={{ color: '#fff', fontWeight: '800', fontSize: 11 }}>{providerPlugin.oauth ? 'Sign in' : 'Connect'}</Text></Pressable> : null}
          {kind === 'apps' && !providerPlugin ? <Pressable disabled={!!mcpBusy || liveBlocked} onPress={liveAction} style={{ backgroundColor: liveBlocked ? C.panel2 : C.primary, borderRadius: 9, paddingHorizontal: 10, paddingVertical: 7, opacity: mcpBusy ? .6 : 1 }}><Text style={{ color: liveBlocked ? C.muted : '#fff', fontWeight: '800', fontSize: 11 }}>{mcpBusy ? 'Working…' : liveActionLabel}</Text></Pressable> : null}
          {kind === 'plugins' && installablePlugin && installAllowed ? <Pressable disabled={!!busy} onPress={() => installCatalogPlugin(installablePlugin)} style={{ backgroundColor: C.primary, borderRadius: 9, paddingHorizontal: 10, paddingVertical: 7 }}><Text style={{ color: '#fff', fontWeight: '800', fontSize: 11 }}>Install</Text></Pressable> : null}
          {kind === 'plugins' && !installablePlugin ? <Pressable disabled={!!mcpBusy || liveBlocked} onPress={liveAction} style={{ backgroundColor: liveBlocked ? C.panel2 : C.primary, borderRadius: 9, paddingHorizontal: 10, paddingVertical: 7, opacity: mcpBusy ? .6 : 1 }}><Text style={{ color: liveBlocked ? C.muted : '#fff', fontWeight: '800', fontSize: 11 }}>{mcpBusy ? 'Working…' : liveActionLabel}</Text></Pressable> : null}
          {importableOpenAiSkill ? <Pressable disabled={!!busy} onPress={() => installPluginSkills(entry)} style={{ backgroundColor: C.primary, borderRadius: 9, paddingHorizontal: 10, paddingVertical: 7, opacity: busy ? .6 : 1 }}><Text style={{ color: '#fff', fontWeight: '800', fontSize: 11 }}>{busy === 'skill:' + entry.id ? 'Adding…' : 'Add ' + (skillPackCount > 1 ? skillPackCount + ' skills' : 'skill')}</Text></Pressable> : null}
          {configuredMcp ? <Text style={{ color: C.ok, fontWeight: '800', fontSize: 10 }}>Added</Text> : null}
        </View>
      </View>
    );
  };

  const importOpenAiPlugin = async (entry) => {
    if (busy) return;
    setBusy('skill:' + entry.id);
    try {
      const result = await api('/api/skills/import/openai-plugin', { method: 'POST', body: JSON.stringify({ plugin_id: entry.id }) });
      Alert.alert('Plugin skills added', (result.count || 0) + ' workflow skill(s) were imported as drafts. Review and activate them in Skills before assigning them to Bots.');
    } catch (e) { Alert.alert('Could not add plugin skills', String(e.message || e)); }
    finally { setBusy(''); }
  };

  const installPluginSkills = async (entry) => {
    if (busy) return;
    setBusy('skill:' + entry.id);
    try {
      let count = 0;
      let active = false;
      try {
        // Preferred: the server has the pack staged, so scripts and assets are
        // copied too and the skills go straight in as active.
        const res = await api('/api/plugins/' + encodeURIComponent(entry.id) + '/install-skills', { method: 'POST', body: '{}' });
        count = (res && res.installed ? res.installed.length : 0);
        active = true;
      } catch (e) {
        // Fallback: pull the published SKILL.md files over the network.
        const res = await api('/api/skills/import/openai-plugin', { method: 'POST', body: JSON.stringify({ plugin_id: entry.id }) });
        count = (res && res.count) || 0;
      }
      Alert.alert('Skills added',
        count + ' skill(s) from ' + (entry.name || entry.id) + ' are ready.'
        + (active ? ' Your Bots can use them now.' : ' They were imported as drafts — activate them in Skills to use them.'));
      await refresh();
    } catch (e) { Alert.alert('Could not add plugin skills', String(e.message || e)); }
    finally { setBusy(''); }
  };

  const pill = (label, color, onPress, disabled) => (
    <Pressable disabled={disabled} onPress={onPress}
      style={{ backgroundColor: C.panel2, borderRadius: 10, paddingHorizontal: 12, paddingVertical: 6 }}>
      <Text style={{ color, fontWeight: '800', fontSize: 12 }}>{label}</Text>
    </Pressable>
  );

  return (
    <View style={W.screen}>
      <WebTopBar title="Connectors" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <View style={{ flexDirection: 'row', marginHorizontal: 16, marginTop: 8, marginBottom: 4, padding: 3, borderRadius: 13, backgroundColor: C.panel2 }}>
        {['apps', 'plugins', 'mcp'].map((tab) => <Pressable key={tab} onPress={() => setConnectorTab(tab)} accessibilityRole="tab" accessibilityState={{ selected: connectorTab === tab }} style={{ flex: 1, alignItems: 'center', paddingVertical: 9, borderRadius: 10, backgroundColor: connectorTab === tab ? C.bg : 'transparent' }}>
          <Text style={{ color: connectorTab === tab ? C.primary : C.muted, fontSize: 13, fontWeight: '800' }}>{tab === 'apps' ? 'Apps' : tab === 'plugins' ? 'Plugins' : 'MCPs'}</Text>
        </Pressable>)}
      </View>
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          {connectorTab === 'apps' ? <DeviceBridge onMsg={(message) => Alert.alert('Device Bridge', String(message || ''))} /> : null}
          <View style={[W.card, { padding: 12, marginBottom: 14 }]}>
            <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
              <View style={{ width: 36, height: 36, borderRadius: 10, backgroundColor: C.panel2, alignItems: 'center', justifyContent: 'center' }}>
                <Icon name="search" size={16} color={C.muted} />
              </View>
              <TextInput style={{ flex: 1, color: C.text, fontSize: 14 }} placeholder={'Search ' + (connectorTab === 'mcp' ? 'MCPs' : connectorTab) + ' and connected services'}
                placeholderTextColor={C.muted} value={q} onChangeText={setQ} />
            </View>
          </View>

          {loading ? (
            <ActivityIndicator style={{ marginTop: 30 }} color={C.muted} />
          ) : (
            <View>
              {!!err && <Text style={{ color: C.bad, fontSize: 13, marginBottom: 10 }}>{err}</Text>}

              {connectorTab === 'apps' ? <>
              {!!connected.length && <Text style={W.museSection}>Connected</Text>}
              {connected.map((p) => (
                <View key={p.id} style={[W.museCard, { padding: 12 }]}>
                  <View style={{ flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
                    <View style={{ width: 36, height: 36, borderRadius: 10, backgroundColor: C.panel2, alignItems: 'center', justifyContent: 'center' }}>
                      <ConnectorIcon plugin={p} size={20} />
                    </View>
                    <View style={{ flex: 1, minWidth: 110 }}>
                      <Text style={{ color: C.text, fontWeight: '600', fontSize: 14 }} numberOfLines={1}>{p.name || p.id}</Text>
                      {!!p.description && <Text style={{ color: C.muted, fontSize: 12, marginTop: 2 }} numberOfLines={2}>{p.description}</Text>}
                    </View>
                    <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginLeft: 'auto' }}>
                      {!!(p.fields || []).length && pill('Configure', C.text, () => openCfg(p), false)}
                      {pill(busy === 'test:' + p.id ? 'Testing…' : 'Test', C.primary, () => testConnector(p), !!busy)}
                      {pill(busy === p.id ? '…' : 'Disconnect', C.bad, () => doDisconnect(p), !!busy)}
                    </View>
                  </View>
                  {p.setup_url ? <Pressable onPress={() => Linking.openURL(p.setup_url).catch((e) => Alert.alert('Could not open setup', String(e.message || e)))} style={{ marginTop: 7 }}><Text style={{ color: C.primary, fontSize: 11.5, fontWeight: '700' }}>{p.setup_label || 'Open official setup'} ↗</Text></Pressable> : null}
                </View>
              ))}

              <Text style={W.museSection}>Available</Text>
              {available.length ? available.map((p) => (
                <View key={p.id} style={[W.museCard, { padding: 12 }]}>
                  <View style={{ flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                    <View style={{ width: 36, height: 36, borderRadius: 10, backgroundColor: C.panel2, alignItems: 'center', justifyContent: 'center' }}>
                      <ConnectorIcon plugin={p} size={20} />
                    </View>
                    <View style={{ flex: 1, minWidth: 110 }}>
                      <Text style={{ color: C.text, fontWeight: '600', fontSize: 14 }} numberOfLines={1}>{p.name || p.id}</Text>
                      {!!p.description && <Text style={{ color: C.muted, fontSize: 12, marginTop: 2 }} numberOfLines={2}>{p.description}</Text>}
                    </View>
                    <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginLeft: 'auto' }}>
                      {!!(p.fields || []).length && pill('Configure', C.text, () => openCfg(p), !!busy)}
                      {p.configured ? pill(busy === 'test:' + p.id ? 'Testing…' : 'Test', C.primary, () => testConnector(p), !!busy) : null}
                      {pill(busy === p.id ? '…' : (p.oauth ? 'Sign in' : 'Connect'), C.ok, () => doConnect(p), !!busy)}
                    </View>
                  </View>
                  {p.setup_url ? <Pressable onPress={() => Linking.openURL(p.setup_url).catch((e) => Alert.alert('Could not open setup', String(e.message || e)))} style={{ marginTop: 7 }}><Text style={{ color: C.primary, fontSize: 11.5, fontWeight: '700' }}>{p.setup_label || 'Open official setup'} ↗</Text></Pressable> : null}
                </View>
              )) : (
              <Text style={{ color: C.muted, fontSize: 13, marginHorizontal: 16 }}>No other app connections yet.</Text>
              )}

              <View style={{ marginTop: 18 }}>
                <Text style={[W.museSection, { marginBottom: 3 }]}>Verified Apps · {directoryItems.length.toLocaleString()}</Text>
                <Text style={{ color: C.muted, fontSize: 11, marginBottom: 9 }}>{liveSummary('apps', liveStatuses) ? liveSummary('apps', liveStatuses) + '. ' : ''}Verified OAuth services open the publisher sign-in. API-token services save their credentials securely. Listings without a verified endpoint remain directory references.</Text>
                {visibleDirectory.map((entry) => directoryCard(entry, 'apps'))}
                {matchedDirectory.length > visibleDirectory.length ? <Pressable onPress={() => setDirectoryLimit((n) => n + 36)} style={[W.museCard, { padding: 12, alignItems: 'center' }]}><Text style={{ color: C.primary, fontWeight: '800', fontSize: 12 }}>Load more · {matchedDirectory.length - visibleDirectory.length} remaining</Text></Pressable> : null}
                {!matchedDirectory.length ? <Text style={{ color: C.muted, fontSize: 12, padding: 12 }}>No app listings match this search.</Text> : null}
              </View>

              </> : connectorTab === 'plugins' ? <>
              {!!shownCatalog.length && <Text style={[W.museSection, { marginTop: 18 }]}>Discover Plugins</Text>}
              {shownCatalog.map((entry) => (
                <View key={entry.id} style={[W.museCard, { padding: 12 }]}>
                  <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
                    <View style={{ width: 36, height: 36, borderRadius: 10, backgroundColor: C.panel2, alignItems: 'center', justifyContent: 'center' }}><ConnectorIcon plugin={entry} size={20} /></View>
                    <View style={{ flex: 1, minWidth: 0 }}>
                      <Text style={{ color: C.text, fontWeight: '700', fontSize: 14 }} numberOfLines={1}>{entry.name || entry.id}</Text>
                      {!!entry.description && <Text style={{ color: C.muted, fontSize: 11.5, marginTop: 2 }} numberOfLines={2}>{entry.description}</Text>}
                      {!!entry.publisher && <Text style={{ color: C.muted, fontSize: 10.5, marginTop: 2 }} numberOfLines={1}>Publisher: {entry.publisher}</Text>}
                    </View>
                    {pill(busy === 'install:' + entry.id ? '…' : (installAllowed ? 'Install' : 'Unavailable'), C.primary, () => installCatalogPlugin(entry), !!busy || !installAllowed)}
                  </View>
                </View>
              ))}
              {installAllowed && <View style={[W.museCard, { padding: 12, marginTop: 8 }]}>
                <Text style={{ color: C.text, fontWeight: '800', fontSize: 14 }}>Install custom connector</Text>
                <Text style={{ color: C.muted, fontSize: 11.5, marginTop: 3 }}>Use a trusted plugin repository URL or server path containing a plugin manifest.</Text>
                <TextInput value={customSource} onChangeText={setCustomSource} placeholder="https://… or server path" placeholderTextColor={C.muted} autoCapitalize="none" autoCorrect={false} style={{ borderWidth: 1, borderColor: C.line, borderRadius: 10, padding: 10, color: C.text, marginTop: 8 }} />
                <Pressable disabled={!customSource.trim() || !!busy} onPress={installCustomPlugin} style={{ backgroundColor: C.solid, borderRadius: 10, padding: 9, alignItems: 'center', marginTop: 8, opacity: !customSource.trim() || !!busy ? .5 : 1 }}><Text style={{ color: C.onSolid, fontWeight: '800' }}>{busy === 'install:custom' ? 'Installing…' : 'Install custom connector'}</Text></Pressable>
              </View>}
              <View style={{ marginTop: 18 }}>
                <Text style={[W.museSection, { marginBottom: 3 }]}>Verified Plugins · {directoryItems.length.toLocaleString()}</Text>
                <Text style={{ color: C.muted, fontSize: 11, marginBottom: 9 }}>{liveSummary('plugins', liveStatuses) ? liveSummary('plugins', liveStatuses) + '. ' : ''}Skill-pack plugins import their published workflows; MCP-backed plugins connect to a verified publisher endpoint. Listings without a verified integration remain references.</Text>
                <ScrollView keyboardShouldPersistTaps="handled" horizontal showsHorizontalScrollIndicator={false} style={{ marginBottom: 8 }}>
                  {directoryCategories.map((category) => <Pressable key={category} onPress={() => { setDirectoryCategory(category); setDirectoryLimit(36); }} style={{ backgroundColor: directoryCategory === category ? C.primary : C.panel2, borderRadius: 999, paddingHorizontal: 11, paddingVertical: 7, marginRight: 6 }}><Text style={{ color: directoryCategory === category ? '#fff' : C.text, fontWeight: '700', fontSize: 10.5 }}>{category}</Text></Pressable>)}
                </ScrollView>
                {visibleDirectory.map((entry) => directoryCard(entry, 'plugins'))}
                {matchedDirectory.length > visibleDirectory.length ? <Pressable onPress={() => setDirectoryLimit((n) => n + 36)} style={[W.museCard, { padding: 12, alignItems: 'center' }]}><Text style={{ color: C.primary, fontWeight: '800', fontSize: 12 }}>Load more · {matchedDirectory.length - visibleDirectory.length} remaining</Text></Pressable> : null}
                {!matchedDirectory.length ? <Text style={{ color: C.muted, fontSize: 12, padding: 12 }}>No plugin listings match this search.</Text> : null}
              </View>
              </> : <>
              <Text style={[W.museSection, { marginTop: 18 }]}>MCP servers</Text>
              <View style={[W.museCard, { padding: 13, marginBottom: 10 }]}>
                <Text style={{ color: C.text, fontWeight: '800', fontSize: 14 }}>Connect a service from your MCP reference</Text>
                <Text style={{ color: C.muted, fontSize: 12, lineHeight: 17, marginTop: 4 }}>Use a provider sign-in flow when offered, or paste the provider’s documented MCP configuration. OAuth tokens and secret headers are stored in the encrypted credential vault and are never returned to the app.</Text>
                {MCP_STARTERS.map((starter) => (
                  <View key={starter.name} style={{ borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: C.line, paddingTop: 9, marginTop: 9 }}>
                    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
                      <Text style={{ color: C.text, fontWeight: '700', flex: 1 }}>{starter.name}</Text>
                      <Text style={{ color: C.muted, fontSize: 10.5 }}>{starter.transport}</Text>
                    </View>
                    <Text style={{ color: C.muted, fontSize: 11.5, marginTop: 3 }}>{starter.auth}</Text>
                    <View style={{ flexDirection: 'row', gap: 8, marginTop: 7 }}>
                      {starter.oauth || starter.noauth ? <Pressable disabled={mcpBusy} onPress={() => (starter.noauth ? connectMcpNoauth(starter) : connectMcpOAuth(starter))} style={{ backgroundColor: C.primary, borderRadius: 9, paddingHorizontal: 10, paddingVertical: 6, opacity: mcpBusy ? .55 : 1 }}><Text style={{ color: '#fff', fontWeight: '800', fontSize: 11.5 }}>{mcpBusy ? 'Starting…' : starter.noauth ? 'Connect' : 'Connect with OAuth'}</Text></Pressable> : null}
                      <Pressable onPress={() => Linking.openURL(starter.docs)} style={{ backgroundColor: C.panel2, borderRadius: 9, paddingHorizontal: 10, paddingVertical: 6 }}><Text style={{ color: C.text, fontWeight: '700', fontSize: 11.5 }}>Official setup docs</Text></Pressable>
                      {starter.config ? <Pressable onPress={() => { setMcpJson(JSON.stringify(starter.config, null, 2)); setMcpAdd(true); }} style={{ backgroundColor: C.primarySoft, borderRadius: 9, paddingHorizontal: 10, paddingVertical: 6 }}><Text style={{ color: C.primary, fontWeight: '800', fontSize: 11.5 }}>Use config</Text></Pressable> : null}
                    </View>
                  </View>
                ))}
              </View>
              {mcps.map((s) => (
                <View key={s.id} style={[W.museCard, { padding: 12 }]}>
                  <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
                    <View style={{ width: 10, height: 10, borderRadius: 5, backgroundColor: mcpDot(s.status) }} />
                    <View style={{ flex: 1 }}>
                      <Text style={{ color: C.text, fontWeight: '600', fontSize: 14 }} numberOfLines={1}>{s.name}</Text>
                      <Text style={{ color: C.muted, fontSize: 12, marginTop: 2 }} numberOfLines={1}>
                        {s.transport} · {s.status}{s.tool_count ? ' · ' + s.tool_count + ' tools' : ''}{s.error ? ' · ' + s.error : ''}
                      </Text>
                    </View>
                    <View style={{ flexDirection: 'row', gap: 8 }}>
                      {s.auth_mode === 'oauth' ? pill(s.status === 'connected' ? 'Reconnect' : 'Sign in', C.primary, () => connectMcpOAuth(s), !!mcpBusy) : null}
                      {pill('Restart', C.text, () => mcpRestartOne(s), false)}
                      {pill('Delete', C.bad, () => mcpDeleteOne(s), false)}
                    </View>
                  </View>
                </View>
              ))}
              <Pressable onPress={() => setMcpAdd(true)} style={[W.museCard, { padding: 14, alignItems: 'center' }]}>
                <Text style={{ color: C.text, fontWeight: '800', fontSize: 13 }}>+ Add MCP server</Text>
              </Pressable>
              {liveCountsFor('mcps', liveStatuses).ready > 0 ? (
                <Pressable disabled={!!mcpBusy} onPress={connectAllReady} style={[W.museCard, { padding: 14, alignItems: 'center', backgroundColor: C.primary, opacity: mcpBusy ? .6 : 1 }]}>
                  <Text style={{ color: '#fff', fontWeight: '800', fontSize: 13 }}>{mcpBusy ? 'Connecting…' : 'Connect all ' + liveCountsFor('mcps', liveStatuses).ready + ' verified'}</Text>
                </Pressable>
              ) : null}
              <View style={{ marginTop: 18 }}>
                <Text style={[W.museSection, { marginBottom: 3 }]}>Verified MCPs · {directoryItems.length.toLocaleString()}</Text>
                <Text style={{ color: C.muted, fontSize: 11, marginBottom: 9 }}>{liveSummary('mcp', liveStatuses) ? liveSummary('mcp', liveStatuses) + '. ' : ''}Listings with a verified endpoint can connect. OAuth servers open sign-in; token servers accept a securely stored credential. Other listings need a verified endpoint or adapter before they can be used.</Text>
                <ScrollView keyboardShouldPersistTaps="handled" horizontal showsHorizontalScrollIndicator={false} style={{ marginBottom: 8 }}>
                  {directoryCategories.map((category) => <Pressable key={category} onPress={() => { setDirectoryCategory(category); setDirectoryLimit(36); }} style={{ backgroundColor: directoryCategory === category ? C.primary : C.panel2, borderRadius: 999, paddingHorizontal: 11, paddingVertical: 7, marginRight: 6 }}><Text style={{ color: directoryCategory === category ? '#fff' : C.text, fontWeight: '700', fontSize: 10.5 }}>{category}</Text></Pressable>)}
                </ScrollView>
                {visibleDirectory.map((entry) => directoryCard(entry, 'mcp'))}
                {matchedDirectory.length > visibleDirectory.length ? <Pressable onPress={() => setDirectoryLimit((n) => n + 36)} style={[W.museCard, { padding: 12, alignItems: 'center' }]}><Text style={{ color: C.primary, fontWeight: '800', fontSize: 12 }}>Load more · {matchedDirectory.length - visibleDirectory.length} remaining</Text></Pressable> : null}
                {!matchedDirectory.length ? <Text style={{ color: C.muted, fontSize: 12, padding: 12 }}>No MCP listings match this search.</Text> : null}
              </View>
              </>}
            </View>
          )}
        </View>
      </ScrollView>

      <Modal visible={!!authEntry} transparent animationType="fade" onRequestClose={() => setAuthEntry(null)}>
        <View style={{ flex: 1, backgroundColor: 'rgba(0,0,0,0.4)', alignItems: 'center', justifyContent: 'center', padding: 22 }}>
          <View style={{ backgroundColor: C.bg, borderRadius: 18, padding: 18, width: '100%', maxWidth: 460 }}>
            <Text style={{ color: C.text, fontWeight: '800', fontSize: 17 }}>{authEntry?.entry?.name || 'Connector'} access</Text>
            <Text style={{ color: C.muted, fontSize: 12, lineHeight: 18, marginTop: 6 }}>This verified endpoint requires an API credential. ZerotheBot stores the value in its encrypted secret vault and sends it only to this connector’s verified endpoint.</Text>
            <Text style={{ color: C.muted, fontSize: 12, marginTop: 14, marginBottom: 5 }}>Header name</Text>
            <TextInput value={authHeaderName} onChangeText={setAuthHeaderName} autoCapitalize="none" autoCorrect={false} style={{ borderWidth: 1, borderColor: C.line, borderRadius: 10, paddingHorizontal: 11, paddingVertical: 9, color: C.text }} placeholder="Authorization or X-API-Key" placeholderTextColor={C.muted} />
            <Text style={{ color: C.muted, fontSize: 12, marginTop: 11, marginBottom: 5 }}>Credential value</Text>
            <TextInput value={authHeaderValue} onChangeText={setAuthHeaderValue} secureTextEntry autoCapitalize="none" autoCorrect={false} style={{ borderWidth: 1, borderColor: C.line, borderRadius: 10, paddingHorizontal: 11, paddingVertical: 9, color: C.text }} placeholder="Bearer token or API key" placeholderTextColor={C.muted} />
            <View style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 9, marginTop: 16 }}>
              <Pressable onPress={() => setAuthEntry(null)} style={{ backgroundColor: C.panel2, borderRadius: 10, paddingHorizontal: 14, paddingVertical: 9 }}><Text style={{ color: C.text, fontWeight: '700' }}>Cancel</Text></Pressable>
              <Pressable disabled={mcpBusy} onPress={saveConnectorCredentials} style={{ backgroundColor: C.primary, borderRadius: 10, paddingHorizontal: 14, paddingVertical: 9, opacity: mcpBusy ? .6 : 1 }}><Text style={{ color: '#fff', fontWeight: '800' }}>{mcpBusy ? 'Connecting…' : 'Save and connect'}</Text></Pressable>
            </View>
          </View>
        </View>
      </Modal>

      {/* connector fields: API keys, regions, custom OAuth clients */}
      <Modal visible={!!cfg} transparent animationType="fade" onRequestClose={() => setCfg(null)}>
        <View style={{ flex: 1, backgroundColor: 'rgba(0,0,0,0.35)', alignItems: 'center', justifyContent: 'center', padding: 24 }}>
          <View style={{ backgroundColor: C.bg, borderRadius: 18, padding: 18, width: '100%' }}>
            <Text style={{ color: C.text, fontWeight: '800', fontSize: 16 }}>{cfg ? cfg.name : ''} settings</Text>
            {((cfg && cfg.fields) || []).map((f) => (
              <View key={f.key} style={{ marginTop: 12 }}>
                <Text style={{ color: C.muted, fontSize: 12, marginBottom: 4 }}>{f.label || f.key}{f.required ? ' *' : ''}</Text>
                <TextInput
                  style={{ borderWidth: 1, borderColor: C.line, borderRadius: 10, paddingHorizontal: 10, paddingVertical: 8, color: C.text, fontSize: 14 }}
                  placeholder={f.placeholder || ''} placeholderTextColor={C.muted}
                  value={cfgVals[f.key] || ''} secureTextEntry={!!f.secret}
                  autoCapitalize="none" autoCorrect={false}
                  onChangeText={(v) => setCfgVals((prev) => ({ ...prev, [f.key]: v }))}
                />
              </View>
            ))}
            <View style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10, marginTop: 16 }}>
              <Pressable onPress={() => setCfg(null)} style={{ backgroundColor: C.panel2, borderRadius: 10, paddingHorizontal: 14, paddingVertical: 8 }}>
                <Text style={{ color: C.text, fontWeight: '700', fontSize: 13 }}>Cancel</Text>
              </Pressable>
              <Pressable disabled={cfgBusy} onPress={saveCfg} style={{ backgroundColor: C.solid, borderRadius: 10, paddingHorizontal: 14, paddingVertical: 8 }}>
                <Text style={{ color: C.onSolid, fontWeight: '700', fontSize: 13 }}>{cfgBusy ? 'Saving…' : 'Save'}</Text>
              </Pressable>
            </View>
          </View>
        </View>
      </Modal>

      {/* add an MCP server by pasting the standard config JSON */}
      <Modal visible={mcpAdd} transparent animationType="fade" onRequestClose={() => setMcpAdd(false)}>
        <View style={{ flex: 1, backgroundColor: 'rgba(0,0,0,0.35)', alignItems: 'center', justifyContent: 'center', padding: 24 }}>
          <View style={{ backgroundColor: C.bg, borderRadius: 18, padding: 18, width: '100%' }}>
            <Text style={{ color: C.text, fontWeight: '800', fontSize: 16 }}>Add MCP server</Text>
            <Text style={{ color: C.muted, fontSize: 12, marginTop: 4, lineHeight: 17 }}>Paste standard mcpServers JSON for Streamable HTTP, SSE or local stdio servers. For a custom remote OAuth MCP, add "auth_mode": "oauth" to its server entry, save it, then use Sign in on its card. Secret headers and environment values are encrypted at rest and masked after saving.</Text>
            <TextInput
              style={{ borderWidth: 1, borderColor: C.line, borderRadius: 10, paddingHorizontal: 10, paddingVertical: 8, color: C.text, fontSize: 13, marginTop: 12, minHeight: 110, textAlignVertical: 'top' }}
              placeholder="mcpServers JSON" placeholderTextColor={C.muted} value={mcpJson}
              multiline autoCapitalize="none" autoCorrect={false}
              onChangeText={setMcpJson}
            />
            <View style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 10, marginTop: 16 }}>
              <Pressable onPress={() => setMcpAdd(false)} style={{ backgroundColor: C.panel2, borderRadius: 10, paddingHorizontal: 14, paddingVertical: 8 }}>
                <Text style={{ color: C.text, fontWeight: '700', fontSize: 13 }}>Cancel</Text>
              </Pressable>
              <Pressable disabled={mcpBusy || !mcpJson.trim()} onPress={addMcp} style={{ backgroundColor: C.solid, borderRadius: 10, paddingHorizontal: 14, paddingVertical: 8 }}>
                <Text style={{ color: C.onSolid, fontWeight: '700', fontSize: 13 }}>{mcpBusy ? 'Adding…' : 'Add'}</Text>
              </Pressable>
            </View>
          </View>
        </View>
      </Modal>
      <Modal visible={registryOpen} transparent animationType="fade" onRequestClose={() => setRegistryOpen(false)}>
        <View style={{ flex: 1, backgroundColor: 'rgba(0,0,0,0.4)', justifyContent: 'center', padding: 18 }}>
          <View style={{ maxHeight: '82%', backgroundColor: C.bg, borderRadius: 18, padding: 16 }}>
            <Text style={{ color: C.text, fontWeight: '900', fontSize: 17 }}>Connect {registryQuery}</Text>
            <Text style={{ color: C.muted, fontSize: 11.5, marginTop: 4, marginBottom: 10 }}>Choose a compatible server from the MCP Registry. OAuth opens the provider sign-in; local packages are installed on your backend only after confirmation.</Text>
            <ScrollView keyboardShouldPersistTaps="handled">
              {registryResults.map((server, i) => <View key={server.registry_name || String(i)} style={[W.museCard, { padding: 11, marginBottom: 8 }]}>
                <Text style={{ color: C.text, fontWeight: '800', fontSize: 13 }}>{server.name}</Text>
                <Text style={{ color: C.muted, fontSize: 10.5, marginTop: 2 }}>{server.registry_name}{server.version ? ' · v' + server.version : ''}</Text>
                {!!server.description && <Text style={{ color: C.muted, fontSize: 11.5, marginTop: 5 }} numberOfLines={3}>{server.description}</Text>}
                {(server.remotes || []).map((remote, j) => <Pressable key={'r' + j} disabled={!!mcpBusy} onPress={() => connectRegistryRemote(server, remote)} style={{ backgroundColor: C.primary, borderRadius: 9, padding: 8, alignItems: 'center', marginTop: 7 }}><Text style={{ color: '#fff', fontWeight: '800', fontSize: 11.5 }}>{mcpBusy ? 'Connecting…' : 'Connect · ' + remote.transport}</Text></Pressable>)}
                {(server.packages || []).map((pkg, j) => {
                  const needsSetup = (pkg.environment || []).some((e) => e.isRequired && !e.value) || (pkg.package_arguments || []).some((a) => a.isRequired && a.default == null);
                  return <Pressable key={'p' + j} disabled={!!mcpBusy || needsSetup} onPress={() => installRegistryPackage(server, pkg)} style={{ backgroundColor: needsSetup ? C.panel2 : C.primary, borderRadius: 9, padding: 8, alignItems: 'center', marginTop: 7, opacity: needsSetup ? .65 : 1 }}><Text style={{ color: needsSetup ? C.muted : '#fff', fontWeight: '800', fontSize: 11.5 }}>{needsSetup ? 'Credentials or setup required' : 'Install · ' + pkg.registry_type}</Text></Pressable>;
                })}
              </View>)}
              {!registryResults.length ? <Text style={{ color: C.muted, padding: 16, textAlign: 'center' }}>No compatible registry entries found for this name.</Text> : null}
            </ScrollView>
            <Pressable onPress={() => setRegistryOpen(false)} style={{ backgroundColor: C.panel2, borderRadius: 10, padding: 10, alignItems: 'center', marginTop: 8 }}><Text style={{ color: C.text, fontWeight: '800' }}>Close</Text></Pressable>
          </View>
        </View>
      </Modal>
    </View>
  );
}

// ---------------------------------------------------------------- muse: ideas (real, state-driven)
// Suggestions computed from the account's actual state — no invented emails,
// purchases or health data. Each idea is an action the app can really do.
export function IdeasView({ conn, account, onAvatar }) {
  const [plugins, setPlugins] = useState([]);
  const [bots, setBots] = useState([]);
  const [mcps, setMcps] = useState([]);
  useEffect(() => { (async () => {
    try { const d = await pluginsList(); setPlugins((d && d.plugins) || []); } catch (e) { /* ignore */ }
    try { const d = await api('/api/bots'); setBots(Array.isArray(d) ? d : (d.bots || [])); } catch (e) { /* ignore */ }
    try { setMcps(await mcpList()); } catch (e) { /* ignore */ }
  })(); }, []);
  const ideas = [];
  const gmail = plugins.find((p) => p.id === 'gmail');
  if (gmail && !gmail.connected) ideas.push({ icon: 'mail', title: 'Connect Gmail', sub: 'Link your inbox so Bots can draft follow-ups, summarize threads and turn emails into approvals.' });
  if (!(bots || []).length) ideas.push({ icon: 'robot', title: 'Create your first Bot', sub: 'Give it a job in plain language — it will ask for the tools it needs and check in before acting.' });
  if (!(mcps || []).length) ideas.push({ icon: 'plug', title: 'Add an MCP server', sub: 'MCP servers hand your Bots extra tools. Paste a config in Connectors and the tools appear for every Bot you grant.' });
  const unconnected = plugins.filter((p) => !p.connected && p.id !== 'gmail').slice(0, 3);
  for (const p of unconnected) ideas.push({ plugin: p, icon: null, title: 'Connect ' + (p.name || p.id), sub: String(p.description || 'Available in Connectors.') });
  if (!ideas.length) ideas.push({ icon: 'check', title: 'You are all set up', sub: 'Connectors, Bots and tools look good. New ideas appear here as your account grows.' });
  return (
    <View style={W.screen}>
      <WebTopBar title="Ideas" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          <Text style={W.museSection}>Setup ideas</Text>
          {ideas.map((idea, i) => (
            <Pressable key={i} onPress={onAvatar} style={[W.museCard, { flexDirection: 'row', gap: 10, padding: 12 }]}>
              <View style={{ width: 40, height: 40, borderRadius: 10, backgroundColor: C.panel2, alignItems: 'center', justifyContent: 'center' }}>
                {idea.plugin ? <ConnectorIcon plugin={idea.plugin} size={21} /> : <Icon name={idea.icon} size={18} color={C.primary} />}
              </View>
              <View style={{ flex: 1, minWidth: 0 }}>
                <Text style={W.museTitle}>{idea.title}</Text>
                <Text style={W.museSub}>{idea.sub}</Text>
              </View>
              <Text style={{ color: C.muted, fontSize: 11 }}>▸</Text>
            </Pressable>
          ))}
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- muse: goals (real)
// A goal is a mission a Bot works toward on a cadence: it checks the real
// state, does the next step, posts a one-line progress note, and marks the
// goal done when it is achieved.
export function GoalsView({ conn, account, onAvatar, onOpenThread }) {
  const [goals, setGoals] = useState(null);
  const [bots, setBots] = useState([]);
  const [followups, setFollowups] = useState([]);
  const [form, setForm] = useState(null);        // {bot_id, title, target, cadence}
  const [busy, setBusy] = useState('');
  const [goalFilter, setGoalFilter] = useState('active');
  const [goalActivity, setGoalActivity] = useState({});
  const load = useCallback(async () => {
    try { const d = await api('/api/goals'); setGoals(Array.isArray(d) ? d : (d.goals || [])); } catch (e) { setGoals([]); }
    try { const d = await api('/api/bots'); const list = Array.isArray(d) ? d : (d.bots || []); setBots(list); const f = await api('/api/followups').catch(() => []); setFollowups(Array.isArray(f) ? f : (f.followups || [])); } catch (e) { /* ignore */ }
  }, []);
  useEffect(() => { load(); }, [load]);
  const act = async (gid, fn) => {
    setBusy(gid);
    try { await fn(); await load(); } catch (e) { Alert.alert('Could not update goal', String(e.message || e)); }
    setBusy('');
  };
  const create = async () => {
    if (!form || !form.bot_id || !String(form.title || '').trim()) return;
    setBusy('new');
    try {
      await api(form.id ? '/api/goals/' + encodeURIComponent(form.id) : '/api/goals', { method: form.id ? 'PUT' : 'POST', body: JSON.stringify({
        bot_id: form.bot_id, title: form.title, target: form.target || '', cadence_minutes: form.cadence || 360,
      }) });
      setForm(null);
      await load();
    } catch (e) { Alert.alert('Could not create goal', String(e.message || e)); }
    setBusy('');
  };
  const toggleActivity = async (g) => {
    if (goalActivity[g.id]) { setGoalActivity((v) => ({ ...v, [g.id]: null })); return; }
    setGoalActivity((v) => ({ ...v, [g.id]: { loading: true } }));
    try { const d = await api('/api/goals/' + encodeURIComponent(g.id) + '/activity?limit=60'); setGoalActivity((v) => ({ ...v, [g.id]: d })); }
    catch (e) { setGoalActivity((v) => ({ ...v, [g.id]: { error: String(e.message || e), events: [] } })); }
  };
  const chip = (st) => st === 'active' ? ['target', C.ok] : st === 'paused' ? ['pause', C.muted] : st === 'done' ? ['check', C.ok] : ['info', C.bad];
  const CADENCES = [['60', 'Every hour'], ['360', 'Every 6 hours'], ['1440', 'Every day'], ['10080', 'Every week']];
  const shownGoals = (goals || []).filter((g) => goalFilter === 'all' || (goalFilter === 'completed' ? ['done', 'completed'].includes(g.status) : goalFilter === 'failed' ? ['failed', 'error'].includes(g.status) : g.status === goalFilter));
  return (
    <View style={W.screen}>
      <WebTopBar title="Goals" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          {!form ? (
            <Pressable onPress={() => setForm({ bot_id: (bots[0] || {}).id || '', title: '', target: '', cadence: 360 })}
              style={[W.museCard, { flexDirection: 'row', alignItems: 'center', gap: 10, padding: 14 }]}
              disabled={!bots.length}>
              <Icon name="target" size={22} color={C.primary} />
              <View style={{ flex: 1 }}>
                <Text style={{ color: C.text, fontWeight: '800', fontSize: 14 }}>New goal</Text>
                <Text style={W.museSub}>{bots.length ? 'Give a Bot an outcome to work toward on its own schedule.' : 'Create a Bot first — goals need a Bot to do the work.'}</Text>
              </View>
              <Text style={{ color: C.muted, fontSize: 12 }}>＋</Text>
            </Pressable>
          ) : (
            <View style={[W.museCard, { padding: 14, gap: 8 }]}>
              <Text style={{ color: C.text, fontWeight: '800', fontSize: 14 }}>{form.id ? 'Edit goal' : 'New goal'}</Text>
              <View style={{ flexDirection: 'row', gap: 8 }}>
                <ScrollView keyboardShouldPersistTaps="handled" horizontal showsHorizontalScrollIndicator={false} style={{ flexGrow: 0 }}>
                  {bots.map((b) => (
                    <Pressable key={b.id} onPress={() => setForm((f) => ({ ...f, bot_id: b.id }))}
                      style={{ flexDirection: 'row', alignItems: 'center', gap: 4, paddingHorizontal: 10, paddingVertical: 6, borderRadius: 999, marginRight: 6, backgroundColor: form.bot_id === b.id ? C.solid : C.panel2 }}>
                      <Text style={{ fontSize: 13 }}>{b.emoji || '🤖'}</Text>
                      <Text style={{ color: form.bot_id === b.id ? C.onSolid : C.text, fontSize: 12, fontWeight: '700' }}>{b.name}</Text>
                    </Pressable>
                  ))}
                </ScrollView>
              </View>
              <TextInput style={W.input} value={form.title} onChangeText={(t) => setForm((f) => ({ ...f, title: t }))}
                placeholder="Goal, e.g. Get my passport renewed" placeholderTextColor={C.muted} />
              <TextInput style={[W.input, { minHeight: 60, textAlignVertical: 'top' }]} value={form.target} onChangeText={(t) => setForm((f) => ({ ...f, target: t }))}
                multiline placeholder="Done when… (optional, e.g. the appointment is booked and confirmed)" placeholderTextColor={C.muted} />
              <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 6 }}>
                {CADENCES.map(([v, lbl]) => (
                  <Pressable key={v} onPress={() => setForm((f) => ({ ...f, cadence: parseInt(v, 10) }))}
                    style={{ paddingHorizontal: 10, paddingVertical: 6, borderRadius: 999, backgroundColor: form.cadence === parseInt(v, 10) ? C.solid : C.panel2 }}>
                    <Text style={{ color: form.cadence === parseInt(v, 10) ? C.onSolid : C.text, fontSize: 12, fontWeight: '700' }}>{lbl}</Text>
                  </Pressable>
                ))}
              </View>
              <View style={{ flexDirection: 'row', gap: 8 }}>
                <Pressable onPress={create} disabled={busy === 'new'} style={[W.wideBlack, { flex: 1, opacity: busy === 'new' ? 0.5 : 1 }]}>
                  <Text style={{ color: '#fff', fontWeight: '800', textAlign: 'center' }}>{busy === 'new' ? 'Saving…' : form.id ? 'Save changes' : 'Start the goal'}</Text>
                </Pressable>
                <Pressable onPress={() => setForm(null)} style={[W.museCard, { paddingHorizontal: 16, justifyContent: 'center' }]}>
                  <Text style={{ color: C.muted, fontWeight: '700' }}>Cancel</Text>
                </Pressable>
              </View>
            </View>
          )}
          {Array.isArray(goals) && <View style={[W.museCard, { padding: 13, marginTop: 10, marginBottom: 12, backgroundColor: C.primarySoft }]}><Text style={{ color: C.text, fontSize: 15, fontWeight: '800' }}>{goals.filter((g) => g.status === 'active').length} active goals</Text><Text style={[W.museSub, { marginTop: 3 }]}>{goals.filter((g) => ['done', 'completed'].includes(g.status)).length} completed · {goals.filter((g) => g.status === 'paused').length} paused</Text></View>}
          <Text style={W.museSection}>Scheduled follow-ups</Text>
          {!followups.length ? <Text style={[W.museSub,{marginBottom:10}]}>No follow-ups are scheduled for your agents.</Text> : followups.map((f) => <View key={f.id} style={[W.museCard,{padding:11,marginBottom:7,flexDirection:'row',alignItems:'center',gap:9}]}><View style={{flex:1}}><Text style={{color:C.text,fontWeight:'800'}}>{f.note || 'Agent follow-up'}</Text><Text style={W.museSub}>{(bots.find((b)=>b.id===f.bot_id)||{}).name || 'Agent'} · due {f.due_at ? new Date(Number(f.due_at)*1000).toLocaleString() : 'time unavailable'}</Text></View>{f.thread_id && onOpenThread ? <Pressable onPress={()=>onOpenThread(f.thread_id,'Follow-up',f.bot_id)} style={W.tlChip}><Text style={W.tlChipT}>Open</Text></Pressable> : null}<Pressable onPress={()=>act(f.id,()=>api('/api/followups/'+encodeURIComponent(f.id),{method:'DELETE'}))} style={W.tlChip}><Text style={[W.tlChipT,{color:C.bad}]}>Cancel</Text></Pressable></View>)}
          <ScrollView keyboardShouldPersistTaps="handled" horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 7, paddingVertical: 8 }}>
            {['active', 'completed', 'paused', 'failed', 'all'].map((f) => <Pressable key={f} onPress={() => setGoalFilter(f)} style={[W.tlChip, goalFilter === f && { backgroundColor: C.solid }]}><Text style={[W.tlChipT, goalFilter === f && { color: C.onSolid }]}>{f[0].toUpperCase() + f.slice(1)}</Text></Pressable>)}
          </ScrollView>
          <Text style={W.museSection}>Your goals</Text>
          {goals === null ? <Text style={W.museSub}>Loading…</Text> : !goals.length ? (
            <Text style={W.museSub}>No goals yet. A goal turns a Bot into a long-running mission: it works, reports progress, and tells you when it is done.</Text>
          ) : shownGoals.length === 0 ? <Text style={W.museSub}>No goals in this group yet.</Text> : shownGoals.map((g) => {
            const [icon, col] = chip(g.status);
            return (
              <View key={g.id} style={[W.museCard, { padding: 12, gap: 4 }]}>
                <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
                  <Text style={{ fontSize: 16 }}>{g.bot_emoji || '🤖'}</Text>
                  <Text style={{ color: C.text, fontWeight: '800', fontSize: 14, flex: 1 }} numberOfLines={1}>{g.title}</Text>
                  <View style={{ width: 18, height: 18 }}><Icon name={icon} size={16} color={col} /></View>
                  <Text style={{ color: col, fontSize: 11, fontWeight: '800' }}>{g.status}</Text>
                </View>
                <Text style={W.museSub}>{g.bot_name || 'Bot'} · checks every {g.cadence_minutes >= 1440 ? Math.round(g.cadence_minutes / 1440) + ' day(s)' : g.cadence_minutes >= 60 ? Math.round(g.cadence_minutes / 60) + ' hour(s)' : g.cadence_minutes + ' min'}</Text>
                {g.next_run_at && g.status === 'active' ? <Text style={W.museSub}>Next check · {new Date(Number(g.next_run_at) * 1000).toLocaleString()}</Text> : null}
                {g.last_report_at ? <Text style={W.museSub}>Last progress · {new Date(Number(g.last_report_at) * 1000).toLocaleString()}</Text> : null}
                {!!g.progress && (
                  <View style={{ backgroundColor: C.panel2, borderRadius: 10, padding: 8, marginTop: 2 }}>
                    <Text style={{ color: C.text, fontSize: 12 }} numberOfLines={3}>{g.progress}</Text>
                  </View>
                )}
                <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginTop: 4 }}>
                  <Pressable onPress={() => setForm({ id: g.id, bot_id: g.bot_id, title: g.title || '', target: g.target || '', cadence: Number(g.cadence_minutes || 360) })} style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 12 }]}><Text style={{ color: C.text, fontWeight: '700', fontSize: 12 }}>Edit</Text></Pressable>
                  <Pressable onPress={() => toggleActivity(g)} style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 12 }]}><Text style={{ color: C.primary, fontWeight: '700', fontSize: 12 }}>{goalActivity[g.id] ? 'Hide activity' : 'Activity'}</Text></Pressable>
                  {g.status === 'active' && (
                    <Pressable onPress={() => act(g.id, () => api('/api/goals/' + g.id + '/run', { method: 'POST', body: '{}' }))}
                      disabled={busy === g.id} style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 12 }]}>
                      <Text style={{ color: C.text, fontWeight: '700', fontSize: 12 }}>{busy === g.id ? '…' : 'Work on it now'}</Text>
                    </Pressable>
                  )}
                  {['active', 'paused'].includes(g.status) && <Pressable onPress={() => act(g.id, () => api('/api/goals/' + g.id, { method: 'PUT', body: JSON.stringify({ status: g.status === 'paused' ? 'active' : 'paused' }) }))}
                    disabled={busy === g.id} style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 12 }]}>
                    <Text style={{ color: C.text, fontWeight: '700', fontSize: 12 }}>{g.status === 'paused' ? 'Resume' : 'Pause'}</Text>
                  </Pressable>}
                  <Pressable onPress={() => Alert.alert('Delete goal?', g.title, [
                    { text: 'Cancel', style: 'cancel' },
                    { text: 'Delete', style: 'destructive', onPress: () => act(g.id, () => api('/api/goals/' + g.id, { method: 'DELETE' })) },
                  ])} style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 12 }]}>
                    <Text style={{ color: C.bad, fontWeight: '700', fontSize: 12 }}>Delete</Text>
                  </Pressable>
                </View>
                {!!goalActivity[g.id] && <View style={{ marginTop: 9, paddingTop: 8, borderTopWidth: StyleSheet.hairlineWidth, borderColor: C.line }}><Text style={{ color: C.text, fontWeight: '800', marginBottom: 6 }}>Goal activity</Text>{goalActivity[g.id].loading ? <Text style={W.museSub}>Loading history…</Text> : goalActivity[g.id].error ? <Text style={{ color: C.bad, fontSize: 12 }}>{goalActivity[g.id].error}</Text> : !(goalActivity[g.id].events || []).length ? <Text style={W.museSub}>No execution history recorded yet.</Text> : (goalActivity[g.id].events || []).map((ev) => <View key={ev.id} style={{ paddingVertical: 6, borderBottomWidth: StyleSheet.hairlineWidth, borderColor: C.line }}><Text style={{ color: C.text, fontSize: 12, fontWeight: '700' }}>{ev.title} · {ev.status || ev.type}</Text><Text style={[W.museSub, { marginTop: 2 }]} numberOfLines={3}>{ev.details}</Text><Text style={[W.museSub, { fontSize: 10 }]}>{ev.created_at ? new Date(Number(ev.created_at) * 1000).toLocaleString() : ''}</Text></View>)}</View>}
              </View>
            );
          })}
        </View>
      </ScrollView>
    </View>
  );
}

// Saved interactive mini-apps created from a Bot's safe `ui` app reply.
// Their controls continue in the originating Bot chat, where normal approvals apply.
export function SpacesView({ conn, account, onAvatar, onOpenThread }) {
  const [spaces, setSpaces] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const load = useCallback(async () => {
    try {
      const d = await api('/api/spaces');
      setSpaces(Array.isArray(d) ? d : (d.spaces || []));
      setError('');
    } catch (e) {
      setSpaces([]);
      setError(String(e.message || e));
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  const update = async (space, patch) => {
    setBusy(space.id);
    try { await api('/api/spaces/' + encodeURIComponent(space.id), { method: 'PUT', body: JSON.stringify(patch) }); await load(); }
    catch (e) { Alert.alert('Could not update Space', String(e.message || e)); }
    finally { setBusy(''); }
  };
  const remove = (space) => Alert.alert('Delete this Space?', space.title, [
    { text: 'Cancel', style: 'cancel' },
    { text: 'Delete', style: 'destructive', onPress: async () => {
      setBusy(space.id);
      try { await api('/api/spaces/' + encodeURIComponent(space.id), { method: 'DELETE' }); await load(); }
      catch (e) { Alert.alert('Could not delete Space', String(e.message || e)); }
      finally { setBusy(''); }
    } },
  ]);
  const reply = async (space, message) => {
    if (!space.thread_id || !space.bot_id) {
      Alert.alert('Open the Bot chat', 'This Space is not linked to a conversation.');
      return;
    }
    try {
      await api('/api/threads/' + encodeURIComponent(space.thread_id) + '/messages', {
        method: 'POST', body: JSON.stringify({ text: String(message || '').slice(0, 2000) }),
      });
      if (onOpenThread) onOpenThread(space.thread_id, space.title, space.bot_id);
    } catch (e) { Alert.alert('Could not send to Bot', String(e.message || e)); }
  };

  return (
    <View style={W.screen}>
      <WebTopBar title="Spaces" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          <Text style={W.gSub}>Save an interactive app from a Bot chat to keep it handy. Space controls send requests back to that Bot, where action approvals still apply.</Text>
          {error ? <Text style={{ color: C.bad, fontSize: 12, marginTop: 10 }}>{error}</Text> : null}
          {spaces === null ? <ActivityIndicator style={{ marginTop: 20 }} /> : !spaces.length ? (
            <View style={[W.museCard, { alignItems: 'center', padding: 24, marginTop: 12 }]}>
              <Icon name="workflow" size={28} color={C.primary} />
              <Text style={{ color: C.text, fontWeight: '800', marginTop: 8 }}>No saved Spaces yet</Text>
              <Text style={[W.museSub, { textAlign: 'center', marginTop: 4 }]}>When a Bot builds an interactive planner, tracker or dashboard in chat, tap “Save and pin as a Space.”</Text>
            </View>
          ) : spaces.map((space) => (
            <View key={space.id} style={[W.museCard, { padding: 13, marginTop: 10 }]}>
              <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
                <View style={{ width: 34, height: 34, borderRadius: 11, backgroundColor: C.primarySoft, alignItems: 'center', justifyContent: 'center' }}><Icon name="workflow" size={18} color={C.primary} /></View>
                <View style={{ flex: 1, minWidth: 0 }}>
                  <Text style={{ color: C.text, fontSize: 15, fontWeight: '800' }} numberOfLines={1}>{space.title}</Text>
                  <Text style={W.museSub} numberOfLines={2}>{space.description || 'Interactive Space'} · {space.bot_name || 'Your Bot'}</Text>
                </View>
              </View>
              {(space.components || []).map((block, i) => <View key={i} style={{ marginTop: 8 }}>{uiBlock(block, (msg) => reply(space, msg), 'space_' + space.id + '_' + i)}</View>)}
              <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 7, marginTop: 10 }}>
                {space.thread_id && onOpenThread ? <Pressable onPress={() => onOpenThread(space.thread_id, space.title, space.bot_id)} style={W.tlChip}><Text style={W.tlChipT}>Open Bot chat</Text></Pressable> : null}
                <Pressable disabled={busy === space.id} onPress={() => update(space, { pinned: !space.pinned })} style={W.tlChip}><Text style={W.tlChipT}>{space.pinned ? 'Unpin' : 'Pin to Home'}</Text></Pressable>
                <Pressable disabled={busy === space.id} onPress={() => remove(space)} style={W.tlChip}><Text style={[W.tlChipT, { color: C.bad }]}>Delete</Text></Pressable>
              </View>
            </View>
          ))}
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- muse: spending (real data)
// Shows the account's actual plan + token spend. No fabricated bank data —
// real card tracking needs a finance connector (Plaid) that isn't set up yet.
export function FinanceView({ conn, account, onAvatar }) {
  const [meInfo, setMeInfo] = useState(null);
  const [us, setUs] = useState(null);
  useEffect(() => { (async () => {
    try { setMeInfo(await api('/api/me')); } catch (e) { /* ignore */ }
    try { setUs(await api('/api/usage')); } catch (e) { /* ignore */ }
  })(); }, []);
  const plan = (meInfo && meInfo.plan_label) || 'Free';
  const price = meInfo && meInfo.plan_price != null ? '$' + Number(meInfo.plan_price).toFixed(0) + '/mo' : '$0/mo';
  const cost = us && us.total_cost != null ? '$' + Number(us.total_cost).toFixed(2) : null;
  const tokens = us && (us.total_tokens || us.total) ? Number(us.total_tokens || us.total).toLocaleString() : null;
  const week = meInfo && meInfo.week_tokens != null ? Number(meInfo.week_tokens).toLocaleString() : null;
  const cap = meInfo && meInfo.weekly_tokens ? Number(meInfo.weekly_tokens).toLocaleString() : null;
  return (
    <View style={W.screen}>
      <WebTopBar title="Spending" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          <View style={[W.financeCard, { flexDirection: 'row', gap: 12 }]}>
            <View style={{ flex: 1 }}>
              <Text style={W.financeCardCap}>Your plan</Text>
              <Text style={W.financeCardVal}>{plan} · {price}</Text>
              <Text style={W.financeCardSub}>{week != null ? Number(week).toLocaleString() : '0'} tokens this week{cap ? ' of ' + cap : ' (no cap)'}.</Text>
            </View>
            <View style={{ width: 64, height: 64, borderRadius: 16, backgroundColor: 'rgba(255,255,255,.15)', alignItems: 'center', justifyContent: 'center' }}>
              <Icon name="chart" size={24} color={C.primary} />
            </View>
          </View>
          <View style={{ marginTop: 16 }}>
            <Text style={{ color: C.text, fontWeight: '700', fontSize: 14 }}>AI spend</Text>
            <View style={[W.museCard, { padding: 12, marginTop: 8, flexDirection: 'row', justifyContent: 'space-between' }]}>
              <Text style={{ color: C.text, fontSize: 13, fontWeight: '600' }}>Model usage cost</Text>
              <Text style={{ color: C.text, fontSize: 13, fontWeight: '800' }}>{cost != null ? cost : (tokens ? tokens + ' tok' : '–')}</Text>
            </View>
            <Text style={[W.gSub, { marginTop: 6 }]}>Every Bot turn is metered here — this is what your plan's weekly token budget covers.</Text>
          </View>
          <View style={{ marginTop: 18 }}>
            <Text style={{ color: C.text, fontWeight: '700', fontSize: 14 }}>Bank & card tracking</Text>
            <Text style={W.gSub} marginTop={2}>Connect a finance connector and your Bots can watch subscriptions and flag waste.</Text>
            <View style={[W.museCard, { padding: 14, alignItems: 'center' }]}>
              <Icon name="bank" size={22} color={C.primary} />
              <Text style={{ color: C.text, fontWeight: '700', fontSize: 13, marginTop: 6 }}>No finance connector yet</Text>
              <Text style={{ color: C.muted, fontSize: 12, marginTop: 2, textAlign: 'center' }}>Open Connectors to link one. Until then this screen shows your real ZerotheBot spend only.</Text>
            </View>
          </View>
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- Tier 1: Email config UI
export function EmailConfigScreen({ conn, account, onAvatar }) {
  const [host, setHost] = useState('imap.gmail.com');
  const [port, setPort] = useState('993');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [useSsl, setUseSsl] = useState(true);
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState('');

  const doSave = async () => {
    if (saving) return;
    setSaving(true);
    try {
      await emailConfigure(
        undefined,
        host,
        parseInt(port) || 993,
        username,
        password,
        useSsl
      );
      setStatus('IMAP configured successfully.');
    } catch (e) {
      setStatus('Failed: ' + String(e.message || e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <View style={W.screen}>
      <WebTopBar title="Email (IMAP)" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          <Text style={W.museSection}>Connect your email</Text>
          <Text style={W.gSub} marginBottom={12}>ZerotheBot reads your inbox and proposes actions — like filling out forms or sending follow-ups — so you only approve what gets sent.</Text>
          <View style={[W.museCard, { padding: 14, marginBottom: 12 }]}>
            <View style={{ flexDirection: 'row', gap: 10, marginBottom: 10 }}>
              <View style={{ flex: 1 }}>
                <Text style={W.tileCap}>IMAP Host</Text>
                <TextInput style={[W.input, { flex: 1, borderRadius: 999, paddingVertical: 9 }]} value={host} onChangeText={setHost} placeholder="imap.gmail.com" />
              </View>
              <View style={{ minWidth: 70 }}>
                <Text style={W.tileCap}>Port</Text>
                <TextInput style={[W.input, { flex: 1, borderRadius: 999, paddingVertical: 9, textAlign: 'right' }]} value={port} onChangeText={setPort} placeholder="993" keyboardType="numeric" />
              </View>
            </View>
            <View style={{ flexDirection: 'row', gap: 10, marginBottom: 10 }}>
              <View style={{ flex: 1 }}>
                <Text style={W.tileCap}>Username (email)</Text>
                <TextInput style={[W.input, { flex: 1, borderRadius: 999, paddingVertical: 9 }]} value={username} onChangeText={setUsername} placeholder="you@gmail.com" autoCapitalize="none" />
              </View>
              <View style={{ flex: 1 }}>
                <Text style={W.tileCap}>Password / App Password</Text>
                <TextInput style={[W.input, { flex: 1, borderRadius: 999, paddingVertical: 9 }]} value={password} onChangeText={setPassword} secureTextEntry placeholder="app password" autoCapitalize="none" />
              </View>
            </View>
            <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 12 }}>
              <Pressable style={[W.museGoalToggle, useSsl && W.museGoalToggleOn]} onPress={() => setUseSsl(!useSsl)}>
                <Text style={{ fontSize: 10 }}>{useSsl ? '✓' : ''}</Text>
              </Pressable>
              <Text style={W.museSub}>Use SSL/TLS (recommended)</Text>
            </View>
          </View>
          <Pressable onPress={doSave} disabled={saving}
            style={[W.wideBlack, { marginTop: 8, opacity: saving ? 0.5 : 1 }]}>
            <Text style={{ color: '#fff', fontWeight: '800', fontSize: 15 }}>
              {saving ? 'Saving…' : 'Save IMAP Configuration'}
            </Text>
          </Pressable>
          {status && (
            <View style={{ marginTop: 12, padding: 12, backgroundColor: status.startsWith('Failed') ? '#fdeceb' : '#e4f5ea', borderRadius: 12, borderLeftWidth: 4, borderLeftColor: status.startsWith('Failed') ? C.bad : C.ok }}>
              <Text style={{ color: status.startsWith('Failed') ? C.bad : C.ok, fontSize: 13, fontWeight: '600' }}>{status}</Text>
            </View>
          )}
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- Tier 2: Web search
export function SearchScreen({ conn, account, onAvatar, onOpenBot, onOpenThread, onGoView, onOpenFile }) {
  const [query, setQuery] = useState('');
  const [results, setResults] = useState([]);
  const [loading, setLoading] = useState(false);
  const [kind, setKind] = useState('all');
  const [searched, setSearched] = useState(false);

  const doSearch = async () => {
    if (query.trim().length < 2 || loading) return;
    setLoading(true);
    try {
      const d = kind === 'web' ? await webSearch(undefined, query.trim()) : await api(`/api/search/global?q=${encodeURIComponent(query.trim())}${kind === 'all' ? '' : `&kinds=${encodeURIComponent(kind)}`}&limit=80`);
      setResults((d.results || []).map((r) => kind === 'web' ? { ...r, type: 'web' } : r));
      setSearched(true);
    } catch (e) {
      setResults([]); setSearched(true);
      Alert.alert('Workspace search failed', String(e.message || e));
    } finally { setLoading(false); }
  };
  const openResult = (r) => {
    if (r.type === 'web' && /^https?:\/\//i.test(String(r.url || ''))) return Linking.openURL(r.url);
    if (r.type === 'agent' && onOpenBot) return onOpenBot(r.bot_id);
    if (['message', 'conversation'].includes(r.type) && r.thread_id && onOpenThread) return onOpenThread(r.thread_id, r.title, r.bot_id);
    if (r.type === 'workspace_file' && onOpenFile) return onOpenFile(r.workspace_path || r.snippet);
    const view = { goal: 'goals', followup: 'goals', file: 'files', activity: 'actionlog', task: 'routines', memory: 'memory', skill: 'skills' }[r.type];
    if (view && onGoView) onGoView(view);
  };

  return (
    <View style={W.screen}>
      <WebTopBar title="Search" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          <View style={[W.museCard, { flexDirection: 'row', gap: 8, marginBottom: 14, padding: 12 }]}>
            <TextInput style={{ flex: 1, color: C.text, fontSize: 14 }} placeholder="Search agents, chats, files, goals…" value={query} onChangeText={setQuery} onSubmitEditing={doSearch} returnKeyType="search" />
            <Pressable onPress={doSearch} disabled={loading} style={[W.pillBtn, { backgroundColor: C.solid, paddingHorizontal: 14 }]}>
              <Text style={{ color: '#fff', fontWeight: '800' }}>Search</Text>
            </Pressable>
          </View>
          <ScrollView keyboardShouldPersistTaps="handled" horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 7, paddingBottom: 12 }}>
            {['all', 'agents', 'conversations', 'messages', 'files', 'skills', 'goals', 'tasks', 'activity', 'memory', 'web'].map((k) => <Pressable key={k} onPress={() => { setKind(k); setSearched(false); }} style={[W.tlChip, kind === k && { backgroundColor: C.primarySoft }]}><Text style={[W.tlChipT, kind === k && { color: C.primary }]}>{k[0].toUpperCase() + k.slice(1)}</Text></Pressable>)}
          </ScrollView>
          {loading && <View style={{ padding: 20 }}><ActivityIndicator /></View>}
          {results.length > 0 && (
            <>
              <Text style={W.museSection} marginTop={8}>Results</Text>
              {results.map((r, i) => (
                <Pressable key={r.type + r.id + i} style={[W.museCard, { padding: 12, marginBottom: 8 }]} onPress={() => openResult(r)}>
                  <View style={{ flex: 1, minWidth: 0 }}>
                    <Text style={{ color: C.primary, fontWeight: '700', fontSize: 10, textTransform: 'uppercase' }}>{r.type}{r.bot_name ? ' · ' + r.bot_name : ''}</Text>
                    <Text style={{ color: C.text, fontWeight: '700', fontSize: 14, marginTop: 3 }} numberOfLines={2}>{r.title}</Text>
                    {r.url ? <Text style={{ color: C.ok, fontSize: 11, marginTop: 2 }} numberOfLines={1}>{r.url}</Text> : null}
                    <Text style={W.museSub} marginTop={4} numberOfLines={4}>{r.snippet}</Text>
                    {r.status ? <Text style={[W.museSub, { marginTop: 4 }]}>Status: {r.status}</Text> : null}
                  </View>
                  <Text style={{ color: C.muted, fontSize: 11 }}>Open ›</Text>
                </Pressable>
              ))}
            </>
          )}
          {results.length === 0 && !loading && (
            <Text style={[W.mutedC, { paddingHorizontal: 4, marginTop: 6 }]}>{searched ? 'No matching workspace records.' : 'Search across your agents and workspace records.'}</Text>
          )}
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- Tier 2: Image understanding
export function ImageUnderstandScreen({ conn, account, onAvatar }) {
  const [imageData, setImageData] = useState('');
  const [prompt, setPrompt] = useState('Describe this image in detail.');
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(false);

  const chooseImage = async () => {
    try {
      const picked = await ImagePicker.launchImageLibraryAsync({ mediaTypes: ['images'], quality: 0.85, base64: true });
      if (picked.canceled || !picked.assets || !picked.assets[0]) return;
      const asset = picked.assets[0];
      let b64 = asset.base64;
      if (!b64 && asset.uri) b64 = await FileSystem.readAsStringAsync(asset.uri, { encoding: FileSystem.EncodingType.Base64 });
      if (!b64) throw new Error('The selected image could not be read.');
      const mime = asset.mimeType || 'image/jpeg';
      setImageData('data:' + mime + ';base64,' + b64);
      setResult(null);
    } catch (e) {
      Alert.alert('Could not open image', String(e.message || e));
    }
  };

  const doAnalyze = async () => {
    if (!imageData || loading) return;
    setLoading(true);
    try {
      const d = await imageUnderstand(undefined, imageData, prompt);
      setResult(d);
    } catch (e) {
      Alert.alert('Analysis failed', String(e.message || e));
    } finally { setLoading(false); }
  };

  return (
    <View style={W.screen}>
      <WebTopBar title="Image Understanding" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          <Text style={W.museSection}>Upload Image</Text>
          <View style={[W.museCard, { alignItems: 'center', padding: 20, marginBottom: 12 }]}>
            {imageData ? (
              <Image source={{ uri: imageData }} style={{ width: 160, height: 160, borderRadius: 16 }} />
            ) : (
              <View style={{ width: 160, height: 160, borderRadius: 16, backgroundColor: C.panel2, alignItems: 'center', justifyContent: 'center' }}>
                <Icon name="camera" size={38} color={C.muted} />
              </View>
            )}
          </View>
          <Pressable style={[W.wideBlack, { marginBottom: 10 }]} onPress={chooseImage}>
            <Text style={{ color: '#fff', fontWeight: '800' }}>Choose Image</Text>
          </Pressable>
          <TextInput style={[W.input, { marginBottom: 10 }]} value={prompt} onChangeText={setPrompt} placeholder="Describe this image…" />
          <Pressable onPress={doAnalyze} disabled={loading || !imageData}
            style={[W.wideBlack, { marginTop: 8, opacity: (loading || !imageData) ? 0.5 : 1 }]}>
            <Text style={{ color: '#fff', fontWeight: '800', fontSize: 15 }}>
              {loading ? 'Analyzing…' : 'Analyze Image'}
            </Text>
          </Pressable>
          {result && (
            <View style={[W.museCard, { marginTop: 14, padding: 14 }]}>
              <Text style={{ color: C.muted, fontSize: 12, fontWeight: '600', textTransform: 'uppercase' }}>Result</Text>
              <Text style={{ color: C.text, fontSize: 13, marginTop: 6 }}>{result.description || result.error}</Text>
              {result.provider && <Text style={{ color: C.muted, fontSize: 11, marginTop: 4 }}>Provider: {result.provider}</Text>}
            </View>
          )}
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- Tier 3: Image generation
export function ImageGenerateScreen({ conn, account, onAvatar }) {
  const [prompt, setPrompt] = useState('');
  const [imageUrl, setImageUrl] = useState(null);
  const [loading, setLoading] = useState(false);

  const doGenerate = async () => {
    if (!prompt.trim() || loading) return;
    setLoading(true);
    try {
      const d = await imageGenerate(undefined, prompt);
      setImageUrl(d.image_url);
    } catch (e) {
      Alert.alert('Generation failed', String(e.message || e));
    } finally { setLoading(false); }
  };

  return (
    <View style={W.screen}>
      <WebTopBar title="Image Generation" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          <Text style={W.museSection}>Generate Image</Text>
          <TextInput style={[W.input, { marginBottom: 10 }]} value={prompt} onChangeText={setPrompt} placeholder="A futuristic city with flying cars…" />
          <Pressable onPress={doGenerate} disabled={loading || !prompt.trim()}
            style={[W.wideBlack, { marginBottom: 14, opacity: (loading || !prompt.trim()) ? 0.5 : 1 }]}>
            <Text style={{ color: '#fff', fontWeight: '800', fontSize: 15 }}>
              {loading ? 'Generating…' : 'Generate'}
            </Text>
          </Pressable>
          {imageUrl && (
            <View style={[W.museCard, { alignItems: 'center', padding: 16, marginBottom: 12 }]}>
              <Image source={{ uri: imageUrl }} style={{ width: 260, height: 260, borderRadius: 20 }} />
              <Text style={{ color: C.text, fontWeight: '700', marginTop: 10 }}>{prompt}</Text>
            </View>
          )}
          {imageUrl && (
            <Pressable style={[W.wideBlack, { marginBottom: 14 }]} onPress={() => Linking.openURL(imageUrl)}>
              <Text style={{ color: '#fff', fontWeight: '800' }}>Open Full Image</Text>
            </Pressable>
          )}
          <Text style={[W.mutedC, { paddingHorizontal: 4, marginTop: 6 }]}>Powered by DALL·E 3 via OpenAI API key configured in Admin → Settings.</Text>
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- Tier 3: Code execution sandbox
export function CodeExecuteScreen({ conn, account, onAvatar }) {
  const [code, setCode] = useState('# Write Python code here\\nprint("Hello from ZerotheBot")');
  const [output, setOutput] = useState(null);
  const [loading, setLoading] = useState(false);

  const doExecute = async () => {
    if (!code.trim() || loading) return;
    setLoading(true);
    try {
      const d = await codeExecute(undefined, code);
      setOutput(d);
    } catch (e) {
      Alert.alert('Execution failed', String(e.message || e));
    } finally { setLoading(false); }
  };

  return (
    <View style={W.screen}>
      <WebTopBar title="Code Sandbox" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          <Text style={W.museSection}>Python Code</Text>
          <Text style={W.gSub} marginBottom={8}>Runs in a temporary InstaBox Linux VM for up to 30 seconds. Its own filesystem and network are available; do not include secrets.</Text>
          <View style={[W.museCard, { marginBottom: 12 }]}>
            <TextInput style={{ ...W.input, height: 200, textAlignVertical: 'top', paddingTop: 12 }} value={code} onChangeText={setCode} multiline numberOfLines={12} />
          </View>
          <Pressable onPress={doExecute} disabled={loading || !code.trim()}
            style={[W.wideBlack, { marginBottom: 14, opacity: (loading || !code.trim()) ? 0.5 : 1 }]}>
            <Text style={{ color: '#fff', fontWeight: '800', fontSize: 15 }}>
              {loading ? 'Running…' : 'Run Code'}
            </Text>
          </Pressable>
          {output && (
            <View style={[W.museCard, { padding: 14 }]}>
              <View style={{ flexDirection: 'row', justifyContent: 'space-between', marginBottom: 8 }}>
                <Text style={{ color: C.muted, fontSize: 12, fontWeight: '600', textTransform: 'uppercase' }}>Output</Text>
                <Text style={{ color: output.ok ? C.ok : C.bad, fontSize: 11, fontWeight: '700' }}>{output.ok ? 'OK' : 'ERROR'}</Text>
              </View>
              <Text style={{ color: C.text, fontFamily: 'monospace', fontSize: 11, lineHeight: 16 }}>{output.output || output.error}</Text>
            </View>
          )}
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- Tier 3: Multi-agent collaboration
export function AgentCollaborateScreen({ conn, account, onAvatar, onOpenThread }) {
  const [task, setTask] = useState('');
  const [results, setResults] = useState(null);
  const [loading, setLoading] = useState(false);
  const [bots, setBots] = useState([]);
  const [picked, setPicked] = useState([]);        // selected bot ids

  useEffect(() => { (async () => {
    try { const d = await api('/api/bots'); const rows = Array.isArray(d) ? d : (d.bots || []); setBots(rows); setPicked(rows.slice(0, 3).map((b) => b.id)); } catch (e) { /* ignore */ }
  })(); }, []);

  const toggle = (id) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));

  const doCollaborate = async () => {
    if (!task.trim() || loading) return;
    setLoading(true);
    try {
      const d = await agentCollaborate(undefined, task, picked);
      setResults(d);
    } catch (e) {
      Alert.alert('Collaboration failed', String(e.message || e));
    } finally { setLoading(false); }
  };

  return (
    <View style={W.screen}>
      <WebTopBar title="Multi-Agent" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          <Text style={W.museSection}>Agent Collaboration</Text>
          <Text style={W.gSub} marginBottom={12}>Pick two or three Bots: the first plans, the next executes, the last reviews — each in its own chat.</Text>
          <ScrollView keyboardShouldPersistTaps="handled" horizontal showsHorizontalScrollIndicator={false} style={{ flexGrow: 0, marginBottom: 10 }}>
            {bots.map((b) => (
              <Pressable key={b.id} onPress={() => toggle(b.id)}
                style={{ flexDirection: 'row', alignItems: 'center', gap: 4, paddingHorizontal: 10, paddingVertical: 6, borderRadius: 999, marginRight: 6, backgroundColor: picked.includes(b.id) ? C.solid : C.panel2 }}>
                <Text style={{ fontSize: 13 }}>{b.emoji || '🤖'}</Text>
                <Text style={{ color: picked.includes(b.id) ? C.onSolid : C.text, fontSize: 12, fontWeight: '700' }}>{b.name}</Text>
              </Pressable>
            ))}
          </ScrollView>
          <TextInput style={[W.input, { marginBottom: 10 }]} value={task} onChangeText={setTask} placeholder="Plan a product launch for ZerotheBot…" />
          <Pressable onPress={doCollaborate} disabled={loading || !task.trim() || picked.length < 2}
            style={[W.wideBlack, { marginBottom: 14, opacity: (loading || !task.trim() || picked.length < 2) ? 0.5 : 1 }]}>
            <Text style={{ color: '#fff', fontWeight: '800', fontSize: 15 }}>
              {loading ? 'Collaborating…' : 'Start Collaboration'}
            </Text>
          </Pressable>
          {results && (
            <View style={[W.museCard, { padding: 14 }]}>
              <Text style={{ color: C.muted, fontSize: 12, fontWeight: '600', textTransform: 'uppercase' }}>Task: {results.task}</Text>
              <View style={{ marginTop: 10 }}>
                {results.agents.map((a, i) => (
                  <Pressable key={i} onPress={() => onOpenThread && onOpenThread(a.thread_id, a.bot, a.bot_id)}
                    style={{ flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 6 }}>
                    <View style={{ width: 32, height: 32, borderRadius: 16, backgroundColor: C.panel2, alignItems: 'center', justifyContent: 'center' }}>
                      <Icon name="robot" size={14} color={C.muted} />
                    </View>
                    <View style={{ flex: 1, minWidth: 0 }}>
                      <Text style={{ color: C.text, fontWeight: '600', fontSize: 13 }}>{a.bot}</Text>
                      <Text style={{ color: C.muted, fontSize: 11 }}>{a.role}</Text>
                    </View>
                    <Text style={{ color: C.ok, fontSize: 11, fontWeight: '700' }}>{a.status === 'running' ? 'working ▸' : a.status}</Text>
                  </Pressable>
                ))}
              </View>
              <Text style={[W.museSub, { marginTop: 4 }]}>Tap an agent to watch its chat live.</Text>
            </View>
          )}
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- InstaBox Android Box screen
// Bots drive Android on InstaBox machines instead of the user's phone.
// No AccessibilityService needed on the phone.
export function AndroidBoxScreen({ conn, account, onAvatar }) {
  const [machines, setMachines] = useState([]);
  const [selectedMid, setSelectedMid] = useState(null);
  const [streamUrl, setStreamUrl] = useState(null);
  const [shot, setShot] = useState(null);
  const [loading, setLoading] = useState(false);
  const [adbCmd, setAdbCmd] = useState('');
  const [adbResult, setAdbResult] = useState(null);
  const [smartQ, setSmartQ] = useState('');
  const [smartOut, setSmartOut] = useState(null);
  const [smartBusy, setSmartBusy] = useState(false);

  useEffect(() => { (async () => {
    try { const d = await ibListMachines(); setMachines(d.machines || []); } catch (e) { setMachines([]); }
  })(); }, []);

  const createMachine = async () => {
    setLoading(true);
    try {
      const d = await ibCreateMachine(undefined, 'zerothebot-android');
      setMachines((prev) => [...prev, d]);
      setSelectedMid(d.id || d.machineId);
    } catch (e) { Alert.alert('Create failed', String(e.message || e)); }
    finally { setLoading(false); }
  };

  const startDesktop = async () => {
    if (!selectedMid) return;
    setLoading(true);
    try {
      await ibDesktopStart(undefined, selectedMid);
      const d = await ibDesktopStream(undefined, selectedMid, true, 3600);
      setStreamUrl(d.url);
    } catch (e) { Alert.alert('Desktop start failed', String(e.message || e)); }
    finally { setLoading(false); }
  };

  const runAdb = async () => {
    if (!selectedMid || !adbCmd.trim()) return;
    setLoading(true);
    try {
      const d = await ibAdb(undefined, selectedMid, adbCmd);
      setAdbResult(JSON.stringify(d, null, 2));
    } catch (e) { Alert.alert('adb failed', String(e.message || e)); }
    finally { setLoading(false); }
  };

  const takeScreenshot = async () => {
    if (!selectedMid) return;
    setLoading(true);
    try {
      const d = await ibDesktopScreenshot(undefined, selectedMid);
      if (d && d.screenshot) {
        setShot('data:' + (d.content_type || 'image/png') + ';base64,' + d.screenshot);
      } else {
        Alert.alert('Screenshot', 'The box did not return an image yet. Start the desktop first.');
      }
    } catch (e) { Alert.alert('Screenshot failed', String(e.message || e)); }
    finally { setLoading(false); }
  };

  const smart = async (path, body) => {
    if (!selectedMid) return;
    setSmartBusy(true);
    setSmartOut(null);
    try {
      const d = await api('/api/android/' + selectedMid + '/' + path, { method: 'POST', body: JSON.stringify(body || {}) });
      setSmartOut(JSON.stringify(d, null, 2));
    } catch (e) {
      setSmartOut('Error: ' + String(e.message || e));
    }
    setSmartBusy(false);
  };

  return (
    <View style={W.screen}>
      <WebTopBar title="Android Box" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          <Text style={W.museSection}>InstaBox Android Boxes</Text>
          <Text style={W.gSub} marginBottom={12}>Bots drive Android on InstaBox machines (Redroid, no emulator), not on your phone. No AccessibilityService needed.</Text>

          <View style={[W.museCard, { marginBottom: 12 }]}>
            <View style={{ flexDirection: 'row', gap: 8, marginBottom: 10 }}>
              <Pressable onPress={createMachine} disabled={loading}
                style={[W.pillBtn, { backgroundColor: C.solid, paddingHorizontal: 14 }]}>
                <Text style={{ color: '#fff', fontWeight: '800' }}>Create Android Box</Text>
              </Pressable>
              <Pressable onPress={() => setLoading(true) || ibListMachines(undefined).then(d => setMachines(d.machines || [])).finally(() => setLoading(false))}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Refresh</Text>
              </Pressable>
            </View>
            {loading ? <View style={{ padding: 10 }}><ActivityIndicator /></View> :
              machines.length === 0 ? (
                <Text style={W.mutedC} textAlign='center'>No Android boxes yet. Create one to start.</Text>
              ) : (
                machines.map((m) => (
                  <Pressable key={m.id} onPress={() => setSelectedMid(m.id)}
                    style={[W.museCard, { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', padding: 12, marginBottom: 8, borderWidth: selectedMid === m.id ? 2 : 0, borderColor: selectedMid === m.id ? C.ok : 'transparent' }]}>
                    <View style={{ flex: 1, minWidth: 0 }}>
                      <Text style={{ color: C.text, fontWeight: '700', fontSize: 14 }}>{m.name || m.id}</Text>
                      <Text style={W.museSub}>{m.state || 'unknown'} · {m.state === 'running' ? 'ready' : 'starting…'}</Text>
                    </View>
                    <Text style={{ color: m.state === 'running' ? C.ok : C.muted, fontSize: 11, fontWeight: '700' }}>{m.state}</Text>
                  </Pressable>
                ))
              )}
          </View>

          {selectedMid && (
            <>
              <Text style={W.museSection} marginTop={10}>Desktop Control</Text>
              <View style={[W.museCard, { marginBottom: 12 }]}>
                {streamUrl ? (
                  <View style={{ alignItems: 'center' }}>
                    <Text style={{ color: C.muted, fontSize: 11, marginBottom: 6 }}>Android desktop stream</Text>
                    <Image source={{ uri: streamUrl }} style={{ width: 260, height: 460, borderRadius: 16, backgroundColor: '#000' }} />
                  </View>
                ) : (
                  <Pressable onPress={startDesktop} disabled={loading}
                    style={[W.wideBlack, { paddingVertical: 14 }]}>
                    <Text style={{ color: '#fff', fontWeight: '800', fontSize: 15 }}>
                      {loading ? 'Starting desktop…' : 'Start Android Desktop'}
                    </Text>
                  </Pressable>
                )}
              </View>

              <View style={[W.museCard, { marginBottom: 12 }]}>
                <Text style={W.museSection} marginBottom={8}>adb Commands</Text>
                <View style={{ flexDirection: 'row', gap: 6, marginBottom: 8 }}>
                  <TextInput style={[W.rowInput, { flex: 1 }]} value={adbCmd} onChangeText={setAdbCmd} placeholder="adb devices" />
                  <Pressable onPress={runAdb} disabled={loading || !selectedMid}
                    style={[W.pillBtn, { backgroundColor: C.solid, paddingHorizontal: 14 }]}>
                    <Text style={{ color: '#fff', fontWeight: '800' }}>{loading ? '…' : 'Run'}</Text>
                  </Pressable>
                </View>
                {adbResult && (
                  <View style={{ backgroundColor: C.panel2, borderRadius: 10, padding: 10 }}>
                    <Text style={{ color: C.text, fontFamily: 'monospace', fontSize: 11 }}>{adbResult}</Text>
                  </View>
                )}
                <View style={{ flexDirection: 'row', gap: 6, marginTop: 8 }}>
                  <Pressable onPress={takeScreenshot} disabled={loading || !selectedMid}
                    style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 12 }]}>
                    <Text style={{ color: C.text, fontWeight: '700', fontSize: 12 }}>Screenshot</Text>
                  </Pressable>
                </View>
                {!!shot && (
                  <View style={{ alignItems: 'center', marginTop: 10 }}>
                    <Image source={{ uri: shot }} style={{ width: 260, height: 460, borderRadius: 16, backgroundColor: '#000' }} resizeMode="contain" />
                  </View>
                )}
              </View>

              <View style={[W.museCard, { marginBottom: 12 }]}>
                <Text style={W.museSection} marginBottom={8}>Smart Control</Text>
                <Text style={W.gSub} marginBottom={8}>High-level commands: the bot finds text on screen by itself, like phone-harness. No coordinates needed.</Text>
                <View style={{ flexDirection: 'row', gap: 6, marginBottom: 8 }}>
                  <TextInput style={[W.rowInput, { flex: 1 }]} value={smartQ} onChangeText={setSmartQ} placeholder="Text to find, e.g. Settings" />
                </View>
                <View style={{ flexDirection: 'row', gap: 6, marginBottom: 8, flexWrap: 'wrap' }}>
                  <Pressable onPress={() => smart('tap-text', { query: smartQ })} disabled={smartBusy || !smartQ.trim()}
                    style={[W.pillBtn, { backgroundColor: C.solid, paddingHorizontal: 14 }]}>
                    <Text style={{ color: '#fff', fontWeight: '800' }}>{smartBusy ? 'Working' : 'Tap Text'}</Text>
                  </Pressable>
                  <Pressable onPress={() => smart('find', { query: smartQ })} disabled={smartBusy || !smartQ.trim()}
                    style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                    <Text style={{ color: C.text, fontWeight: '700' }}>Find</Text>
                  </Pressable>
                  <Pressable onPress={() => smart('wait-for-text', { query: smartQ, timeout: 15 })} disabled={smartBusy || !smartQ.trim()}
                    style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                    <Text style={{ color: C.text, fontWeight: '700' }}>Wait For</Text>
                  </Pressable>
                  <Pressable onPress={() => smart('open-app', { app: smartQ })} disabled={smartBusy || !smartQ.trim()}
                    style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                    <Text style={{ color: C.text, fontWeight: '700' }}>Open App</Text>
                  </Pressable>
                </View>
                <View style={{ flexDirection: 'row', gap: 6, marginBottom: 8, flexWrap: 'wrap' }}>
                  {['up', 'down', 'left', 'right'].map((dir) => (
                    <Pressable key={dir} onPress={() => smart('scroll', { direction: dir })}
                      style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                      <Text style={{ color: C.text, fontWeight: '700' }}>Scroll {dir.charAt(0).toUpperCase() + dir.slice(1)}</Text>
                    </Pressable>
                  ))}
                  <Pressable onPress={() => smart('key', { key: 'back' })} disabled={smartBusy}
                    style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                    <Text style={{ color: C.text, fontWeight: '700' }}>Back</Text>
                  </Pressable>
                  <Pressable onPress={() => smart('key', { key: 'home' })} disabled={smartBusy}
                    style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                    <Text style={{ color: C.text, fontWeight: '700' }}>Home</Text>
                  </Pressable>
                  <Pressable onPress={() => smart('current-app', {})} disabled={smartBusy}
                    style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                    <Text style={{ color: C.text, fontWeight: '700' }}>Current App</Text>
                  </Pressable>
                </View>
                {smartOut && (
                  <View style={{ backgroundColor: C.panel2, borderRadius: 10, padding: 10 }}>
                    <Text style={{ color: C.text, fontFamily: 'monospace', fontSize: 11 }}>{smartOut}</Text>
                  </View>
                )}
              </View>
            </>
          )}
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- Smart Android Control (on-device)
export function SmartControlView({ conn, account, onAvatar }) {
  const [status, setStatus] = useState({ enabled: false, ourServiceEnabled: false, overlay: false });
  const [silent, setSilent] = useState({ available: false, listener: false, dndAccess: false });
  const [hidden, setHidden] = useState({ available: false, supported: false, active: false, displayId: -1, service: false });
  const [busy, setBusy] = useState(false);
  const [output, setOutput] = useState('');
  const [query, setQuery] = useState('');
  const [msg, setMsg] = useState('Reply from ZerotheBot — sent silently, no app opened.');

  useEffect(() => {
    (async () => {
      try {
        const [acc, ov] = await Promise.all([
          androidControl.isAccessibilityAvailable(),
          androidControl.isOverlayEnabled(),
        ]);
        setStatus({ enabled: acc, ourServiceEnabled: acc, overlay: ov });
      } catch (e) { setStatus({ enabled: false, ourServiceEnabled: false, overlay: false }); }
      const sv = await silentControl.isSilentReady();
      setSilent(sv);
      const hs = await hiddenScreen.status();
      setHidden(hs);
    })();
  }, []);

  const enableAccessibility = async () => {
    await androidControl.openAccessibilitySettings();
    setTimeout(async () => {
      const acc = await androidControl.isAccessibilityAvailable();
      setStatus((s) => ({ ...s, enabled: acc, ourServiceEnabled: acc }));
    }, 3000);
  };

  const enableOverlay = async () => {
    await androidControl.requestOverlayPermission();
    const ov = await androidControl.isOverlayEnabled();
    setStatus((s) => ({ ...s, overlay: ov }));
  };

  const run = async (fn) => {
    setBusy(true);
    setOutput('Working…');
    try {
      const result = await fn();
      setOutput(typeof result === 'string' ? result : JSON.stringify(result, null, 2));
    } catch (e) {
      setOutput('Error: ' + String(e.message || e));
    } finally {
      setBusy(false);
    }
  };

  const tapByText = async () => {
    if (!query.trim()) return;
    await androidControl.findText(query, false);
    await androidControl.tapAt(360, 640); // placeholder; findText returns coords but UI demo uses tapNode via id
    setOutput(`Tapped/searching for "${query}"`);
  };

  return (
    <View style={W.screen}>
      <WebTopBar title="Smart Control" showBack conn={conn} account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30, paddingTop: 10 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16 }}>
          <Text style={W.museSection}>Smart Android Control</Text>
          <Text style={W.gSub} marginBottom={12}>
            Bots can work on this phone two ways: Silent Mode (official Android APIs —
            nothing on your screen changes while you stay in ZerotheBot) and Screen
            Control (the robot finger, used only when a task must tap something).
          </Text>

          <View style={[W.museCard, { marginBottom: 12 }]}>
            <Text style={W.museSection} marginBottom={8}>Silent Mode</Text>
            <Text style={[W.gSub, { marginBottom: 8 }]}>
              Bots read messages, reply, set alarms and timers, add calendar events,
              add contacts, and change volume — all without leaving this screen.
            </Text>
            {!silent.listener && (
              <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 8, alignItems: 'center' }}>
                <Pressable onPress={async () => {
                  await silentControl.openNotificationAccessSettings();
                  setTimeout(async () => setSilent(await silentControl.isSilentReady()), 3000);
                }} disabled={busy}
                  style={[W.pillBtn, { backgroundColor: C.solid, paddingHorizontal: 14 }]}>
                  <Text style={{ color: '#fff', fontWeight: '800' }}>Allow Notification Access</Text>
                </Pressable>
                <Text style={[W.gSub, { flex: 1, minWidth: 160 }]} numberOfLines={3}>
                  One-time: allow ZerotheBot in Notification access so bots can act on messages silently.
                </Text>
              </View>
            )}
            {silent.listener && (
              <Text style={{ color: C.ok, fontWeight: '700', fontSize: 12, marginBottom: 8 }}>
                Silent Mode is active — bots can act on Android in the background.
              </Text>
            )}
            <View style={{ flexDirection: 'row', gap: 6, marginBottom: 8, flexWrap: 'wrap' }}>
              <TextInput style={[W.rowInput, { flex: 1, minWidth: 160 }]} value={msg} onChangeText={setMsg}
                placeholder="Message text for silent actions" />
            </View>
            <View style={{ flexDirection: 'row', gap: 6, marginBottom: 8, flexWrap: 'wrap' }}>
              <Pressable onPress={() => run(() => silentControl.readNotifications())} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Read Notifications</Text>
              </Pressable>
              <Pressable onPress={() => run(() => silentControl.replyToLatest(msg))} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Reply Silently</Text>
              </Pressable>
              <Pressable onPress={() => run(() => silentControl.dismissLatest())} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Dismiss Latest</Text>
              </Pressable>
            </View>
            <View style={{ flexDirection: 'row', gap: 6, flexWrap: 'wrap' }}>
              <Pressable onPress={() => run(() => silentControl.setAlarm(7, 30, 'ZerotheBot alarm'))} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Set Alarm 7:30</Text>
              </Pressable>
              <Pressable onPress={() => run(() => silentControl.setTimer(600, 'ZerotheBot timer'))} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Start Timer 10 Min</Text>
              </Pressable>
              <Pressable onPress={() => run(() => silentControl.addCalendarEvent(msg || 'ZerotheBot event', Date.now() + 3600000, 30))} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Add Calendar Event</Text>
              </Pressable>
              <Pressable onPress={() => run(() => silentControl.addContact('ZerotheBot Contact', '+263777000123'))} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Add Contact</Text>
              </Pressable>
              <Pressable onPress={() => run(() => silentControl.setVolume(40, 'music'))} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Volume 40%</Text>
              </Pressable>
              {!silent.dndAccess ? (
                <Pressable onPress={async () => {
                  await silentControl.openDndSettings();
                  setTimeout(async () => setSilent(await silentControl.isSilentReady()), 3000);
                }} disabled={busy}
                  style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                  <Text style={{ color: C.text, fontWeight: '700' }}>Allow DND Access</Text>
                </Pressable>
              ) : (
                <Pressable onPress={() => run(() => silentControl.dnd(30))} disabled={busy}
                  style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                  <Text style={{ color: C.text, fontWeight: '700' }}>DND 30 Min</Text>
                </Pressable>
              )}
            </View>
          </View>

          <View style={[W.museCard, { marginBottom: 12 }]}>
            <Text style={W.museSection} marginBottom={8}>Hidden Screen</Text>
            <Text style={[W.gSub, { marginBottom: 8 }]}>
              Bots open apps and work inside them on an invisible screen — your
              display never changes, you stay right here. Needs Android 11 or newer;
              other phones automatically fall back.
            </Text>
            {!hidden.supported ? (
              <Text style={{ color: C.muted, fontSize: 12, fontWeight: '700' }}>
                Not supported on this phone (needs Android 11 or newer).
              </Text>
            ) : (
              <>
                <Text style={{ color: hidden.active ? C.ok : C.muted, fontWeight: '700', fontSize: 12, marginBottom: 8 }}>
                  {hidden.active ? `Hidden screen is on (display ${hidden.displayId}).` : 'Hidden screen is off.'}
                </Text>
                <View style={{ flexDirection: 'row', gap: 6, marginBottom: 8, flexWrap: 'wrap' }}>
                  <Pressable onPress={async () => {
                    setBusy(true); try {
                      const r = await hiddenScreen.show();
                      setHidden(await hiddenScreen.status());
                      setOutput('Hidden screen: ' + JSON.stringify(r));
                    } catch (e) { setOutput('Error: ' + (e.message || e)); } setBusy(false);
                  }} disabled={busy}
                    style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                    <Text style={{ color: C.text, fontWeight: '700' }}>Turn On</Text>
                  </Pressable>
                  <Pressable onPress={async () => {
                    setBusy(true); try {
                      const app = (query || 'com.android.settings').trim();
                      const r = await hiddenScreen.launchApp(app);
                      setOutput('Launched on hidden screen: ' + JSON.stringify(r));
                    } catch (e) { setOutput('Error: ' + (e.message || e)); } setBusy(false);
                  }} disabled={busy}
                    style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                    <Text style={{ color: C.text, fontWeight: '700' }}>Open App Hidden</Text>
                  </Pressable>
                  <Pressable onPress={async () => {
                    setBusy(true); try {
                      const t = await hiddenScreen.dump();
                      setOutput(t ? JSON.stringify(t).slice(0, 3000) : 'Nothing running on the hidden screen.');
                    } catch (e) { setOutput('Error: ' + (e.message || e)); } setBusy(false);
                  }} disabled={busy}
                    style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                    <Text style={{ color: C.text, fontWeight: '700' }}>Dump Hidden</Text>
                  </Pressable>
                  <Pressable onPress={async () => {
                    setBusy(true); try {
                      setOutput(JSON.stringify(await hiddenScreen.findText(query)) || 'no match');
                    } catch (e) { setOutput('Error: ' + (e.message || e)); } setBusy(false);
                  }} disabled={busy || !query.trim()}
                    style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                    <Text style={{ color: C.text, fontWeight: '700' }}>Find Text Hidden</Text>
                  </Pressable>
                  <Pressable onPress={async () => {
                    setBusy(true); try {
                      setOutput('Tapped: ' + JSON.stringify(await hiddenScreen.tapText(query)));
                    } catch (e) { setOutput('Error: ' + (e.message || e)); } setBusy(false);
                  }} disabled={busy || !query.trim()}
                    style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                    <Text style={{ color: C.text, fontWeight: '700' }}>Tap Text Hidden</Text>
                  </Pressable>
                  <Pressable onPress={async () => {
                    setBusy(true); try {
                      await hiddenScreen.hide();
                      setHidden(await hiddenScreen.status());
                      setOutput('Hidden screen closed.');
                    } catch (e) { setOutput('Error: ' + (e.message || e)); } setBusy(false);
                  }} disabled={busy}
                    style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                    <Text style={{ color: C.text, fontWeight: '700' }}>Turn Off</Text>
                  </Pressable>
                </View>
              </>
            )}
          </View>

          <View style={[W.museCard, { marginBottom: 12 }]}>
            <Text style={W.museSection} marginBottom={8}>Permissions</Text>
            {!status.enabled && (
              <View style={{ flexDirection: 'row', gap: 8, marginBottom: 8 }}>
                <Pressable onPress={enableAccessibility} disabled={busy}
                  style={[W.pillBtn, { backgroundColor: C.solid, paddingHorizontal: 14 }]}>
                  <Text style={{ color: '#fff', fontWeight: '800' }}>
                    {busy ? 'Opening Settings…' : 'Enable Accessibility'}
                  </Text>
                </Pressable>
                <Text style={W.gSub} numberOfLines={2}>
                  {'One-time: open Android Settings > Accessibility > ZerotheBot and turn it on.'}
                </Text>
              </View>
            )}
            {status.enabled && (
              <Text style={{ color: C.ok, fontWeight: '700', fontSize: 12 }}>
                Accessibility service is active — bots can read and tap the screen.
              </Text>
            )}
            {!status.overlay && (
              <Pressable onPress={enableOverlay} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>
                  Enable Floating Bubble
                </Text>
              </Pressable>
            )}
          </View>

          <View style={[W.museCard, { marginBottom: 12 }]}>
            <Text style={W.museSection} marginBottom={8}>Screen &amp; Find</Text>
            <View style={{ flexDirection: 'row', gap: 6, marginBottom: 8 }}>
              <TextInput style={[W.rowInput, { flex: 1 }]} value={query} onChangeText={setQuery}
                placeholder="Text to find on screen" />
            </View>
            <View style={{ flexDirection: 'row', gap: 6, marginBottom: 8, flexWrap: 'wrap' }}>
              <Pressable onPress={() => run(() => androidControl.ui())} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Dump Screen</Text>
              </Pressable>
              <Pressable onPress={() => run(() => androidControl.findText(query, false))} disabled={busy || !query.trim()}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Find Text</Text>
              </Pressable>
            </View>
          </View>

          <View style={[W.museCard, { marginBottom: 12 }]}>
            <Text style={W.museSection} marginBottom={8}>Tap &amp; Type</Text>
            <View style={{ flexDirection: 'row', gap: 6, marginBottom: 8, flexWrap: 'wrap' }}>
              <Pressable onPress={() => run(() => androidControl.tapAt(360, 640))} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Tap Center</Text>
              </Pressable>
              <Pressable onPress={() => run(() => androidControl.typeText('hello from ZerotheBot'))} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Type Text</Text>
              </Pressable>
              <Pressable onPress={() => run(() => androidControl.key('home'))} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Home Key</Text>
              </Pressable>
              <Pressable onPress={() => run(() => androidControl.key('back'))} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Back Key</Text>
              </Pressable>
            </View>
          </View>

          <View style={[W.museCard, { marginBottom: 12 }]}>
            <Text style={W.museSection} marginBottom={8}>Scroll &amp; Open App</Text>
            <View style={{ flexDirection: 'row', gap: 6, marginBottom: 8, flexWrap: 'wrap' }}>
              <Pressable onPress={() => run(() => androidControl.scroll('down', 0.6))} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Scroll Down</Text>
              </Pressable>
              <Pressable onPress={() => run(() => androidControl.scroll('up', 0.6))} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Scroll Up</Text>
              </Pressable>
              <Pressable onPress={() => run(() => androidControl.scrollStep('down', 0.6))} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Scroll Step</Text>
              </Pressable>
              <Pressable onPress={() => run(() => androidControl.openApp(query || 'settings'))} disabled={busy || !query.trim()}
                style={[W.pillBtn, { backgroundColor: C.solid, paddingHorizontal: 14 }]}>
                <Text style={{ color: '#fff', fontWeight: '800' }}>
                  {busy ? 'Opening…' : 'Open App'}
                </Text>
              </Pressable>
              <Pressable onPress={() => run(() => androidControl.currentApp())} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Current App</Text>
              </Pressable>
            </View>
          </View>

          <View style={[W.museCard, { marginBottom: 12 }]}>
            <Text style={W.museSection} marginBottom={8}>Wait For</Text>
            <View style={{ flexDirection: 'row', gap: 6, marginBottom: 8, flexWrap: 'wrap' }}>
              <Pressable onPress={() => run(() => androidControl.waitForText(query, 15))} disabled={busy || !query.trim()}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>
                  Wait For Text
                </Text>
              </Pressable>
              <Pressable onPress={() => run(() => androidControl.waitStable(15))} disabled={busy}
                style={[W.pillBtn, { backgroundColor: C.panel2, paddingHorizontal: 14 }]}>
                <Text style={{ color: C.text, fontWeight: '700' }}>Wait Stable</Text>
              </Pressable>
            </View>
          </View>

          {output && (
            <View style={[W.museCard, { marginBottom: 12 }]}>
              <Text style={W.museSection} marginBottom={6}>Result</Text>
              <View style={{ backgroundColor: '#1a1a1a', borderRadius: 8, padding: 10 }}>
                <Text style={{ color: C.ok, fontFamily: 'monospace', fontSize: 10 }}>{output}</Text>
              </View>
            </View>
          )}
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- audit logs
export function AuditLogView({ conn, account, onAvatar, bots = [] }) {
  const [logs, setLogs] = useState([]);
  const [q, setQ] = useState('');
  const [category, setCategory] = useState('all');
  const [agentFilter, setAgentFilter] = useState('all');
  const [dateFilter, setDateFilter] = useState('all');
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [a, actions, approvals] = await Promise.all([
        api('/api/audit/logs?limit=200').catch(() => ({ audit_logs: [] })),
        api('/api/actions?limit=300').catch(() => []),
        api('/api/approvals?status=all&limit=200').catch(() => []),
      ]);
      const names = Object.fromEntries((bots || []).map((b) => [String(b.id), b.name]));
      const audit = (a.audit_logs || []).map((r) => ({ ...r, source: 'system', ts: Number(r.created_at || 0) }));
      const toolEvents = (Array.isArray(actions) ? actions : actions.actions || []).map((r) => ({ id: 'action:' + r.id, action: r.tool || 'Tool action', target: r.path || r.url || '', details: r.result || r.args || '', status: r.status || 'unknown', bot_id: r.bot_id, bot_name: names[r.bot_id] || 'Agent', source: 'tools', ts: Number(r.ts || 0) }));
      const approvalEvents = (Array.isArray(approvals) ? approvals : []).map((r) => ({ id: 'approval:' + r.id, action: 'Approval ' + (r.status || 'pending'), target: r.summary || r.tool || '', details: r.reason || r.answer || '', status: r.status, bot_id: r.bot_id, bot_name: names[r.bot_id] || 'Agent', source: 'approvals', ts: Number(r.decided_at || r.created_at || 0) }));
      setLogs([...audit, ...toolEvents, ...approvalEvents].sort((x, y) => y.ts - x.ts)); setErr('');
    } catch (e) { setLogs([]); setErr(String(e.message || e)); }
    setLoading(false);
  }, [bots]);
  useEffect(() => { load(); }, [load]);
  const visible = logs.filter((l) => {
    const hay = [l.action, l.target, l.details].map((x) => typeof x === 'string' ? x : JSON.stringify(x || '')).join(' ').toLowerCase();
    if (q.trim() && !hay.includes(q.trim().toLowerCase())) return false;
    if (agentFilter !== 'all' && String(l.bot_id || '') !== agentFilter) return false;
    if (dateFilter !== 'all' && l.ts < Date.now() / 1000 - Number(dateFilter) * 86400) return false;
    if (category === 'all') return true;
    if (category === 'files') return /file|upload|download|document/.test((String(l.action) + ' ' + String(l.target)).toLowerCase());
    if (category === 'handoffs') return /handoff|delegate|swarm|agent.?to.?agent/.test((String(l.action) + ' ' + String(l.details)).toLowerCase());
    const kind = String(l.action || '').toLowerCase();
    if (category === 'approvals') return l.source === 'approvals' || /approv|denied|reject/.test(kind);
    if (category === 'tools') return l.source === 'tools' || /tool|action|run|execute/.test(kind);
    return /setting|login|account|system|security/.test(kind);
  });

  return (
    <View style={W.screen}>
      <WebTopBar title="Audit Logs" showBack conn={conn} showSearch showNew={false}
        account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16, paddingTop: 10 }}>
          <View style={{ flexDirection: 'row', gap: 8, alignItems: 'center' }}><TextInput value={q} onChangeText={setQ} placeholder="Search actions, details, files…" placeholderTextColor={C.muted} style={[W.input, { flex: 1 }]} /><Pressable onPress={load} style={[W.tlChip, { backgroundColor: C.solid }]}><Text style={[W.tlChipT, { color: C.onSolid }]}>{loading ? '…' : 'Refresh'}</Text></Pressable></View>
          <ScrollView keyboardShouldPersistTaps="handled" horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 7, paddingVertical: 10 }}>{['all', 'approvals', 'tools', 'files', 'handoffs', 'system'].map((c) => <Pressable key={c} onPress={() => setCategory(c)} style={[W.tlChip, category === c && { backgroundColor: C.primarySoft }]}><Text style={[W.tlChipT, category === c && { color: C.primary }]}>{c[0].toUpperCase() + c.slice(1)}</Text></Pressable>)}</ScrollView>
          <ScrollView keyboardShouldPersistTaps="handled" horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 7, paddingBottom: 8 }}>{['all', '1', '7', '30'].map((d) => <Pressable key={d} onPress={() => setDateFilter(d)} style={[W.tlChip, dateFilter === d && { backgroundColor: C.primarySoft }]}><Text style={[W.tlChipT, dateFilter === d && { color: C.primary }]}>{d === 'all' ? 'Any time' : d + ' days'}</Text></Pressable>)}</ScrollView>
          <ScrollView keyboardShouldPersistTaps="handled" horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 7, paddingBottom: 6 }}>{[['all', 'All agents'], ...(bots || []).filter((b) => !b.archived).map((b) => [String(b.id), b.name])].map(([id, name]) => <Pressable key={id} onPress={() => setAgentFilter(id)} style={[W.tlChip, agentFilter === id && { backgroundColor: C.primarySoft }]}><Text style={[W.tlChipT, agentFilter === id && { color: C.primary }]}>{name}</Text></Pressable>)}</ScrollView>
          {!!err && <Text style={{ color: C.bad, fontSize: 12, marginBottom: 8 }}>{err}</Text>}
          <Text style={[W.section, { marginBottom: 8, marginTop: 14 }]}>Audit Trail</Text>
          {!visible.length ? <Text style={W.mutedC}>{q || category !== 'all' ? 'No matching audit entries.' : 'No audit entries yet.'}</Text> : (
            visible.map((l) => (
                  <View key={String(l.id) + l.source} style={W.tlRow}>
                <View style={[W.tlDot, { backgroundColor: C.muted }]} />
                <View style={{ flex: 1, minWidth: 0 }}>
                  <Text style={W.tlWho} numberOfLines={1}>{l.action || 'event'}</Text>
                  <Text style={W.tlWhen}>{l.bot_name ? l.bot_name + ' · ' : ''}{agoTime(l.ts || l.created_at)}{l.target ? ' · ' + l.target : ''}</Text>
                  {l.status ? <Text style={[W.tlWhen, { color: l.status === 'error' || l.status === 'failed' ? C.bad : C.muted }]}>Status: {l.status}</Text> : null}
                  {l.details ? <Text style={{ color: C.muted, fontSize: 11 }}>{String(l.details).slice(0, 200)}</Text> : null}
                </View>
              </View>
            ))
          )}
        </View>
      </ScrollView>
    </View>
  );
}

// Reference screens: live account notifications and model/provider health.
// These are backed by the platform APIs; they never synthesize activity.
export function ControlCentreView({ conn, account, onAvatar, bots = [], busy = {} }) {
  const [stats, setStats] = useState(null);
  const [services, setServices] = useState(null);
  const [err, setErr] = useState('');
  const load = useCallback(async () => {
    const [analytics, status, device, computer, providers, notifications] = await Promise.allSettled([
      api('/api/analytics/system'), api('/api/status'), api('/api/device/status'), api('/api/computer'), api('/api/providers'), api('/api/notifications?unread_only=1&limit=100'),
    ]);
    const value = (r) => r.status === 'fulfilled' ? r.value : null;
    const s = value(status), c = value(computer), d = value(device);
    setStats(value(analytics));
    setServices({
      api: analytics.status === 'fulfilled' ? 'online' : 'unavailable',
      database: analytics.status === 'fulfilled' ? 'responding' : 'unavailable',
      browser: s && s.computer ? (s.computer.browser_error ? 'error' : s.computer.browser && s.computer.browser.running ? 'available' : 'idle') : 'unknown',
      computer: c ? (c.sandbox && c.sandbox.available ? 'sandbox available' : 'sandbox unavailable') : 'unknown',
      device: d ? (d.connected === false || Number(d.connected || d.devices || 0) === 0 ? 'not connected' : 'connected') : 'unknown',
      providers: value(providers) ? `${(value(providers).providers || value(providers)).length} configured · not tested` : 'unknown',
      alerts: value(notifications) ? (Array.isArray(value(notifications)) ? value(notifications).length : (value(notifications).notifications || []).length) : null,
      scheduler: 'not monitored by this server API',
    });
    setErr(analytics.status === 'rejected' ? String(analytics.reason && analytics.reason.message || analytics.reason) : '');
  }, []);
  useEffect(() => { load(); }, [load]);
  const actualBusy = stats && stats.busy ? Object.keys(stats.busy).length : Object.keys(busy || {}).length;
  const tiles = [
    ['Bots', bots.filter((b) => !b.archived).length, C.primary],
      ['Task runs', stats ? stats.total_turns : '—', C.violet],
    ['Uptime', stats ? stats.uptime_hours + 'h' : '—', C.ok],
    ['Tokens this week', stats ? Number(stats.week_tokens || 0).toLocaleString() : '—', C.orangeT],
  ];
  return <View style={W.screen}>
    <WebTopBar title="Control Centre" showBack conn={conn} showSearch showNew={false} account={account} onAvatar={onAvatar} />
    <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ padding: 16, paddingBottom: 36 }} showsVerticalScrollIndicator={false}>
      <View style={[W.museCard, { flexDirection: 'row', alignItems: 'center', padding: 14, gap: 10, marginBottom: 12 }]}><View style={{ width: 12, height: 12, borderRadius: 6, backgroundColor: err ? C.bad : C.ok }} /><View style={{ flex: 1 }}><Text style={{ color: C.text, fontWeight: '800', fontSize: 14 }}>{err ? 'Platform status partially unavailable' : 'Live platform health'}</Text><Text style={W.museSub}>{err || (conn ? 'Live connection active' : 'Service API responding')}</Text></View><Pressable onPress={load} style={W.tlChip}><Text style={W.tlChipT}>Refresh</Text></Pressable></View>
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>{tiles.map(([label, value, color]) => <View key={label} style={[W.museCard, { width: '48%', minHeight: 82, padding: 12 }]}><Text style={[W.museSub, { color }]}>{label}</Text><Text style={{ color: C.text, fontWeight: '900', fontSize: 20, marginTop: 5 }} numberOfLines={1}>{value}</Text></View>)}</View>
      <Text style={W.museSection}>Active processes</Text>
      {actualBusy ? <View style={[W.museCard, { padding: 13, flexDirection: 'row', alignItems: 'center', gap: 10 }]}><View style={{ width: 9, height: 9, borderRadius: 5, backgroundColor: C.ok }} /><View style={{ flex: 1 }}><Text style={{ color: C.text, fontWeight: '800' }}>Agent executions</Text><Text style={W.museSub}>{actualBusy} currently active</Text></View><Text style={{ color: C.primary, fontWeight: '800' }}>Live</Text></View> : <Text style={W.museSub}>No active executions right now.</Text>}
      <View style={[W.museCard, { padding: 13, marginTop: 10 }]}><Text style={{ color: C.text, fontWeight: '800' }}>Agents</Text>{bots.filter((b) => !b.archived).slice(0, 12).map((b) => <View key={b.id} style={{ flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 9, borderBottomWidth: StyleSheet.hairlineWidth, borderColor: C.line }}><Text style={{ fontSize: 17 }}>{b.emoji || '🤖'}</Text><Text style={{ color: C.text, flex: 1, fontWeight: '700' }} numberOfLines={1}>{b.name}</Text><Text style={{ color: busy[b.id] ? C.primary : C.ok, fontSize: 11, fontWeight: '700' }}>{busy[b.id] ? 'Working' : 'Ready'}</Text></View>)}{!bots.length && <Text style={[W.museSub, { marginTop: 8 }]}>No agents created yet.</Text>}</View>
      <Text style={W.museSection}>Connected services</Text>
      {!services ? <Text style={W.museSub}>Checking live service endpoints…</Text> : Object.entries(services).map(([name, value]) => { const label = String(value); const healthy = ['online','responding','available','connected','sandbox available'].includes(label); const unknown = ['unknown','not monitored by this server API'].includes(label); return <View key={name} style={[W.museCard,{padding:11,marginBottom:7,flexDirection:'row',alignItems:'center',gap:8}]}><View style={{width:8,height:8,borderRadius:4,backgroundColor:healthy?C.ok:unknown?C.muted:C.warn}}/><Text style={{color:C.text,fontWeight:'700',flex:1,textTransform:'capitalize'}}>{name.replace(/_/g,' ')}</Text><Text style={{color:healthy?C.ok:unknown?C.muted:C.warn,fontSize:12}}>{value === null ? 'No unread alerts' : label}</Text></View>; })}
    </ScrollView>
  </View>;
}

export function NotificationsView({ conn, account, onAvatar, onOpenThread }) {
  const [items, setItems] = useState(null);
  const [filter, setFilter] = useState('all');
  const [error, setError] = useState('');
  const load = useCallback(async () => {
    try { const d = await api('/api/notifications?limit=100'); setItems(Array.isArray(d) ? d : (d.notifications || [])); setError(''); }
    catch (e) { setError(readableError(e, 'Notifications could not be loaded. Check your connection and try again.')); setItems([]); }
  }, []);
  useEffect(() => { load(); }, [load]);
  const readOne = async (n) => {
    try { await api('/api/notifications/' + n.id + '/read', { method: 'POST', body: '{}' }); await load(); }
    catch (e) { Alert.alert('Could not update notification', String(e.message || e)); }
  };
  const readAll = async () => {
    try { await api('/api/notifications/read', { method: 'POST', body: '{}' }); await load(); }
    catch (e) { Alert.alert('Could not mark notifications read', String(e.message || e)); }
  };
  const categoryOf = (n) => {
    const k = String(n.kind || n.type || n.title || '').toLowerCase();
    if (/approv|question|takeover/.test(k)) return 'approval';
    if (/finish|complete|done/.test(k)) return 'completed';
    if (/fail|error|crash/.test(k)) return 'failed';
    if (/handoff|delegate/.test(k)) return 'handoff';
    if (/followup|reminder|goal/.test(k)) return 'reminder';
    return 'system';
  };
  const visible = (items || []).filter((n) => filter === 'all' || (filter === 'unread' ? !n.read : categoryOf(n) === filter));
  const openNotification = async (n) => {
    if (!n.read) await readOne(n);
    if (n.thread_id && onOpenThread) onOpenThread(n.thread_id, n.title || 'Agent update', n.bot_id);
  };
  return (
    <View style={W.screen}>
      <WebTopBar title="Notifications" showBack conn={conn} showSearch showNew={false} account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ padding: 16, paddingBottom: 36 }} showsVerticalScrollIndicator={false}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 14 }}>
          {['all', 'unread', 'approval', 'completed', 'failed', 'handoff', 'reminder', 'system'].map((f) => <Pressable key={f} onPress={() => setFilter(f)} style={[W.tlChip, filter === f && { backgroundColor: C.solid }]}><Text style={[W.tlChipT, filter === f && { color: C.onSolid }]}>{f === 'all' ? 'All' : f === 'unread' ? 'Unread' : f[0].toUpperCase() + f.slice(1)}</Text></Pressable>)}
          <View style={{ flex: 1 }} />
          <Pressable onPress={readAll} style={W.tlChip}><Text style={W.tlChipT}>Mark all read</Text></Pressable>
        </View>
        {!!error && <View style={{ marginBottom: 10, flexDirection: 'row', alignItems: 'center', gap: 10 }}><Text style={{ color: C.bad, flex: 1 }}>{error}</Text><Pressable onPress={load} style={W.tlChip}><Text style={W.tlChipT}>Retry</Text></Pressable></View>}
          {items === null ? <Text style={W.mutedC}>Loading notifications…</Text> : !visible.length ? <Text style={W.mutedC}>{filter === 'unread' ? 'You are all caught up.' : 'No notifications in this category.'}</Text> : visible.map((n) => (
          <Pressable key={n.id} onPress={() => openNotification(n)} style={[W.museCard, { padding: 13, marginBottom: 8, flexDirection: 'row', gap: 10, alignItems: 'flex-start', borderColor: n.read ? C.line : C.primary + '55' }]}>
            <View style={{ width: 9, height: 9, borderRadius: 5, marginTop: 5, backgroundColor: n.read ? C.muted : C.primary }} />
            <View style={{ flex: 1 }}><Text style={{ color: C.primary, fontWeight: '800', fontSize: 10, textTransform: 'uppercase' }}>{categoryOf(n)}</Text><Text style={{ color: C.text, fontWeight: '800', fontSize: 13, marginTop: 2 }}>{n.title || n.type || 'Notification'}</Text><Text style={[W.museSub, { marginTop: 3 }]}>{n.body || n.message || ''}</Text><Text style={[W.museSub, { fontSize: 10.5, marginTop: 5 }]}>{n.bot_name ? n.bot_name + ' · ' : ''}{agoTime(n.created_at || n.ts)}{n.thread_id ? ' · Open conversation' : ''}</Text></View>
          </Pressable>
        ))}
      </ScrollView>
    </View>
  );
}

export function ProvidersView({ conn, account, onAvatar }) {
  const [rows, setRows] = useState(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [tested, setTested] = useState({});
  const [editing, setEditing] = useState(null);
  const [saving, setSaving] = useState(false);
  const load = useCallback(async () => {
    try { const d = await api('/api/providers'); setRows(Array.isArray(d) ? d : (d.providers || d.profiles || [])); setError(''); }
    catch (e) { setRows([]); setError(String(e.message || e)); }
  }, []);
  useEffect(() => { load(); }, [load]);
  const test = async (p) => {
    setBusy(p.id); setTested((v) => ({ ...v, [p.id]: null }));
    try { const d = await api('/api/providers/' + encodeURIComponent(p.id) + '/test', { method: 'POST', body: JSON.stringify({ full: true }) }); setTested((v) => ({ ...v, [p.id]: { ok: !!(d.chat && d.chat.ok), count: (d.models || []).length, models: d.models || [], warnings: d.warnings || [], chatError: d.chat && d.chat.error || '' } })); }
    catch (e) { setTested((v) => ({ ...v, [p.id]: { ok: false, error: String(e.message || e) } })); }
    setBusy('');
  };
  const saveProvider = async () => {
    if (!editing) return;
    setSaving(true);
    try {
      const pid = editing.is_new
        ? String(editing.id || '').trim().toLowerCase().replace(/[^a-z0-9._-]+/g, '-').replace(/^[^a-z0-9]+/, '').slice(0, 64)
        : editing.id;
      if (!pid) throw new Error('Enter a provider ID using letters, numbers, dots, dashes or underscores.');
      if (editing.is_new && (rows || []).some((row) => row.id === pid)) throw new Error('That provider ID already exists. Choose another ID.');
      const payload = { label: editing.label, kind: editing.kind, base_url: editing.base_url, model: editing.model,
        needs_key: editing.needs_key !== false, make_default: !!editing.make_default };
      if (String(editing.api_key || '').trim()) payload.api_key = editing.api_key.trim();
      if (String(editing.fallback_api_key || '').trim()) payload.fallback_api_key = editing.fallback_api_key.trim();
      if (editing.clear_fallback) payload.fallback_api_keys = [];
      await api('/api/providers/' + encodeURIComponent(pid), { method: 'PUT', body: JSON.stringify(payload) });
      setEditing(null); await load();
    } catch (e) { Alert.alert('Could not save provider', String(e.message || e)); }
    setSaving(false);
  };
  const addCustomProvider = () => setEditing({ id: 'custom-' + Date.now().toString(36), label: '', kind: 'openai',
    base_url: '', model: '', api_key: '', fallback_api_key: '', clear_fallback: false,
    make_default: false, needs_key: true, is_new: true });
  return (
    <View style={W.screen}>
      <WebTopBar title="Models & Providers" showBack conn={conn} showSearch showNew={false} account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ padding: 16, paddingBottom: 36 }} showsVerticalScrollIndicator={false}>
        <View style={[W.museCard, { padding: 14, marginBottom: 14, backgroundColor: C.primarySoft }]}><Text style={{ color: C.text, fontWeight: '800', fontSize: 14 }}>Provider connections</Text><Text style={[W.museSub, { marginTop: 4 }]}>Set the default provider, endpoint and model; save credentials securely; configure fallback keys; and test the saved connection. Stored keys are never displayed.</Text></View>
        <View style={{ flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 9, marginBottom: 12 }}><Pressable onPress={addCustomProvider} style={[W.pillBtn, { backgroundColor: C.solid }]}><Text style={{ color: C.onSolid, fontWeight: '800' }}>＋ Add custom provider</Text></Pressable><Text style={[W.museSub, { flex: 1, minWidth: 170 }]}>OpenAI-compatible APIs and Anthropic-compatible endpoints are supported.</Text></View>
        {!!error && <Text style={{ color: C.bad, marginBottom: 10 }}>{error}</Text>}
        {rows === null ? <Text style={W.mutedC}>Loading providers…</Text> : !rows.length ? <Text style={W.mutedC}>No providers are configured on this server.</Text> : rows.map((p) => {
          const result = tested[p.id];
          return <View key={p.id} style={[W.museCard, { padding: 13, marginBottom: 9 }]}>
            <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}><View style={{ width: 38, height: 38, borderRadius: 12, backgroundColor: C.panel2, alignItems: 'center', justifyContent: 'center' }}><Text style={{ color: C.primary, fontWeight: '900', fontSize: 17 }}>{String(p.label || p.id || '?').slice(0, 1).toUpperCase()}</Text></View><View style={{ flex: 1 }}><Text style={{ color: C.text, fontWeight: '800', fontSize: 14 }}>{p.label || p.id}{p.is_default ? ' · Default' : ''}</Text><Text style={W.museSub}>{p.model || 'Provider default model'} · {p.key_set ? 'Credential saved' : p.needs_key === false ? 'No key required' : 'Credential needed'}</Text><Text style={[W.museSub, { color: result ? (result.ok ? C.ok : C.bad) : C.muted }]}>{result ? (result.ok ? 'Connection verified' : 'Last connection test failed') : 'Connection not tested this session'}</Text></View><View style={{ width: 8, height: 8, borderRadius: 4, backgroundColor: result ? (result.ok ? C.ok : C.bad) : C.muted }} /></View>
            <View style={{ flexDirection: 'row', alignItems: 'center', marginTop: 9, gap: 8, flexWrap: 'wrap' }}><Pressable onPress={() => test(p)} disabled={busy === p.id} style={[W.tlChip, { backgroundColor: C.solid, opacity: busy === p.id ? 0.6 : 1 }]}><Text style={[W.tlChipT, { color: C.onSolid }]}>{busy === p.id ? 'Testing…' : 'Test model & chat'}</Text></Pressable><Pressable onPress={() => setEditing({ id: p.id, label: p.label || p.id, kind: p.kind || 'openai', base_url: p.base_url || '', model: p.model || '', api_key: '', fallback_api_key: '', clear_fallback: false, make_default: !!p.is_default, needs_key: p.needs_key !== false, is_new: false })} style={W.tlChip}><Text style={W.tlChipT}>Configure</Text></Pressable>{result && <Text style={{ color: result.ok ? C.ok : C.bad, fontSize: 11, flex: 1 }}>{result.ok ? `${result.count} models; live chat OK` : (result.error || result.chatError || 'Provider did not complete a test chat')}</Text>}</View>
            {!!(result && result.ok && result.models.length) && <Text style={[W.museSub, { marginTop: 7 }]} numberOfLines={3}>Available models: {result.models.slice(0, 12).map((m) => typeof m === 'string' ? m : m.id || m.name).join(' · ')}</Text>}
            {!!(result && result.ok && result.warnings.length) && <Text style={[W.museSub, { color: C.warn, marginTop: 6 }]}>{result.warnings.join(' · ')}</Text>}
          </View>;
        })}
        <Pressable onPress={load} style={[W.tlChip, { alignSelf: 'flex-start', marginTop: 4 }]}><Text style={W.tlChipT}>Refresh providers</Text></Pressable>
      </ScrollView>
      <Modal visible={!!editing} transparent animationType="slide" onRequestClose={() => setEditing(null)}>
        <View style={{ flex: 1, justifyContent: 'flex-end', backgroundColor: '#0007' }}><View style={{ maxHeight: '90%', backgroundColor: C.card, borderTopLeftRadius: 22, borderTopRightRadius: 22, padding: 18, paddingBottom: 28 }}>
          <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 12 }}><Text style={{ color: C.text, fontSize: 18, fontWeight: '900', marginBottom: 4 }}>{editing && editing.is_new ? 'Add custom provider' : 'Configure provider'}</Text><Text style={[W.museSub, { marginBottom: 14 }]}>Credentials stay on the server and are never loaded back into this form. Save first, then test the connection from the provider card.</Text>
            {editing && editing.is_new && <View style={{ marginBottom: 10 }}><Text style={[W.museSub,{marginBottom:4}]}>Provider ID</Text><TextInput value={editing.id} onChangeText={(v) => setEditing((x) => ({ ...x, id: v }))} autoCapitalize="none" style={W.input} placeholder="custom-provider" placeholderTextColor={C.muted} /></View>}
            <Text style={[W.museSub,{marginBottom:5}]}>API format</Text><View style={{ flexDirection: 'row', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}><Pressable onPress={() => setEditing((x) => ({ ...x, kind: 'openai' }))} style={[W.tlChip, editing && editing.kind === 'openai' && { backgroundColor: C.primarySoft }]}><Text style={[W.tlChipT, editing && editing.kind === 'openai' && { color: C.primary }]}>OpenAI-compatible</Text></Pressable><Pressable onPress={() => setEditing((x) => ({ ...x, kind: 'anthropic' }))} style={[W.tlChip, editing && editing.kind === 'anthropic' && { backgroundColor: C.primarySoft }]}><Text style={[W.tlChipT, editing && editing.kind === 'anthropic' && { color: C.primary }]}>Anthropic-compatible</Text></Pressable></View>
            {[['label','Display name'],['base_url','Base URL'],['model','Default model']].map(([k,label]) => <View key={k} style={{ marginBottom: 10 }}><Text style={[W.museSub,{marginBottom:4}]}>{label}</Text><TextInput value={editing && editing[k]} onChangeText={(v) => setEditing((x) => ({ ...x, [k]: v }))} autoCapitalize="none" style={W.input} placeholder={label} placeholderTextColor={C.muted} /></View>)}
            {!!(tested[editing && editing.id] && tested[editing.id].ok && tested[editing.id].models.length) && <View style={{marginBottom:10}}><Text style={[W.museSub,{marginBottom:5}]}>Choose a model found by the last connection test</Text><View style={{flexDirection:'row',flexWrap:'wrap',gap:6}}>{tested[editing.id].models.slice(0,20).map((m,i)=>{const id=typeof m==='string'?m:m.id||m.name;return id?<Pressable key={i} onPress={()=>setEditing((x)=>({...x,model:String(id)}))} style={[W.tlChip,editing.model===String(id)&&{backgroundColor:C.primarySoft}]}><Text style={[W.tlChipT,editing.model===String(id)&&{color:C.primary}]}>{String(id)}</Text></Pressable>:null})}</View></View>}
            <View style={{ marginBottom: 10 }}><Text style={[W.museSub,{marginBottom:4}]}>API key · leave blank to keep saved key</Text><TextInput value={editing && editing.api_key} onChangeText={(v) => setEditing((x) => ({ ...x, api_key: v }))} autoCapitalize="none" secureTextEntry style={W.input} placeholder="Enter new API key" placeholderTextColor={C.muted} /></View>
            <View style={{ marginBottom: 10 }}><Text style={[W.museSub,{marginBottom:4}]}>Fallback keys · optional, comma or newline separated</Text><TextInput value={editing && editing.fallback_api_key} onChangeText={(v) => setEditing((x) => ({ ...x, fallback_api_key: v }))} autoCapitalize="none" secureTextEntry multiline style={[W.input,{minHeight:60,textAlignVertical:'top'}]} placeholder="Add fallback keys" placeholderTextColor={C.muted} /></View>
            <Pressable onPress={() => setEditing((x) => ({ ...x, needs_key: x.needs_key === false }))} style={{ flexDirection: 'row', alignItems: 'center', gap: 9, paddingVertical: 8 }}><Text style={{ fontSize: 17, color: C.primary }}>{editing && editing.needs_key !== false ? '☑' : '□'}</Text><Text style={{ color: C.text, fontWeight: '700' }}>Endpoint requires an API key</Text></Pressable>
            <Pressable onPress={() => setEditing((x) => ({ ...x, clear_fallback: !x.clear_fallback }))} style={{ flexDirection: 'row', alignItems: 'center', gap: 9, paddingVertical: 8 }}><Text style={{ fontSize: 17, color: C.primary }}>{editing && editing.clear_fallback ? '☑' : '□'}</Text><Text style={{ color: C.text, fontWeight: '700' }}>Remove all saved fallback keys</Text></Pressable>
            <Pressable onPress={() => setEditing((x) => ({ ...x, make_default: !x.make_default }))} style={{ flexDirection: 'row', alignItems: 'center', gap: 9, paddingVertical: 10 }}><Text style={{ fontSize: 17, color: C.primary }}>{editing && editing.make_default ? '☑' : '□'}</Text><Text style={{ color: C.text, fontWeight: '700' }}>Use as default model provider</Text></Pressable>
            <View style={{ flexDirection: 'row', gap: 8, marginTop: 8 }}><Pressable onPress={saveProvider} disabled={saving} style={[W.pillBtn,{backgroundColor:C.solid,flex:1}]}><Text style={{color:C.onSolid,fontWeight:'800',textAlign:'center'}}>{saving ? 'Saving…' : 'Save provider'}</Text></Pressable><Pressable onPress={() => setEditing(null)} style={[W.pillBtn,{backgroundColor:C.panel2}]}><Text style={{color:C.text,fontWeight:'700'}}>Cancel</Text></Pressable></View>
          </ScrollView>
        </View></View>
      </Modal>
    </View>
  );
}

export function AccountSecurityView({ conn, account, onAvatar, onGoView, onSignOut, bots = [] }) {
  const [profile, setProfile] = useState(null);
  const [sessions, setSessions] = useState(null);
  const [error, setError] = useState('');
  const load = useCallback(async () => {
    const [meResult, sessionResult] = await Promise.allSettled([api('/api/me'), api('/api/sessions')]);
    if (meResult.status === 'fulfilled') setProfile(meResult.value);
    else setError(String(meResult.reason && meResult.reason.message || meResult.reason));
    if (sessionResult.status === 'fulfilled') setSessions(sessionResult.value.sessions || []);
  }, []);
  useEffect(() => { load(); }, [load]);
  const revoke = async (s) => {
    Alert.alert('Sign out this session?', 'You will need to sign in again on this device.', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Sign out', style: 'destructive', onPress: async () => { try { await api('/api/sessions/' + encodeURIComponent(s.id), { method: 'DELETE' }); if (s.current && onSignOut) onSignOut(); await load(); } catch (e) { Alert.alert('Could not revoke session', String(e.message || e)); } } },
    ]);
  };
  return <View style={W.screen}>
    <WebTopBar title="Account & Security" showBack conn={conn} account={account} onAvatar={onAvatar} />
    <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ padding: 16, paddingBottom: 36 }}>
      {!!error && <Text style={{ color: C.bad, marginBottom: 10 }}>{error}</Text>}
      <View style={[W.museCard,{padding:15,marginBottom:12}]}><Text style={{color:C.text,fontSize:17,fontWeight:'900'}}>{profile && (profile.name || profile.email) || account || 'Account'}</Text><Text style={[W.museSub,{marginTop:3}]}>{profile && profile.email || account || 'Signed in account'}</Text><View style={{flexDirection:'row',gap:8,marginTop:10}}><Text style={[W.tlChipT,{color:C.primary,backgroundColor:C.primarySoft,padding:6,borderRadius:9}]}>{profile && profile.plan ? String(profile.plan).toUpperCase() : 'Plan information unavailable'}</Text>{profile && profile.is_admin ? <Text style={[W.tlChipT,{color:C.ok,backgroundColor:C.okSoft,padding:6,borderRadius:9}]}>Administrator</Text> : null}</View></View>
      <Text style={W.museSection}>Sessions</Text>
      {sessions === null ? <Text style={W.museSub}>Loading session information…</Text> : !sessions.length ? <View style={[W.museCard,{padding:12,marginBottom:12}]}><Text style={W.museSub}>This sign-in method does not expose session details to the app, or no web session is active.</Text></View> : sessions.map((s) => <View key={s.id} style={[W.museCard,{padding:12,marginBottom:8,flexDirection:'row',alignItems:'center',gap:10}]}><Text style={{fontSize:20}}>📱</Text><View style={{flex:1}}><Text style={{color:C.text,fontWeight:'800'}}>{s.current ? 'This device' : 'Session'}</Text><Text style={W.museSub}>{s.expires_at ? 'Expires ' + new Date(Number(s.expires_at)*1000).toLocaleString() : 'Expiry unavailable'}</Text></View><Pressable onPress={() => revoke(s)} style={W.tlChip}><Text style={[W.tlChipT,{color:C.bad}]}>Revoke</Text></Pressable></View>)}
      <Text style={W.museSection}>Access & integrations</Text>
      {[["connectors","Plugins & MCP trust","Manage connected services and trust levels"],["apiKeys","API keys","Create and revoke application keys"],["providers","Models & providers","Configure providers without exposing stored secrets"],["set","App settings","Device, diagnostics and sign-in settings"]].map(([id,title,sub]) => <Pressable key={id} onPress={() => onGoView && onGoView(id)} style={[W.museCard,{padding:13,marginBottom:8,flexDirection:'row',alignItems:'center',gap:10}]}><View style={{flex:1}}><Text style={{color:C.text,fontWeight:'800'}}>{title}</Text><Text style={W.museSub}>{sub}</Text></View><Text style={{color:C.muted,fontSize:18}}>›</Text></Pressable>)}
      <Text style={W.museSection}>Agent ownership</Text>
      {(bots || []).filter((b) => !b.archived).map((b) => <View key={b.id} style={[W.museCard,{padding:11,marginBottom:7,flexDirection:'row',alignItems:'center',gap:8}]}><Text style={{fontSize:18}}>{b.emoji || '🤖'}</Text><View style={{flex:1}}><Text style={{color:C.text,fontWeight:'700'}}>{b.name}</Text><Text style={W.museSub}>Permissions: {Array.isArray(b.grants) ? (b.grants.length ? b.grants.join(', ') : 'none granted') : 'managed by server'}</Text></View></View>)}
      <Text style={[W.museSub,{marginTop:8}]}>Stored provider secrets are masked by the server. Review each agent’s tool grants and approval mode before enabling consequential actions.</Text>
    </ScrollView>
  </View>;
}

// ---------------------------------------------------------------- api keys
export function ApiKeysView({ conn, account, onAvatar }) {
  const [keys, setKeys] = useState([]);
  const [keyName, setKeyName] = useState('');
  const [secret, setSecret] = useState('');

  const load = useCallback(async () => {
    try { const d = await api('/api/api-keys'); setKeys(d.keys || []); } catch (e) { setKeys([]); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const createKey = async () => {
    const name = (keyName || '').trim();
    if (!name) return;
    try {
      const d = await api('/api/api-keys', { method: 'POST', body: JSON.stringify({ name }) });
      setSecret(d.secret || '');
      setKeyName('');
      await load();
    } catch (e) { Alert.alert('Error', String(e.message || e)); }
  };
  const deleteKey = (k) => Alert.alert('Revoke API key?', k.name + ' will stop working immediately.', [
    { text: 'Cancel', style: 'cancel' },
    { text: 'Revoke', style: 'destructive', onPress: async () => { try { await api('/api/api-keys/' + encodeURIComponent(k.id), { method: 'DELETE' }); await load(); } catch (e) { Alert.alert('Could not revoke key', String(e.message || e)); } } },
  ]);

  return (
    <View style={W.screen}>
      <WebTopBar title="API Keys" showBack conn={conn} showSearch showNew={false}
        account={account} onAvatar={onAvatar} />
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: 30 }} showsVerticalScrollIndicator={false}>
        <View style={{ paddingHorizontal: 16, paddingTop: 10 }}>
          <View style={{ flexDirection: 'row', gap: 8, marginBottom: 10, alignItems: 'center' }}>
            <TextInput style={[W.rowInput, { flex: 1 }]} value={keyName} onChangeText={setKeyName} placeholder="Key name, e.g. My Script" placeholderTextColor={C.muted} />
            <Pressable onPress={createKey} style={[W.tlChip, { backgroundColor: C.solid }]}>
              <Text style={[W.tlChipT, { color: C.onSolid }]}>Create</Text>
            </Pressable>
          </View>
          {secret ? (
            <View style={[W.tlChip, { backgroundColor: C.panel2, marginBottom: 12 }]}>
              <Text selectable style={{ color: C.text, fontFamily: 'monospace', fontSize: 11 }}>{secret}</Text>
              <Text style={{ color: C.muted, fontSize: 10, marginTop: 4 }}>Copy this secret now. It is not shown again.</Text>
            </View>
          ) : null}
          <Text style={[W.section, { marginBottom: 8 }]}>Keys</Text>
          {!keys.length ? <Text style={W.mutedC}>No API keys yet.</Text> : (
            keys.map((k) => (
                <View key={k.id} style={W.tlRow}>
                <View style={[W.tlDot, { backgroundColor: k.active ? C.ok : C.bad }]} />
                <View style={{ flex: 1, minWidth: 0 }}>
                  <Text style={W.tlWho} numberOfLines={1}>{k.name}</Text>
                  <Text style={W.tlWhen}>{k.active ? 'Active' : 'Inactive'} · created {agoTime(k.created_at)}</Text>
                </View>
                <Pressable onPress={() => deleteKey(k)} style={W.tlChip}><Text style={[W.tlChipT,{color:C.bad}]}>Revoke</Text></Pressable>
              </View>
            ))
          )}
        </View>
      </ScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- plan helpers (module-local)
function auth_mod_plan_limits(plan) {
  // mirror of server PLANS; kept in sync with core/auth.py PLANS
  const P = {
    free: { label: 'Free', price_usd: 0, max_bots: 3, weekly_tokens: 50000 },
    starter: { label: 'Starter', price_usd: 2, max_bots: 10, weekly_tokens: 200000 },
    pro: { label: 'Pro', price_usd: 5, max_bots: 50, weekly_tokens: 1000000 },
    team: { label: 'Team', price_usd: 10, max_bots: 100, weekly_tokens: 5000000 },
    business: { label: 'Business', price_usd: 20, max_bots: 0, weekly_tokens: 20000000 },
  };
  return P[plan] || P.free;
}
function auth_mod_plan_label(plan) {
  const L = { free: 'Free', starter: 'Starter', pro: 'Pro', team: 'Team', business: 'Business' };
  return L[plan] || 'Free';
}
function auth_mod_all_plans() {
  return PLANS;
}

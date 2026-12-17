import React, { useEffect, useRef, useState, useCallback } from 'react';
import { SafeAreaProvider, useSafeAreaInsets } from 'react-native-safe-area-context';
import { Modal, View, Text, TextInput, Pressable, FlatList, StyleSheet, Linking, Alert, ScrollView, BackHandler } from 'react-native';
import { StatusBar as ExpoStatus } from 'expo-status-bar';
import { api, connectEvents, loadKey, saveConf, tryConf, clearConf, conf, cfgGet, K_SERVER, K_TOKEN, K_EMAIL, K_PASS, loginEmail, signupEmail, loginGoogle, authStatus, me, adminUsers, adminAccount, adminSettings, adminSetPlan, adminSetAdmin, approvalsCenter, approvalDecide, webSearch, imageUnderstand, imageGenerate, codeExecute, agentCollaborate, emailConfigure, emailPoll, emailCreateApprovals, documentUpload, browserNavigate, browserClick, browserType, browserScreenshot, agentMessage, agentMessages } from './src/session';
import { C } from './src/theme';
import { checkUpdate, installUpdate, openInstallPermissionSettings, applyOta, otaStatus, APP_VERSION, APP_CODE } from './src/updates';
import { lastError, send as reportNow, resend as resendLast, hydrate, note, noteOnce, breadcrumb } from './src/diag';
import { registerPush } from './src/pushReg';
import { BUILD_STAMP, OTA_CREATED, OTA_ID } from './src/build';
import { AuthModal, useDeviceBridgePoller } from './src/Connect';
import Chat from './src/Chat';
import ServerScreen from './src/ServerScreen';
import { TopBar, DashboardScreen, MarketplaceScreen, ApprovalsScreen, RoutinesScreen, FilesScreen, WalletScreen, PluginItemsScreen } from './src/Screens';
import { WebTopBar, setAppBackHandler, TabSheet, BotsList, HomeView, InboxView, ComputerView, TimelineView, ScreenView, SkillsView, LibraryView, UsageView, ActionLogView, SearchPalette, PlanScreen, AdminStatsScreen, AdminEngineeringScreen, AdminUsersScreen, AdminUserDetailScreen, AdminSettingsScreen, ApprovalCenterView, MuseProfileView, ConnectorsView, IdeasView, GoalsView, SpacesView, FinanceView, EmailConfigScreen, SearchScreen, ImageUnderstandScreen, ImageGenerateScreen, CodeExecuteScreen, AgentCollaborateScreen, AndroidBoxScreen, TABS, WorkHub, SwarmView, WorkflowView, AnalyticsView, WebhookView, HomeProxyView, MemoryView, AuditLogView, ApiKeysView, SmartControlView, NotificationsView, ProvidersView, ControlCentreView, AccountSecurityView } from './src/WebUI';
import { HomeConnectionView } from './src/HomeConnection';
import androidControl, { markReady } from './src/androidControl';
import { NavDrawer, BottomBar } from './src/uikit';
import * as FileSystem from 'expo-file-system/legacy';
import * as Sharing from 'expo-sharing';

export default function App() {
  return (
    <SafeAreaProvider>
      <ErrorBoundary>
        <ZbRoot />
      </ErrorBoundary>
    </SafeAreaProvider>
  );
}

// A render error anywhere in the tree must not kill the app: show a recover screen
// instead of a blank/force-close, and let the user get straight back to work.
class ErrorBoundary extends React.Component {
  constructor(props) { super(props); this.state = { err: null }; }
  static getDerivedStateFromError(err) { return { err }; }
  componentDidCatch(err, info) { console.log('ZerotheBot recovered from a UI error', err, info); }
  render() {
    if (this.state.err) {
      return (
        <View style={{ flex: 1, backgroundColor: C.bg, alignItems: 'center', justifyContent: 'center', padding: 26, gap: 10 }}>
          <Text style={{ fontSize: 42 }}>Tools</Text>
          <Text style={{ color: C.text, fontSize: 19, fontWeight: '800' }}>That screen hit a snag</Text>
          <Text style={{ color: C.muted, fontSize: 13, textAlign: 'center', lineHeight: 18 }}>
            {String((this.state.err && this.state.err.message) || this.state.err || 'Unknown error')}
          </Text>
          <Pressable onPress={() => this.setState({ err: null })}
            style={{ backgroundColor: C.solid, borderRadius: 999, paddingHorizontal: 24, paddingVertical: 12, marginTop: 8 }}>
            <Text style={{ color: C.onSolid, fontWeight: '800' }}>Try again</Text>
          </Pressable>
          <Text style={{ color: C.muted, fontSize: 11.5, textAlign: 'center' }}>
            Your Bots keep running on the server — nothing was lost.
          </Text>
        </View>
      );
    }
    return this.props.children;
  }
}

function ZbRoot() {
  // Signal to androidControl that the JS side is ready to receive calls
  markReady();
  const safeAreaInsets = useSafeAreaInsets();

  const [ready, setReady] = useState(false);
  const [signed, setSigned] = useState(false);
  useDeviceBridgePoller(signed);
  const [screen, setScreen] = useState('home');            // home chat inbox marketplace computer files skills routines plugins usage actionlog set
  const [fileStartPath, setFileStartPath] = useState('.');
  const [screenHistory, setScreenHistory] = useState([]);  // back-stack for hardware back button
  const screenRef = useRef(screen);
  const historyRef = useRef(screenHistory);
  screenRef.current = screen;
  historyRef.current = screenHistory;
  const [menuOpen, setMenuOpen] = useState(false);         // bottom tab sheet (web #tabs)
  const [compactNav, setCompactNav] = useState(false);
  const modalOpenRef = useRef(false);                      // any screen can set this when a sheet/modal is open

  // Keep one reliable route stack for hardware, chat and page-header back actions.
  const pushScreen = useCallback((k) => {
    const current = screenRef.current;
    if (!k || k === current) return;
    const nextHistory = [...(historyRef.current || []), current];
    historyRef.current = nextHistory;
    setScreenHistory(nextHistory);
    screenRef.current = k;
    setScreen(k);
  }, []);
  const backScreen = useCallback(() => {
    const h = historyRef.current || [];
    const current = screenRef.current;
    const prev = h.length ? h[h.length - 1] : 'home';
    const nextHistory = h.length ? h.slice(0, -1) : [];
    historyRef.current = nextHistory;
    setScreenHistory(nextHistory);
    screenRef.current = prev;
    if (prev !== current) setScreen(prev);
  }, []);
  useEffect(() => { setAppBackHandler(backScreen); return () => setAppBackHandler(null); }, [backScreen]);
  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      if (typeof modalOpenRef.current === 'function') { modalOpenRef.current(); modalOpenRef.current = false; return true; }
      if (modalOpenRef.current) { modalOpenRef.current = false; return true; }
      if (menuOpen) { setMenuOpen(false); return true; }
      if (historyRef.current.length || screenRef.current !== 'home') { backScreen(); return true; }
      return false;
    });
    return () => sub.remove();
  }, [menuOpen, backScreen]);
  const [bots, setBots] = useState([]);
  const [templates, setTemplates] = useState([]);
  const [busy, setBusy] = useState({});                    // bot_id -> {status, thread_id}
  const [apps, setApps] = useState([]);                    // pending approvals, server-wide
  const [approvals, setApprovals] = useState([]);          // Muse-style approval center items
  const [chat, setChat] = useState(null);                  // {bot, threadId, threads}
  const [groups, setGroups] = useState([]);                // group chats
  const [email, setEmail] = useState('');                  // account (avatar initials)
  const [meInfo, setMeInfo] = useState(null);              // /api/me: plan, is_admin, usage
  const [selectedAdminUser, setSelectedAdminUser] = useState(null);
  const [conn, setConn] = useState(false);                 // live-connection dot
  const [paletteOpen, setPaletteOpen] = useState(false);   // web ⌕ search palette
  const [screenBot, setScreenBot] = useState(null);        // Bot shown in the takeover screen
  const [newBotOpen, setNewBotOpen] = useState(false);     // New-bot sheet from the topbar ＋
  const lastRef = useRef(0);
  const evtRef = useRef(null);
  const chatHandler = useRef(null);
  const [upd, setUpd] = useState(null);                    // available update
  const [updState, setUpdState] = useState('idle');        // idle | checking | installing | failed
  const [updProgress, setUpdProgress] = useState(null);

  const runCheck = useCallback(async (quiet = true) => {
    if (!quiet) setUpdState('checking');
    const u = await checkUpdate();
    setUpd(u);
    if (!quiet) setUpdState(u ? 'idle' : 'idle');
    return u;
  }, []);

  useEffect(() => { if (ready) runCheck(true); }, [ready, runCheck]);

  // OTA first: a published JS bundle applies in this same launch (download,
  // then reload), so a fix reaches the phone without installing an APK.
  useEffect(() => {
    let done = false;
    const t = setTimeout(async () => {
      if (done) return;
      done = true;
      await applyOta();
    }, 1200);
    return () => clearTimeout(t);
  }, []);

  const doUpdate = useCallback(async () => {
    let u = upd;
    if (!u) {
      setUpdState('checking');
      u = await runCheck(true);
    }
    if (!u) {
      setUpdState('idle');
      Alert.alert('ZerotheBot updates', 'There is no newer APK available right now. Check your connection and try again.');
      return;
    }
    setUpdState('downloading');
    setUpdProgress(null);
    try {
      const how = await installUpdate(u, (progress) => {
        setUpdProgress(progress);
        setUpdState(progress.phase === 'downloaded' ? 'installing' : 'downloading');
      });
      if (how === 'permission_required') {
        setUpdState('permission');
        Alert.alert(
          'Allow ZerotheBot to install updates',
          'Android requires a one-time permission for apps installed outside the Play Store. Your APK is downloaded and saved. Open settings, allow installs from ZerotheBot, return here, and tap the update again.',
          [
            { text: 'Later', style: 'cancel' },
            { text: 'Open settings', onPress: async () => {
              try { await openInstallPermissionSettings(); }
              catch (e) { setUpdState('failed'); Alert.alert('Could not open Android settings', String(e.message || e)); }
            } },
          ],
        );
      } else if (how === 'installer_opened') {
        setUpdState('idle');
        setUpdProgress(null);
      } else {
        setUpdState('idle');
        setUpdProgress(null);
        Alert.alert('APK downloaded', 'Open the downloaded APK and follow Android’s install prompt to update ZerotheBot.');
      }
    } catch (e) {
      setUpdState('failed');
      Alert.alert('Could not update ZerotheBot', String((e && e.message) || 'The APK could not be downloaded or opened. Tap the update banner to retry.'));
    }
  }, [upd, runCheck]);

  useEffect(() => {
    let mounted = true;
    let finished = false;
    // SecureStore or a saved-server request can stall on a cold Android boot.
    // Never keep the native splash up indefinitely: show sign-in while restore
    // continues, then switch to the session if it succeeds.
    const fallback = setTimeout(() => {
      if (!mounted || finished) return;
      breadcrumb('boot fallback', 'showing sign-in while session restore continues');
      setReady(true);
    }, 2200);
    const timeoutValue = (ms, value) => new Promise((resolve) => setTimeout(() => resolve(value), ms));
    (async () => {
      breadcrumb('boot', APP_VERSION + ' ' + (OTA_ID || 'embedded'));
      try {
        try {
          const prev = await Promise.race([hydrate(), timeoutValue(500, null)]);
          if (prev) breadcrumb('previous error', prev.message);
        } catch (e) { /* diagnostic history is optional */ }
        await Promise.race([loadKey(), timeoutValue(1500, null)]);
        const values = await Promise.race([
          Promise.all([cfgGet(K_SERVER), cfgGet(K_TOKEN), cfgGet(K_EMAIL), cfgGet(K_PASS)]),
          timeoutValue(1500, [null, null, null, null]),
        ]);
        const [saved, tok, mail, pass] = values || [null, null, null, null];
        if (mounted && mail) setEmail(mail);
        if (saved && tok) {
          await saveConf(saved, tok, mail || undefined);
          try {
            await api('/api/bootstrap', { timeout: 8000 });
            if (mounted) setSigned(true);
            refresh();
            registerPush();
          } catch (e) {
            // A dead/expired session must not leave the app signed-in with no data.
            if (String(e.message || e) === 'Not authorized') await clearConf();
          }
        } else if (saved && mail && pass) {
          // Migrate older installs, but keep the login page available if storage
          // or the server is slow.
          try {
            const d = await Promise.race([loginEmail(saved, mail, pass), timeoutValue(8000, null)]);
            if (d) {
              await saveConf(saved, d.session || '', mail, d.session ? '' : pass);
              if (mounted) setSigned(true);
              refresh();
              registerPush();
            }
          } catch (e) { /* stale password: stay on the sign-in screen */ }
        }
      } catch (e) {
        noteOnce('boot-restore', 'startup', e, 'session restore');
      } finally {
        finished = true;
        clearTimeout(fallback);
        if (mounted) setReady(true);
      }
    })();
    return () => { mounted = false; clearTimeout(fallback); };
  }, []);

  // Load current account (plan, is_admin, usage) after sign-in.
  useEffect(() => { (async () => {
    if (!signed || meInfo) return;
    try { const m = await me(); setMeInfo(m); } catch (e) { /* me fails if not signed in yet */ }
  })(); }, [signed, meInfo]);

  // Clear the selected admin user when leaving the admin-user detail screen.
  useEffect(() => {
    if (screen !== 'admin-user') setSelectedAdminUser(null);
  }, [screen]);

  const sigRef = useRef({});
  const refresh = useCallback(async () => {
    try {
      const d = await api('/api/bootstrap');
      // Only commit state when the payload actually changed: bootstrap runs on
      // every socket event burst, and unconditional setState re-renders the
      // whole tree (the main-thread jank users feel as sticky taps).
      const sigOf = (arr, f) => (arr || []).map(f).join('|');
      const next = {
        bots: [d.bots || [], sigOf(d.bots, (b) => b.id + ':' + (b.updated_at || 0) + ':' + (b.paused ? 1 : 0) + (b.archived ? 1 : 0) + ':' + (b.name || '')), setBots],
        groups: [d.groups || [], sigOf(d.groups, (g) => g.id + ':' + (g.updated_at || 0)), setGroups],
        templates: [d.templates || [], sigOf(d.templates, (t) => t.id), setTemplates],
        apps: [d.approvals || [], sigOf(d.approvals, (a) => a.id + ':' + a.status), setApps],
      };
      for (const [key, [val, sig, setter]] of Object.entries(next)) {
        if (sigRef.current[key] !== sig) { sigRef.current[key] = sig; setter(val); }
      }
      if (d.last_event > lastRef.current) lastRef.current = d.last_event;
      try {
        const c = await approvalsCenter();
        const cApps = c.approvals || [];
        const csig = sigOf(cApps, (a) => a.id + ':' + a.status);
        if (sigRef.current.center !== csig) { sigRef.current.center = csig; setApprovals(cApps); }
      } catch (e) { /* ignore */ }
      const b = {};
      for (const [id, st] of Object.entries(d.status || {})) if (st && st.status && st.status !== 'idle') b[id] = st;
      const bsig = Object.entries(b).map(([id, st]) => id + ':' + st.status).sort().join('|');
      if (sigRef.current.busy !== bsig) { sigRef.current.busy = bsig; setBusy(b); }
    } catch (e) { noteOnce('bootstrap', 'net', e, 'bootstrap'); }
  }, []);

  // Debounced refresh: a busy bot fires many events in a burst, and each one
  // used to trigger a full /api/bootstrap round-trip. Coalesce them.
  const refreshTimer = useRef(null);
  const refreshSoon = useCallback(() => {
    if (refreshTimer.current) return;
    refreshTimer.current = setTimeout(() => { refreshTimer.current = null; refresh(); }, 400);
  }, [refresh]);

  const onEvent = useCallback((ev) => {
    // Socket callbacks are outside React: a throw here is uncaught and closes
    // the app, so keep the whole handler contained.
    try {
      if (!ev || typeof ev !== 'object') return;
      if (ev.id && ev.id > lastRef.current) lastRef.current = ev.id;
      if (ev.type === 'turn') {
        setBusy((prev) => {
          const o = { ...prev };
          if (['done', 'stopped', 'error', 'limit', 'skipped'].includes(ev.status)) delete o[ev.bot_id];
          else o[ev.bot_id] = { status: ev.status, thread_id: ev.thread_id };
          return o;
        });
      }
      if (ev.type === 'bots' || ev.type === 'groups' || ev.type === 'approval' || ev.type === 'notification') refreshSoon();
      if (['message', 'delta', 'delta_reset', 'turn', 'approval'].includes(ev.type)) chatHandler.current && chatHandler.current(ev);
    } catch (e) {
      note('event', e, 'app event ' + String(ev && ev.type));
    }
  }, [refreshSoon, chatHandler]);

  // one live connection for the whole app
  useEffect(() => {
    if (!signed) return undefined;
    evtRef.current = connectEvents({ since: lastRef.current, onEvent, onConn: setConn, onSince: () => {} });
    return evtRef.current;
  }, [signed, onEvent]);
  useEffect(() => { cfgGet('zt_compact_nav').then((v) => setCompactNav(v === '1')).catch(() => {}); }, []);

  const openBot = async (bot) => {
    // Open the chat immediately: the bot list already carries the main thread
    // id, so the screen appears at once instead of after a second round-trip.
    if (bot && bot.thread_id) {
      setChat({ bot, threadId: bot.thread_id, threads: [] });
      pushScreen('chat');
      try {
        const rows = await api('/api/bots/' + bot.id + '/threads');
        const main = rows.find((r) => r.main) || rows[0];
        setChat((c) => (c && c.bot && c.bot.id === bot.id
          ? { bot, threadId: (main && main.id) || c.threadId, threads: rows }
          : c));
      } catch (e) { /* the chat still works with the thread id we already had */ }
      return;
    }
    try {
      const rows = await api('/api/bots/' + bot.id + '/threads');
      const main = rows.find((r) => r.main) || rows[0];
      if (!main) return;
      setChat({ bot, threadId: main.id, threads: rows });
      pushScreen('chat');
    } catch (e) { /* ignore */ }
  };

  // Open a thread by id — group rows, search results and home cards use this
  // (a thread may belong to a Bot or a group chat without a single Bot).
  const openThreadBy = (tid, title, botId) => {
    if (!tid) return;
    if (botId && !((bots || []).find((b) => b.id === botId))) {
      // Stale card/notification: the Bot behind it is gone or belongs to
      // another account. Opening it used to land on "No such thread."
      Alert.alert('That task is no longer available', 'The Bot or chat behind it was removed. Pull to refresh Home or open Inbox.');
      return;
    }
    const bot = botId ? (((bots || []).find((b) => b.id === botId)) || { id: botId, name: title || 'Bot' }) : { name: title || 'Group chat' };
    setChat({ bot, threadId: tid, threads: [] });
    pushScreen('chat');
  };
  // OAuth return: server deep-links zerothebot://plugins/go?pid=...&bot=...&thread=...
  // when sign-in started from a Bot chat (Connect card). Land back in that chat.
  useEffect(() => {
    const handle = ({ url }) => {
      const s = String(url || '');
      if (!s.startsWith('zerothebot://plugins/go')) return;
      let botId = '', threadId = '';
      try {
        const q = s.slice(s.indexOf('?') + 1);
        const params = new URLSearchParams(q);
        botId = params.get('bot') || '';
        threadId = params.get('thread') || '';
      } catch (e) { /* ignore malformed link */ }
      if (threadId && botId) openThreadBy(threadId, 'Bot chat', botId);
      else if (botId) { const b = (bots || []).find((x) => x.id === botId); if (b) openBot(b); }
    };
    let sub = { remove: () => {} };
    try { sub = Linking.addEventListener('url', handle); } catch (e) { /* older RN */ }
    Linking.getInitialURL().then((u) => { if (u) handle({ url: u }); }).catch(() => {});
    return () => { try { sub.remove && sub.remove(); } catch (e) {} };
  }, [bots]);
  // Start a brand-new chat with a Bot: create the thread server-side, then
  // point the chat screen at it with a fresh threads list.
  const newChatFor = useCallback(async (bot) => {
    if (!bot || !bot.id) return;
    try {
      const d = await api('/api/bots/' + bot.id + '/threads', { method: 'POST', body: JSON.stringify({}) });
      const tid = d.id || d.thread_id || d.tid || '';
      if (!tid) throw new Error('The server did not return the new chat.');
      const rows = await api('/api/bots/' + bot.id + '/threads').catch(() => []);
      setChat((c) => ({ bot: (c && c.bot) || bot, threadId: tid, threads: rows }));
    } catch (e) { Alert.alert('Could not start a new chat', String(e.message || e)); }
  }, []);

  // Re-fetch this Bot's threads after a rename so the drawer shows the new title.
  const refreshThreads = useCallback(async () => {
    if (!chat || !chat.bot || !chat.bot.id) return;
    try {
      const rows = await api('/api/bots/' + chat.bot.id + '/threads');
      setChat((c) => (c ? { ...c, threads: rows } : c));
    } catch (e) { /* the drawer still shows the old titles until it reopens */ }
  }, [chat]);

  // Undo overlay back: return to whatever screen was under it.
  const popScreen = backScreen;
  const unhideBot = async (b) => {
    try { await api('/api/bots/' + b.id, { method: 'PUT', body: JSON.stringify({ hidden: false }) }); await refresh(); }
    catch (e) { /* ignore */ }
  };
  const takeScreen = (botId) => {
    const b = ((bots || []).find((x) => x.id === botId)) || { id: botId, name: 'Bot' };
    setScreenBot(b);
    pushScreen('screen');
  };

  const newBot = async (name, job, emoji) => {
    // Never swallow creation failures: the modal used to close and the user
    // believed the Bot existed while nothing was created (e.g. Free-plan
    // 3-Bot limit returns 403 -- QA-verified in emulator).
    try { await api('/api/bots', { method: 'POST', body: JSON.stringify({ name, job, emoji }) }); await refresh(); return true; }
    catch (e) { Alert.alert('Could not create that Bot', String(e.message || e)); return false; }
  };

  // Hiring a template gives the Bot its job, instructions and the connectors it
  // needs (Gmail, GitHub…), then drops you straight into its chat.
  const hireBot = async (templateId, name) => {
    try {
      const b = await api('/api/bots/from_template', { method: 'POST', body: JSON.stringify({ template: templateId, name: name || undefined }) });
      await refresh();
      if (b && b.id) await openBot(b);
      return b;
    } catch (e) {
      Alert.alert('Could not hire that Bot', String(e.message || e));
      return null;
    }
  };

  const decideApp = async (a, approve, remember, answer) => {
    setApps((cur) => cur.filter((x) => x.id !== a.id));
    const body = { approve, remember };
    if (answer) body.answer = answer;
    try { await api('/api/approvals/' + a.id + '/decide', { method: 'POST', body: JSON.stringify(body) }); } catch (e) { /* ignore */ }
    refresh();
  };
  const [botModal, setBotModal] = useState(null);          // bot open in settings sheet

  // Chats tab: most recent chat, else the first Bot's main thread
  const openChatTab = useCallback(() => {
    if (chat && chat.threadId) pushScreen('chat');
    else if (bots.length) openBot(bots[0]);
    else pushScreen('bots');
  }, [chat, bots, openBot]);
  const openChatTabRef = useRef(null);
  useEffect(() => { openChatTabRef.current = openChatTab; }, [openChatTab]);
  const go = useCallback((k) => {
    setMenuOpen(false);
    if (k === 'signout') { clearConf(); setSigned(false); }
    else if (k === 'chat') openChatTabRef.current && openChatTabRef.current();
    else pushScreen(k);
  }, []);

  const menuProps = {
    open: menuOpen,
    inboxBadge: apps.length + approvals.length,
    tab: screen,
    onGo: go,
    onClose: () => setMenuOpen(false),
    isAdmin: !!(meInfo && meInfo.is_admin),
  };
  const drawerProps = {
    ...menuProps,
    account: (email || '').split('@')[0] || 'Profile',
    email: email || '',
  };
  const navBadge = apps.length + approvals.length;

  if (!ready) return null;
  if (!signed) return (
    <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
      <Login onDone={() => { historyRef.current = []; screenRef.current = 'bots'; setSigned(true); setScreenHistory([]); setScreen('bots'); refresh(); registerPush(); }} />
    </Shell>
  );

  if (screen === 'chat' && chat) return (
    <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
      <Chat
        key={chat.threadId}
        thread={{ id: chat.threadId }}
        threads={chat.threads}
        botId={chat.bot.id}
        approvalMode={chat.bot.approval_mode || 'ask'}
        botName={chat.bot.name}
        onSwitch={(tid) => setChat(c => ({ ...c, threadId: tid }))}
        onNewChat={() => newChatFor(chat.bot)}
        onThreadsRefresh={refreshThreads}
        onBack={() => { popScreen(); }}
        onGoSkills={() => pushScreen('skills')}
        onEvent={chatHandler}
        onMenu={() => setMenuOpen(true)}
        modalOpenRef={modalOpenRef}
      />
      <NavDrawer {...drawerProps} />
    </Shell>
  );

  if (screen === 'plugins') return (
    <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
      <ConnectorsView conn={conn} account={email} onAvatar={() => setMenuOpen(true)} returnBot={(chat && chat.bot && chat.bot.id) || ''} returnThread={(chat && chat.threadId) || ''} />
      <NavDrawer {...drawerProps} />
      <BottomBar screen={screen} onGo={go} badge={navBadge} onMore={() => setMenuOpen(true)}
        bottomInset={Math.max(safeAreaInsets.bottom || 0, 48)} compact={compactNav} />
    </Shell>
  );

  // Main screens: grouped nav drawer (avatar/onMenu) + persistent bottom bar.
  const menuBlock = (
    <React.Fragment>
      <NavDrawer {...drawerProps} />
      {/* SearchPalette must live here (every screen's shared block): it was
          only mounted in the default Bots case, so the header search button
          on Home (and every other screen) set paletteOpen with nothing
          rendered -- a dead tap (QA-verified in emulator). */}
      {paletteOpen && (
        <SearchPalette
          onClose={() => setPaletteOpen(false)}
          onOpenBot={openBot}
          onOpenThread={openThreadBy}
          onGoView={(k) => pushScreen(k)}
        />
      )}
      <BottomBar screen={screen} onGo={go} badge={navBadge} onMore={() => setMenuOpen(true)}
        bottomInset={Math.max(safeAreaInsets.bottom || 0, 48)} compact={compactNav} />
    </React.Fragment>
  );

  switch (screen) {
    case 'dash': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <DashboardScreen onMenu={() => setMenuOpen(true)} bots={bots} approvals={apps} working={Object.keys(busy).length} />
        {menuBlock}
      </Shell>
    );
    case 'market': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <MarketplaceScreen onMenu={() => setMenuOpen(true)} onRefresh={refresh} onHired={openBot} />
        {menuBlock}
      </Shell>
    );
    case 'gmail': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <PluginItemsScreen onMenu={() => setMenuOpen(true)} pluginId="gmail" title="Gmail" />
        {menuBlock}
      </Shell>
    );
    case 'routines': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <RoutinesScreen onMenu={() => setMenuOpen(true)} />
        {menuBlock}
      </Shell>
    );
    case 'files': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <FilesScreen onMenu={() => setMenuOpen(true)} initialPath={fileStartPath} />
        {menuBlock}
      </Shell>
    );
    case 'library': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <LibraryView bots={bots} conn={conn} account={email} onAvatar={() => setMenuOpen(true)} onOpenFile={(p) => { const path = String(p || ''); const parent = path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : '.'; setFileStartPath(parent || '.'); pushScreen('files'); }} />
        {menuBlock}
      </Shell>
    );
    case 'server': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <ServerScreen onMenu={() => setMenuOpen(true)} />
        {menuBlock}
      </Shell>
    );
    case 'wallet': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <WalletScreen onMenu={() => setMenuOpen(true)} bots={bots} />
        {menuBlock}
      </Shell>
    );
    case 'set': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <Settings compactNav={compactNav} onCompactNav={async (v) => { setCompactNav(v); await cfgSet('zt_compact_nav', v ? '1' : '0'); }} onOut={async () => { await clearConf(); setSigned(false); }} onCheck={runCheck} onPlug={() => pushScreen('plugins')} onMenu={() => setMenuOpen(true)} onServer={() => pushScreen('server')} modalOpenRef={modalOpenRef} />
        {menuBlock}
      </Shell>
    );
    case 'inbox': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <InboxView bots={bots} apps={apps} decide={(a, ap) => decideApp(a, ap, false)} onScreen={(bid) => takeScreen(bid)} onGoView={pushScreen} onOpenThread={openThreadBy} conn={conn} account={email} onAvatar={() => setMenuOpen(true)} />
        {menuBlock}
      </Shell>
    );
    case 'home': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <HomeView bots={bots} busy={busy} apps={apps} onOpen={openBot} onOpenThread={openThreadBy} conn={conn}
          account={email} onAvatar={() => setMenuOpen(true)} onSearch={() => setPaletteOpen(true)}
          onBack={() => { popScreen(); }} onGoView={pushScreen} />
        {menuBlock}
      </Shell>
    );
    case 'work': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <WorkHub onMenu={() => setMenuOpen(true)} onGo={pushScreen} />
        {menuBlock}
      </Shell>
    );
    case 'computer': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <ComputerView bots={bots} busy={busy} conn={conn} account={email} onAvatar={() => setMenuOpen(true)} onScreen={takeScreen} />
        {menuBlock}
      </Shell>
    );
    case 'control': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <SmartControlView conn={conn} account={email} onAvatar={() => setMenuOpen(true)} />
        {menuBlock}
      </Shell>
    );
    case 'controlCenter': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <ControlCentreView conn={conn} account={email} onAvatar={() => setMenuOpen(true)} bots={bots} busy={busy} />
        {menuBlock}
      </Shell>
    );
    case 'timeline': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <TimelineView bots={bots} busy={busy} conn={conn} account={email} onAvatar={() => setMenuOpen(true)} onScreen={takeScreen} />
        {menuBlock}
      </Shell>
    );
    case 'swarm': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <SwarmView bots={bots} busy={busy} conn={conn} account={email} onAvatar={() => setMenuOpen(true)} onScreen={takeScreen} />
        {menuBlock}
      </Shell>
    );
    case 'workflow': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <WorkflowView bots={bots} conn={conn} account={email} onAvatar={() => setMenuOpen(true)} />
        {menuBlock}
      </Shell>
    );
    case 'analytics': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <AnalyticsView bots={bots} conn={conn} account={email} onAvatar={() => setMenuOpen(true)} />
        {menuBlock}
      </Shell>
    );
    case 'webhooks': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <WebhookView conn={conn} account={email} onAvatar={() => setMenuOpen(true)} />
        {menuBlock}
      </Shell>
    );
    case 'homeproxy': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <HomeConnectionView bots={bots} conn={conn} account={email} onAvatar={() => setMenuOpen(true)} />
        {menuBlock}
      </Shell>
    );
    case 'memory': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <MemoryView bots={bots} conn={conn} account={email} onAvatar={() => setMenuOpen(true)} onOpenThread={openThreadBy} />
        {menuBlock}
      </Shell>
    );
    case 'audit': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <AuditLogView conn={conn} account={email} onAvatar={() => setMenuOpen(true)} bots={bots} />
        {menuBlock}
      </Shell>
    );
    case 'notifications': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <NotificationsView conn={conn} account={email} onAvatar={() => setMenuOpen(true)} onOpenThread={openThreadBy} />
        {menuBlock}
      </Shell>
    );
    case 'providers': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <ProvidersView conn={conn} account={email} onAvatar={() => setMenuOpen(true)} />
        {menuBlock}
      </Shell>
    );
    case 'account': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <AccountSecurityView conn={conn} account={email} bots={bots} onAvatar={() => setMenuOpen(true)} onGoView={pushScreen} onSignOut={async () => { await clearConf(); setSigned(false); }} />
        {menuBlock}
      </Shell>
    );
    case 'apiKeys': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <ApiKeysView conn={conn} account={email} onAvatar={() => setMenuOpen(true)} />
        {menuBlock}
      </Shell>
    );
    case 'screen': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <ScreenView bot={screenBot || { id: '', name: 'Bot' }} onClose={popScreen} onHandback={popScreen} />
        {menuBlock}
      </Shell>
    );
    case 'skills': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <SkillsView bots={bots} conn={conn} account={email} onAvatar={() => setMenuOpen(true)} onOpenThread={openThreadBy} />
        {menuBlock}
      </Shell>
    );
    case 'usage': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <UsageView conn={conn} account={email} onAvatar={() => setMenuOpen(true)} />
        {menuBlock}
      </Shell>
    );
    case 'actionlog': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <ActionLogView bots={bots} conn={conn} account={email} onAvatar={() => setMenuOpen(true)} />
        {menuBlock}
      </Shell>
    );
    case 'marketplace': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <MarketplaceScreen onMenu={() => setMenuOpen(true)} onRefresh={refresh} onHired={openBot} />
        {menuBlock}
      </Shell>
    );
    case 'plan': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <PlanScreen me={meInfo} onUpgrade={async (p) => {
          if (!meInfo) return;
          await adminSetPlan(meInfo.email, p);
          setMeInfo((prev) => prev ? { ...prev, plan: p } : null);
          refresh();
        }} />
        {menuBlock}
      </Shell>
    );
    case 'connectors': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <ConnectorsView conn={conn} account={email} onAvatar={() => setMenuOpen(true)} returnBot={(chat && chat.bot && chat.bot.id) || ''} returnThread={(chat && chat.threadId) || ''} />
        {menuBlock}
      </Shell>
    );
    case 'ideas': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <IdeasView conn={conn} account={email} onAvatar={() => setMenuOpen(true)} />
        {menuBlock}
      </Shell>
    );
    case 'goals': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <GoalsView conn={conn} account={email} onAvatar={() => setMenuOpen(true)} onOpenThread={openThreadBy} />
        {menuBlock}
      </Shell>
    );
    case 'spaces': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <SpacesView conn={conn} account={email} onAvatar={() => setMenuOpen(true)} onOpenThread={openThreadBy} />
        {menuBlock}
      </Shell>
    );
    case 'finance': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <FinanceView conn={conn} account={email} onAvatar={() => setMenuOpen(true)} />
        {menuBlock}
      </Shell>
    );
    case 'email': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <EmailConfigScreen conn={conn} account={email} onAvatar={() => setMenuOpen(true)} />
        {menuBlock}
      </Shell>
    );
    case 'search': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <SearchScreen conn={conn} account={email} onAvatar={() => setMenuOpen(true)} onOpenBot={(id) => { const b = (bots || []).find((x) => x.id === id); if (b) openBot(b); }} onOpenThread={openThreadBy} onGoView={pushScreen} onOpenFile={(p) => { const path = String(p || ''); const parent = path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : '.'; setFileStartPath(parent || '.'); pushScreen('files'); }} />
        {menuBlock}
      </Shell>
    );
    case 'image': return meInfo && meInfo.plan === 'pro' || meInfo && meInfo.plan === 'team' || meInfo && meInfo.plan === 'business' ? (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <ImageGenerateScreen conn={conn} account={email} onAvatar={() => setMenuOpen(true)} />
        {menuBlock}
      </Shell>
    ) : (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <View style={{ paddingHorizontal: 16, paddingTop: 20 }}>
          <Text style={{ color: C.text, fontSize: 20, fontWeight: '800' }}>Pro Plan Required</Text>
          <Text style={W.museSub} marginTop={8}>Image generation is available on Pro ($5/mo), Team ($10/mo), and Business ($20/mo) plans.</Text>
          <Pressable onPress={() => pushScreen('plan')} style={[W.wideBlack, { marginTop: 16 }]}>
            <Text style={{ color: '#fff', fontWeight: '800' }}>Upgrade to Pro</Text>
          </Pressable>
        </View>
        {menuBlock}
      </Shell>
    );
    case 'code': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <CodeExecuteScreen conn={conn} account={email} onAvatar={() => setMenuOpen(true)} />
        {menuBlock}
      </Shell>
    );
    case 'collab': return meInfo && meInfo.bots_count >= 2 ? (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <AgentCollaborateScreen conn={conn} account={email} onAvatar={() => setMenuOpen(true)} onOpenThread={openThreadBy} />
        {menuBlock}
      </Shell>
    ) : (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <View style={{ paddingHorizontal: 16, paddingTop: 20 }}>
          <Text style={{ color: C.text, fontSize: 20, fontWeight: '800' }}>Multi-Agent Collaboration</Text>
          <Text style={W.museSub} marginTop={8}>Create at least 2 bots first, then agents can collaborate on tasks together.</Text>
          <Pressable onPress={() => pushScreen('bots')} style={[W.wideBlack, { marginTop: 16 }]}>
            <Text style={{ color: '#fff', fontWeight: '800' }}>Create Bots</Text>
          </Pressable>
        </View>
        {menuBlock}
      </Shell>
    );
    case 'android': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <AndroidBoxScreen conn={conn} account={email} onAvatar={() => setMenuOpen(true)} />
        {menuBlock}
      </Shell>
    );
    case 'approvals': return (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <ApprovalCenterView conn={conn} account={email} onAvatar={() => setMenuOpen(true)} onOpenThread={openThreadBy} />
        {menuBlock}
      </Shell>
    );
    case 'admin': return meInfo && meInfo.is_admin ? (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <AdminStatsScreen onRefresh={() => { setMeInfo(null); /* force reload on next render */ }} onOpenEngineering={() => pushScreen('admin-engineering')} />
        {menuBlock}
      </Shell>
    ) : null;
    case 'admin-engineering': return meInfo && meInfo.is_admin ? (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <AdminEngineeringScreen onOpenBot={async (bot) => { await refresh(); await openBot(bot); }} />
        {menuBlock}
      </Shell>
    ) : null;
    case 'admin-users': return meInfo && meInfo.is_admin ? (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <AdminUsersScreen onSetPlan={async (email, plan) => {
          await adminSetPlan(email, plan);
          setMeInfo(null); // reload
        }} onSetAdmin={async (email, isAdmin) => {
          await adminSetAdmin(email, isAdmin);
          setMeInfo(null);
        }} onOpenUser={(u) => { setSelectedAdminUser(u); pushScreen('admin-user'); }} />
        {menuBlock}
      </Shell>
    ) : null;
    case 'admin-user': return meInfo && meInfo.is_admin ? (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <AdminUserDetailScreen user={selectedAdminUser} onSetPlan={async (email, plan) => {
          await adminSetPlan(email, plan);
          setMeInfo(null);
        }} onSetAdmin={async (email, isAdmin) => {
          await adminSetAdmin(email, isAdmin);
          setMeInfo(null);
        }} />
        {menuBlock}
      </Shell>
    ) : null;
    case 'admin-settings': return meInfo && meInfo.is_admin ? (
      <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
        <AdminSettingsScreen onRefresh={() => { setMeInfo(null); }} />
        {menuBlock}
      </Shell>
    ) : null;
    default: break;
  }

  return (
    <Shell upd={upd} onUpd={doUpdate} updState={updState} updProgress={updProgress}>
      <BotsList
        bots={bots} groups={groups} templates={templates} busy={busy}
        onOpen={openBot}
        onOpenGroup={(g) => openThreadBy(g.thread_id || g.id, g.name, null)}
        onHire={hireBot}
        onNew={() => setNewBotOpen(true)}
        onDecideHidden={unhideBot}
        onBotLong={setBotModal}
        conn={conn} account={email}
        onAvatar={() => setMenuOpen(true)}
        onSearch={() => setPaletteOpen(true)}
      />
      {!!newBotOpen && (
        <NewBotModal
          templates={templates}
          onDone={async (nm, j, em) => { if (!nm) { setNewBotOpen(false); return; } const ok = await newBot(nm, j, em); if (ok) setNewBotOpen(false); }}
          onHire={(tid, nm) => { setNewBotOpen(false); hireBot(tid, nm); }}
        />
      )}
      {!!botModal && <BotModal bot={botModal} onClose={() => setBotModal(null)} onOpenMailbox={(tid) => { setBotModal(null); openThreadBy(tid, botModal.name + ' email', botModal.id); }} onOpenConnectors={() => { setBotModal(null); pushScreen('plugins'); }} onCloseSaved={() => { setBotModal(null); refresh(); }} onBotDeleted={(bid) => { setBotModal(null); setScreen('bots'); refresh(); }} />}
      {menuBlock}
    </Shell>
  );
}

function Shell({ children, upd, onUpd, updState, updProgress }) {
  const insets = useSafeAreaInsets();
  const busy = updState === 'checking' || updState === 'downloading' || updState === 'installing';
  const progress = updProgress && Number.isFinite(updProgress.percent) ? ` ${updProgress.percent}%` : '';
  const version = upd && upd.version ? upd.version : '';
  const label = updState === 'checking' ? 'Checking for updates…'
    : updState === 'downloading' ? `Downloading ZerotheBot ${version}…${progress}`
    : updState === 'installing' ? `Opening Android installer for ${version}…`
    : updState === 'permission' ? `Update ${version} downloaded — tap to continue`
    : updState === 'failed' ? `Update ${version} failed — tap to retry`
    : `Update available: ZerotheBot ${version} — tap to download and install`;
  return (
    <View style={{ flex: 1, backgroundColor: C.bg }}>{children}
      {!!upd && (
        <Pressable onPress={onUpd} style={[sh.banner, { paddingBottom: 12 + (insets.bottom || 0), opacity: busy ? 0.75 : 1 }]} disabled={busy} accessibilityRole="button" accessibilityLabel={label}>
          <Text style={sh.bannerT}>{label}</Text>
        </Pressable>
      )}
      <ExpoStatus style="light" />
    </View>
  );
}

// ----------------------------------------------------------------- login
function Login({ onDone }) {
  const [base, setBase] = useState('https://8765-agquljzsz7k42vgoenj7qr6fim.instabox.tech');
  const [mail, setMail] = useState('');
  const [pass, setPass] = useState('');
  const [pass2, setPass2] = useState('');            // signup: confirm password
  const [err, setErr] = useState('');
  const [go, setGo] = useState(false);
  const [signup, setSignup] = useState(false);       // signup mode vs sign-in mode
  const [needsSetup, setNeedsSetup] = useState(null); // null = checking, true = no account yet, false = account exists
  const [ov, setOv] = useState(null);
  const gDone = useRef(false);
  const baseRef = useRef(base);
  baseRef.current = base;

  // Check whether the server already has an account, so we show signup or sign-in accordingly.
  useEffect(() => {
    (async () => {
      try {
        const st = await authStatus(base);
        setNeedsSetup(!!st.needs_setup);
      } catch (e) { /* if we can't reach the server, default to sign-in mode */ }
    })();
  }, [base]);

  const save = async () => {
    setErr(''); setGo(true);
    try {
      if (signup) {
        const d = await signupEmail(base, mail, pass);
        await saveConf(base, d.session || '', mail, d.session ? '' : pass);
      } else {
        const d = await loginEmail(base, mail, pass);
        await saveConf(base, d.session || '', mail, d.session ? '' : pass);
      }
      onDone();
    }
    catch (e) { setErr(e.message || 'Could not connect.'); }
    setGo(false);
  };
  const google = () => {
    setErr('');
    const b = String(base || '').replace(/\/+$/, '');
    if (!/^https?:\/\/.+/.test(b)) { setErr('Enter the server address first.'); return; }
    gDone.current = false;
    Linking.openURL(b + '/auth/google-app/start').catch((e) => setErr('Could not open the browser: ' + (e.message || e)));
  };
  const finishGoogle = async (tok, email) => {
    setOv(null);
    const b = String(baseRef.current || '').replace(/\/+$/, '');
    try {
      if (String(tok).includes('.')) {
        // google-app flow: the server verified + bound the owner; tok IS the session
        await saveConf(b, tok, email || '', '');
        onDone();
        return;
      }
      const d = await loginGoogle(b, tok);
      await saveConf(b, d.session, d.email || email || '', '');   // session token, no password
      onDone();
    } catch (e) { setErr(e.message || 'Google sign-in failed.'); }
  };
  useEffect(() => {
    const handle = ({ url }) => {
      const s = String(url || '');
      const m = s.match(/[?&]tok=([^&]+)/);
      if (!m || gDone.current) return;
      gDone.current = true;
      const em = s.match(/[?&]email=([^&]+)/);
      const email = em ? decodeURIComponent(em[1]) : '';
      if (email) setMail(email);
      finishGoogle(decodeURIComponent(m[1]), email);
    };
    let sub = { remove: () => {} };
    try { sub = Linking.addEventListener('url', handle); } catch (e) { /* older RN */ }
    Linking.getInitialURL().then((u) => handle({ url: u })).catch(() => {});
    (async () => {
      const s = await cfgGet(K_SERVER), m = await cfgGet(K_EMAIL);
      if (s) setBase(s);
      if (m) setMail(m);
    })();
    return () => sub.remove && sub.remove();
  }, []);
  const ready = signup
    ? (!!mail.trim() && !!pass && !!pass2 && pass === pass2)
    : (!!mail.trim() && !!pass);
  return (
    <View style={lg.screen}>
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={lg.wrap} showsVerticalScrollIndicator={false}>
        <View style={lg.card}>
          <View style={lg.blobField} pointerEvents="none">
            <View style={[lg.bf, lg.bfGreen]} />
            <View style={[lg.bf, lg.bfOrange]} />
            <View style={[lg.bf, lg.bfRed]} />
            <View style={[lg.bf, lg.bfBlue]} />
            <View style={[lg.bf, lg.bfPink]} />
          </View>
          <View style={lg.inner}>
            <Text style={lg.h1}>ZerotheBot</Text>
            <Text style={lg.cap}>{signup ? 'Create your account.' : 'Sign in to your account.'}</Text>
            <Text style={l.lbl}>Email</Text>
            <TextInput style={l.inl} value={mail} autoCapitalize="none" autoCorrect={false} keyboardType="email-address" onChangeText={setMail} />
            <Text style={l.lbl}>Password</Text>
            <TextInput style={l.inl} value={pass} secureTextEntry onChangeText={setPass} />
            {signup && (
              <>
                <Text style={l.lbl}>Confirm password</Text>
                <TextInput style={l.inl} value={pass2} secureTextEntry onChangeText={setPass2} />
              </>
            )}
            {!!err && <Text style={l.err}>{err}</Text>}
            <Pressable onPress={save} disabled={!ready || go} style={({ pressed }) => [lg.btn, !ready && { opacity: .5 }, pressed && { opacity: .9 }]}>
              <Text style={lg.btnT}>{go ? 'Checking…' : (signup ? 'Create account' : 'Sign in')}</Text>
            </Pressable>
            <View style={lg.divider}>
              <View style={lg.dline} />
              <Text style={lg.dt}>or</Text>
              <View style={lg.dline} />
            </View>
            <Pressable onPress={google} disabled={go} style={({ pressed }) => [lg.google, pressed && { opacity: .9 }]}>
              <Text style={lg.gIcon}>G</Text>
              <Text style={lg.googleT}>Continue with Google</Text>
            </Pressable>
            <Pressable onPress={() => { setSignup(!signup); setErr(''); }} hitSlop={8}>
              <Text style={[lg.cap, { textDecorationLine: 'underline', marginHorizontal: 0, marginBottom: 0 }]}>{signup ? 'Already have an account? Sign in' : 'New here? Create an account'}</Text>
            </Pressable>
            <Text style={[lg.cap, { fontSize: 11.5, marginHorizontal: 0, marginBottom: 0 }]}>One time per install — from then on the app keeps you signed in across updates.</Text>
          </View>
        </View>
      </ScrollView>
      {ov && (
        <AuthModal
          o={{ url: ov, auto: false, name: 'Google', title: 'Sign in with Google' }}
          onClose={() => setOv(null)}
        />
      )}
    </View>
  );
}
function NewBotModal({ onDone, onHire, templates }) {
  const [name, setName] = useState('');
  const [job, setJob] = useState('');
    const [em, setEm] = useState('??');
  const [tpl, setTpl] = useState(null);
  const EMOJIS = ['??', '??', '??', '??', '??', '??', '???', '?', '??', '??', '??', '??'];
  const picked = (templates || []).find((t) => t.id === tpl) || null;
  const ready = picked ? true : !!name.trim();
  return (
    <View style={m.scrim}>
      <View style={m.modal}>
        <Text style={l.h2}>New Bot</Text>
        <Text style={l.lbl}>Start from</Text>
        <ScrollView keyboardShouldPersistTaps="handled" horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 8, paddingVertical: 2, paddingRight: 8 }}>
          <Pressable onPress={() => setTpl(null)} style={[m.chip, !tpl && m.chipOn]}>
            <Text style={{ fontSize: 15 }}>?</Text>
            <Text style={[m.chipT, !tpl && m.chipTOn]}>Blank</Text>
          </Pressable>
          {(templates || []).map((t) => (
            <Pressable key={t.id} onPress={() => { setTpl(t.id); if (!name.trim()) setName(''); }} style={[m.chip, tpl === t.id && m.chipOn]}>
              <Text style={{ fontSize: 15 }}>{t.emoji || '??'}</Text>
              <Text style={[m.chipT, tpl === t.id && m.chipTOn]} numberOfLines={1}>{t.name}</Text>
            </Pressable>
          ))}
        </ScrollView>

        {picked ? (
          <ScrollView keyboardShouldPersistTaps="handled" style={{ maxHeight: 240 }} nestedScrollEnabled>
            <Text style={l.lbl}>Name (optional)</Text>
            <TextInput style={l.inl} value={name} onChangeText={setName} placeholder={picked.name} placeholderTextColor={C.muted} />
            <Text style={[l.cap, { marginTop: 8 }]}>{picked.blurb || picked.job}</Text>
            {!!(picked.grants || []).length && (
              <Text style={l.cap}>Asks for: {picked.grants.join(', ')} — connect them in the Plugins Hub, then grant them to this Bot.</Text>
            )}
            {!!(picked.skills || []).length && <Text style={l.cap}>Ships with skills: {picked.skills.join(', ')}</Text>}
          </ScrollView>
        ) : (
          <>
            <Text style={l.lbl}>Name</Text>
            <TextInput style={l.inl} value={name} onChangeText={setName} placeholder="Inbox" placeholderTextColor={C.muted} />
            <Text style={l.lbl}>What it does</Text>
            <TextInput style={[l.inl, { minHeight: 60 }]} value={job} multiline onChangeText={setJob} placeholder="Triage email every morning" placeholderTextColor={C.muted} />
            <Text style={[l.lbl, { marginTop: 4 }]}>Avatar</Text>
            <View style={m.emojiRow}>
              {EMOJIS.map((e) => (
                <Pressable key={e} onPress={() => setEm(e)} style={[m.emojiB, e === em && m.emojiOn]}><Text style={{ fontSize: 20 }}>{e}</Text></Pressable>
              ))}
            </View>
          </>
        )}

        <View style={{ flexDirection: 'row', gap: 10, marginTop: 6 }}>
          <Pressable onPress={() => onDone(null)} style={[l.btn, { flex: 1, backgroundColor: C.panel2, borderWidth: 1, borderColor: C.line }]}><Text style={[l.btnT, { color: C.text }]}>Cancel</Text></Pressable>
          <Pressable
            onPress={() => (picked ? onHire(picked.id, name.trim()) : onDone(name.trim(), job.trim(), em))}
            disabled={!ready}
            style={[l.btn, { flex: 1, opacity: ready ? 1 : .5 }]}>
            <Text style={l.btnT}>{picked ? 'Hire' : 'Create'}</Text>
          </Pressable>
        </View>
      </View>
    </View>
  );
}

// ----------------------------------------------------------------- bot settings
function BotModal({ bot, onClose, onOpenMailbox, onOpenConnectors, onCloseSaved, onBotDeleted }) {
  const [em, setEm] = useState(bot.emoji || '🤖');
  const [nm, setNm] = useState(bot.name || '');
  const [job, setJob] = useState(bot.job || '');
  const [instr, setInstr] = useState(bot.instructions || '');
  const [prof, setProf] = useState(bot.profile || '');
  const [mdl, setMdl] = useState(bot.model || '');
  const [paused, setPaused] = useState(!!bot.paused);
  const [profs, setProfs] = useState([]);              // provider rows for the model picker
  const [mems, setMems] = useState(null);
  const [memAdd, setMemAdd] = useState('');
  const [saving, setSaving] = useState(false);
  const [packageBusy, setPackageBusy] = useState(false);
  const [mailboxState, setMailboxState] = useState(null);
  const [mailboxBusy, setMailboxBusy] = useState(false);
  const [mailboxDrafts, setMailboxDrafts] = useState([]);
  const [draftsBusy, setDraftsBusy] = useState(false);
  const [activeDraft, setActiveDraft] = useState(null);
  const [draftSaving, setDraftSaving] = useState(false);
  const [stepLimit, setStepLimit] = useState(bot.step_limit == null ? '0' : String(bot.step_limit));
  const [approvalMode, setApprovalMode] = useState(bot.approval_mode || 'ask');
  const [grants, setGrants] = useState(null);          // ["plugin:gmail", "mcp:fs", …]
  const [tools, setTools] = useState([]);             // {key,label,sub}
  const [grantBusy, setGrantBusy] = useState('');
  const loadMem = useCallback(async () => {
    try { const d = await api('/api/bots/' + bot.id + '/memory'); setMems(Array.isArray(d) ? d : (d.items || [])); }
    catch (e) { setMems([]); }
  }, [bot.id]);
  // A Bot only sees a connector's tools after it is granted to that Bot — the
  // desktop has this switch, the phone used to skip it, so connected apps looked dead.
  const loadTools = useCallback(async () => {
    try {
      const [b, pl, mc, pv] = await Promise.all([
        api('/api/bots/' + bot.id),
        api('/api/plugins').catch(() => ({ plugins: [] })),
        api('/api/mcp').catch(() => []),
        api('/api/providers').catch(() => []),
      ]);
      setGrants(b.grants || []);
      // Sync the identity fields from the fresh record: the bots list this
      // modal was opened from can be a moment behind a recent rename.
      setNm(String(b.name || ''));
      setJob(String(b.job || ''));
      setInstr(String(b.instructions || ''));
      setProf(String(b.profile || ''));
      setMdl(String(b.model || ''));
      setPaused(!!b.paused);
      setProfs(Array.isArray(pv) ? pv : (pv.profiles || pv.providers || []));
      const rows = [];
      for (const p of (pl.plugins || [])) {
        if (p.allowed === false) continue;
        rows.push({ key: 'plugin:' + p.id, label: p.name, sub: p.configured ? 'connected' : 'connect it first', ready: !!p.configured });
      }
      const servers = Array.isArray(mc) ? mc : (mc.servers || mc.items || []);
      for (const s of servers) {
        if (s.status !== 'connected') continue;
        rows.push({ key: 'mcp:' + s.name, label: 'mcp:' + s.name, sub: (s.tool_count || 0) + ' tools', ready: true });
      }
      setTools(rows);
    } catch (e) { setTools([]); setGrants([]); }
  }, [bot.id]);
  useEffect(() => { loadMem(); loadTools(); }, [loadMem, loadTools]);
  const loadMailbox = useCallback(async () => {
    try { setMailboxState(await api('/api/bots/' + bot.id + '/mailbox')); }
    catch (e) { setMailboxState({ error: String(e.message || e) }); }
  }, [bot.id]);
  useEffect(() => { loadMailbox(); }, [loadMailbox]);
  const loadMailboxDrafts = useCallback(async () => {
    if (!mailboxState?.mailbox?.email) { setMailboxDrafts([]); return; }
    setDraftsBusy(true);
    try {
      const d = await api('/api/bots/' + bot.id + '/mailbox/drafts?limit=20');
      setMailboxDrafts(Array.isArray(d.drafts) ? d.drafts : []);
    } catch (e) { setMailboxDrafts([]); }
    setDraftsBusy(false);
  }, [bot.id, mailboxState?.mailbox?.id]);
  useEffect(() => { loadMailboxDrafts(); }, [loadMailboxDrafts]);
  const createMailbox = async () => {
    setMailboxBusy(true);
    try {
      const d = await api('/api/bots/' + bot.id + '/mailbox', { method: 'POST', body: '{}' });
      setMailboxState((p) => ({ ...(p || {}), mailbox: d.mailbox }));
      Alert.alert('Bot inbox ready', 'This address receives emails for this Bot. Replies are drafted in chat; sending always requires approval.');
    } catch (e) { Alert.alert('Could not create Bot inbox', String(e.message || e)); }
    setMailboxBusy(false);
  };
  const openMailbox = async () => {
    try {
      const d = await api('/api/bots/' + bot.id + '/mailbox');
      setMailboxState(d);
      if (d.mailbox?.thread_id && onOpenMailbox) onOpenMailbox(d.mailbox.thread_id);
      else Alert.alert('Inbox ready', 'The inbox conversation appears after the first email arrives.');
    } catch (e) { Alert.alert('Could not open inbox', String(e.message || e)); }
  };
  const reviewMailboxDraft = async (draft) => {
    const id = String(draft.draft_id || draft.id || '');
    if (!id) { Alert.alert('Draft unavailable', 'The provider did not return a draft id.'); return; }
    try {
      const d = await api('/api/bots/' + bot.id + '/mailbox/drafts/' + encodeURIComponent(id));
      const full = d.draft || draft;
      setActiveDraft({ ...full, draft_id: id, to: Array.isArray(full.to) ? full.to.join(', ') : String(full.to || ''), text: String(full.text || full.preview || '') });
    } catch (e) { Alert.alert('Could not load draft', String(e.message || e)); }
  };
  const saveMailboxDraft = async () => {
    if (!activeDraft) return;
    const id = encodeURIComponent(activeDraft.draft_id);
    const to = String(activeDraft.to || '').split(',').map((v) => v.trim()).filter(Boolean);
    if (!to.length || to.some((v) => !v.includes('@')) || !String(activeDraft.subject || '').trim() || !String(activeDraft.text || '').trim()) {
      Alert.alert('Complete the draft', 'Add at least one valid recipient, a subject, and a message before saving.'); return;
    }
    setDraftSaving(true);
    try {
      const d = await api('/api/bots/' + bot.id + '/mailbox/drafts/' + id, { method: 'PATCH', body: JSON.stringify({ to, subject: activeDraft.subject, text: activeDraft.text }) });
      setActiveDraft({ ...(d.draft || activeDraft), draft_id: activeDraft.draft_id, to: Array.isArray(d.draft?.to) ? d.draft.to.join(', ') : to.join(', ') });
      await loadMailboxDrafts();
      Alert.alert('Draft saved', 'Your changes are saved. The email has not been sent.');
    } catch (e) { Alert.alert('Could not save draft', String(e.message || e)); }
    setDraftSaving(false);
  };
  const sendMailboxDraft = () => {
    if (!activeDraft) return;
    Alert.alert('Send this email?', 'Review the recipient and message above. This sends it from ' + (mailboxState?.mailbox?.email || 'this Bot inbox') + '.', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Send', style: 'destructive', onPress: async () => {
        try {
          const id = encodeURIComponent(activeDraft.draft_id);
          await api('/api/bots/' + bot.id + '/mailbox/drafts/' + id + '/send', { method: 'POST', body: JSON.stringify({ confirmed: true }) });
          setActiveDraft(null); await loadMailboxDrafts(); Alert.alert('Email sent', 'AgentMail accepted the reviewed draft.');
        } catch (e) { Alert.alert('Could not send email', String(e.message || e)); }
      } },
    ]);
  };
  const discardMailboxDraft = () => {
    if (!activeDraft) return;
    Alert.alert('Discard this draft?', 'This permanently removes the unsent email from AgentMail.', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Discard', style: 'destructive', onPress: async () => {
        try { await api('/api/bots/' + bot.id + '/mailbox/drafts/' + encodeURIComponent(activeDraft.draft_id), { method: 'DELETE' }); setActiveDraft(null); await loadMailboxDrafts(); }
        catch (e) { Alert.alert('Could not discard draft', String(e.message || e)); }
      } },
    ]);
  };
  const toggleGrant = async (key, ready) => {
    if (!ready) return;
    const cur = grants || [];
    const next = cur.includes(key) ? cur.filter((k) => k !== key) : [...cur, key];
    setGrants(next); setGrantBusy(key);
    try { await api('/api/bots/' + bot.id, { method: 'PUT', body: JSON.stringify({ grants: next }) }); }
    catch (e) { setGrants(cur); Alert.alert('Could not save', String(e.message || e)); }
    setGrantBusy('');
  };
  const EMOJIS = ['🤖', '🧠', '📬', '🛍', '📊', '🧾', '🔍', '✍️', '📅', '🌐', '💼', '🧹'];
  const save = async () => {
    setSaving(true);
    const n = parseInt(stepLimit, 10);
    const steps = isFinite(n) && n > 0 ? Math.min(n, 100000) : 0;   // 0 = unlimited
    try {
      await api('/api/bots/' + bot.id, { method: 'PUT', body: JSON.stringify({
        name: nm.trim(), job: job.trim(), instructions: instr.trim(),
        profile: prof, model: mdl.trim(), paused: paused ? 1 : 0,
        emoji: em, step_limit: steps, approval_mode: approvalMode,
      }) });
      onCloseSaved();
    }
    catch (e) { Alert.alert('Could not save', String(e.message || e)); }
    setSaving(false);
  };
  const addMem = async () => {
    const t2 = memAdd.trim();
    if (!t2) return;
    setMemAdd('');
    try { await api('/api/bots/' + bot.id + '/memory', { method: 'POST', body: JSON.stringify({ kind: 'preference', text: t2 }) }); refreshMems(); }
    catch (e) { /* ignore */ }
  };
  const delMem = async (mid) => {
    try { await api('/api/bots/' + bot.id + '/memory/' + mid, { method: 'DELETE' }); refreshMems(); }
    catch (e) { /* ignore */ }
  };
  const refreshMems = () => { setMems(null); loadMem(); };
  const exportPackage = async () => {
    if (packageBusy) return;
    setPackageBusy(true);
    try {
      const { base, token } = conf();
      if (!base || !token) throw new Error('Connect to your server first.');
      const dir = FileSystem.cacheDirectory || FileSystem.documentDirectory;
      if (!dir) throw new Error('This device has no temporary storage available.');
      const fileName = String(nm || bot.name || 'bot').replace(/[^A-Za-z0-9_-]+/g, '_') + '.gbbot';
      const url = base + '/api/bots/' + encodeURIComponent(bot.id) + '/export?_token=' + encodeURIComponent(token);
      const downloaded = await FileSystem.downloadAsync(url, dir + fileName, { headers: { Authorization: 'Bearer ' + token } });
      if (downloaded.status < 200 || downloaded.status >= 300) throw new Error('The server could not export this Bot (' + downloaded.status + ').');
      if (!(await FileSystem.getInfoAsync(downloaded.uri)).size) throw new Error('The exported Bot package is empty.');
      if (await Sharing.isAvailableAsync()) await Sharing.shareAsync(downloaded.uri, { mimeType: 'application/zip', dialogTitle: 'Share Bot package' });
      else Alert.alert('Bot package ready', downloaded.uri);
    } catch (e) { Alert.alert('Could not export Bot', String(e.message || e)); }
    setPackageBusy(false);
  };
  return (
    <View style={m.scrim}>
      <ScrollView style={m.modal} contentContainerStyle={{ gap: 8 }} showsVerticalScrollIndicator={false} keyboardShouldPersistTaps="always">
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
          <View style={[n.av, { width: 40, height: 40, borderRadius: 20 }]}><Text style={{ fontSize: 19 }}>{em}</Text></View>
          <Text style={l.h2} numberOfLines={1}>{nm.trim() || bot.name}</Text>
          <View style={st3.gap} />
          <Pressable onPress={onClose} hitSlop={8}><Text style={l.cap}>✕</Text></Pressable>
        </View>
        <Text style={[l.lbl, { marginTop: 4 }]}>Name</Text>
        <TextInput style={l.inl} value={nm} onChangeText={setNm} placeholder="Bot name" placeholderTextColor={C.muted} maxLength={40} />
        <Text style={[l.lbl, { marginTop: 6 }]}>Job — what this Bot does</Text>
        <TextInput style={l.inl} value={job} onChangeText={setJob} placeholder="e.g. Watch my inbox and draft replies" placeholderTextColor={C.muted} maxLength={200} />
        <Text style={[l.lbl, { marginTop: 6 }]}>Instructions — how it should behave</Text>
        <TextInput style={[l.inl, { minHeight: 72, textAlignVertical: 'top' }]} value={instr} onChangeText={setInstr} multiline
          placeholder="Optional rules: tone, what never to do, formats to follow…" placeholderTextColor={C.muted} />
        <Text style={[l.lbl, { marginTop: 6 }]}>Avatar</Text>
        <View style={m.emojiRow}>
          {EMOJIS.map((e) => (
            <Pressable key={e} onPress={() => setEm(e)} style={[m.emojiB, e === em && m.emojiOn]}><Text style={{ fontSize: 20 }}>{e}</Text></Pressable>
          ))}
        </View>
        <Text style={[l.lbl, { marginTop: 6 }]}>Apps &amp; tools this Bot can use</Text>
        <Text style={l.cap}>Connect an app in the Plugins Hub, then switch it on here — without this the Bot cannot use it.</Text>
        <View style={m.memList}>
          {grants === null ? <Text style={l.cap}>Loading…</Text> : (tools.length
            ? tools.map((t) => {
              const on = (grants || []).includes(t.key);
              return (
                <Pressable key={t.key} accessibilityRole={t.ready ? 'switch' : 'button'} accessibilityState={t.ready ? { checked: on, disabled: !!grantBusy } : undefined} disabled={!!grantBusy} onPress={() => t.ready ? toggleGrant(t.key, true) : Alert.alert('Connect ' + t.label, 'Connect this service before granting it to the bot.', [{ text: 'Cancel', style: 'cancel' }, { text: 'Open Connectors', onPress: onOpenConnectors }])}
                  style={[m.toolRow, on && m.toolOn, !t.ready && { opacity: .55 }]}>
                  <View style={{ flex: 1 }}>
                    <Text style={[l.cap, { marginBottom: 0, color: C.text }]} numberOfLines={1}>{t.label}</Text>
                    <Text style={[l.cap, { marginBottom: 0, fontSize: 11 }]} numberOfLines={1}>{t.sub}</Text>
                  </View>
                  <Text style={{ color: on ? C.ok : C.muted, fontWeight: '800', fontSize: 12.5 }}>
                    {grantBusy === t.key ? '…' : t.ready ? (on ? 'ON' : 'OFF') : 'CONNECT'}
                  </Text>
                </Pressable>
              );
            })
            : <Text style={l.cap}>No connectors configured yet — open the Plugins Hub from the menu.</Text>)}
        </View>
        <Text style={[l.lbl, { marginTop: 6 }]}>Memory — what it knows about you</Text>
        <View style={m.memList}>
          {mems === null ? <Text style={l.cap}>Loading…</Text> : (mems.length
            ? mems.slice(0, 30).map((mm) => (
              <View key={mm.id} style={m.memRow}>
                <Text style={[l.cap, { flex: 1, marginBottom: 0 }]} numberOfLines={2}>{mm.kind ? '[' + mm.kind + '] ' : ''}{mm.text}</Text>
                <Pressable onPress={() => delMem(mm.id)} hitSlop={6}><Text style={{ color: C.bad, fontSize: 14 }}>✕</Text></Pressable>
              </View>
            ))
            : <Text style={l.cap}>Nothing yet — it will remember as you work with it.</Text>)}
        </View>
        <View style={{ flexDirection: 'row', gap: 8 }}>
          <TextInput style={[l.inl, { flex: 1 }]} value={memAdd} onChangeText={setMemAdd} placeholder="Teach it something…"
            placeholderTextColor={C.muted} onSubmitEditing={addMem} />
          <Pressable onPress={addMem} style={[n.hbtn, { backgroundColor: C.solid }]}><Text style={{ fontSize: 18, color: C.onSolid }}>＋</Text></Pressable>
        </View>
        <Text style={[l.lbl, { marginTop: 6 }]}>Steps per turn — 0 means unlimited</Text>
        <View style={{ flexDirection: 'row', gap: 8, alignItems: 'center' }}>
          <TextInput style={[l.inl, { flex: 1 }]} value={stepLimit} onChangeText={setStepLimit} keyboardType="numeric" placeholder="0" placeholderTextColor={C.muted} />
          <Pressable onPress={() => setStepLimit('0')} style={[m.toolRow, { paddingHorizontal: 14 }, (!stepLimit || parseInt(stepLimit, 10) <= 0) && m.toolOn]}>
            <Text style={{ color: (!stepLimit || parseInt(stepLimit, 10) <= 0) ? C.ok : C.muted, fontWeight: '800', fontSize: 12.5 }}>Unlimited</Text>
          </Pressable>
        </View>
        <Text style={l.cap}>{(!stepLimit || parseInt(stepLimit, 10) <= 0)
          ? 'Unlimited — the Bot keeps taking actions until the job is finished.'
          : 'The Bot pauses after this many actions and asks you to continue.'}</Text>
        <Text style={[l.lbl, { marginTop: 6 }]}>Brain — which AI it runs on</Text>
        <Text style={l.cap}>Pick a provider. “Automatic” uses the server's default.</Text>
        <View style={{ gap: 6 }}>
          <Pressable onPress={() => { setProf(''); setMdl(''); }} style={[m.toolRow, !prof && m.toolOn]}>
            <View style={{ flex: 1 }}>
              <Text style={[l.cap, { marginBottom: 0, color: C.text }]}>Automatic</Text>
              <Text style={[l.cap, { marginBottom: 0, fontSize: 11 }]}>Server default provider and model</Text>
            </View>
            <Text style={{ color: !prof ? C.ok : C.muted, fontWeight: '800', fontSize: 12.5 }}>{!prof ? 'ON' : ''}</Text>
          </Pressable>
          {profs.map((p) => (
            <Pressable key={p.id} onPress={() => { setProf(p.id); setMdl(''); }} style={[m.toolRow, prof === p.id && m.toolOn]}>
              <View style={{ flex: 1 }}>
                <Text style={[l.cap, { marginBottom: 0, color: C.text }]} numberOfLines={1}>{p.label || p.id}</Text>
                <Text style={[l.cap, { marginBottom: 0, fontSize: 11 }]} numberOfLines={1}>
                  {p.key_set ? (p.model || 'provider default model') : 'no API key yet — add it in Settings'}
                </Text>
              </View>
              <Text style={{ color: prof === p.id ? C.ok : C.muted, fontWeight: '800', fontSize: 12.5 }}>{prof === p.id ? 'ON' : ''}</Text>
            </Pressable>
          ))}
        </View>
        {!!prof && (
          <>
            <Text style={[l.cap, { marginTop: 6 }]}>Custom model name (optional — leave empty for the provider's default):</Text>
            <TextInput style={l.inl} value={mdl} onChangeText={setMdl}
              placeholder={String((profs.find((x) => x.id === prof) || {}).model || 'provider default')} placeholderTextColor={C.muted}
              autoCapitalize="none" autoCorrect={false} />
          </>
        )}
        <Text style={[l.lbl, { marginTop: 6 }]}>Approvals</Text>
        <Text style={l.cap}>Choose how often this Bot has to ask you before it acts.</Text>
        <View style={{ gap: 6 }}>
          {[
            { k: 'ask', t: 'Ask every time', s: 'Every consequential action waits for your tap.' },
            { k: 'auto_review', t: 'Auto-review', s: 'Routine steps run; risky ones still ask.' },
            { k: 'full_access', t: 'Full access', s: 'Runs on its own. Use for trusted engineer Bots.' },
          ].map((o) => (
            <Pressable key={o.k} onPress={() => setApprovalMode(o.k)} style={[m.toolRow, approvalMode === o.k && m.toolOn]}>
              <View style={{ flex: 1 }}>
                <Text style={[l.cap, { marginBottom: 0, color: C.text }]}>{o.t}</Text>
                <Text style={[l.cap, { marginBottom: 0, fontSize: 11 }]}>{o.s}</Text>
              </View>
              <Text style={{ color: approvalMode === o.k ? C.ok : C.muted, fontWeight: '800', fontSize: 12.5 }}>
                {approvalMode === o.k ? 'ON' : ''}
              </Text>
            </Pressable>
          ))}
        </View>
        <Text style={[l.lbl, { marginTop: 6 }]}>Paused</Text>
        <Pressable onPress={() => setPaused(!paused)} style={[m.toolRow, paused && m.toolOn]}>
          <View style={{ flex: 1 }}>
            <Text style={[l.cap, { marginBottom: 0, color: C.text }]}>{paused ? 'Paused — standing by' : 'Active'}</Text>
            <Text style={[l.cap, { marginBottom: 0, fontSize: 11 }]}>Paused Bots keep their chats and memory but stop taking tasks.</Text>
          </View>
          <Text style={{ color: paused ? C.ok : C.muted, fontWeight: '800', fontSize: 12.5 }}>{paused ? 'ON' : ''}</Text>
        </Pressable>
        <Pressable onPress={save} disabled={saving} style={[l.btn, { opacity: saving ? .5 : 1 }]}><Text style={l.btnT}>Save settings</Text></Pressable>
        <Text style={l.cap}>Tip: when an approval card appears, tap “Always” once to stop it asking for that kind of action.</Text>
        <Pressable onPress={async () => {
          try {
            await api('/api/templates/publish', { method: 'POST', body: JSON.stringify({ bot_id: bot.id }) });
            Alert.alert('Published', 'This Bot is now a template in the Marketplace — anyone can hire it.');
          } catch (e) { Alert.alert('Could not publish', String(e.message || e)); }
        }} style={[l.btn, { backgroundColor: C.panel2, borderColor: C.line }]}><Text style={[l.btnT, { color: C.text }]}>Publish as template</Text></Pressable>
        <Pressable onPress={exportPackage} disabled={packageBusy} style={[l.btn, { backgroundColor: C.panel2, borderColor: C.line, opacity: packageBusy ? .6 : 1 }]}><Text style={[l.btnT, { color: C.text }]}>{packageBusy ? 'Preparing package…' : 'Export Bot package'}</Text></Pressable>
        <Text style={[l.lbl, { marginTop: 6 }]}>Bot-owned email inbox</Text>
        <Text style={l.cap}>Give this Bot a dedicated address. New mail starts a chat task. Outgoing mail is saved as a draft until you review and send it.</Text>
        {!!mailboxState?.mailbox?.email ? (
          <View style={[m.toolRow, m.toolOn]}>
            <View style={{ flex: 1 }}><Text style={[l.cap, { color: C.text, marginBottom: 0 }]}>{mailboxState.mailbox.email}</Text><Text style={[l.cap, { fontSize: 11, marginBottom: 0 }]}>Inbox {mailboxState.mailbox.status || 'active'}</Text></View>
            <Pressable onPress={openMailbox}><Text style={{ color: C.solid, fontWeight: '800' }}>{mailboxState.mailbox.thread_id ? 'OPEN CHAT' : 'CHECK'}</Text></Pressable>
          </View>
        ) : (
          <Pressable onPress={createMailbox} disabled={mailboxBusy || !mailboxState?.configured} style={[l.btn, { backgroundColor: C.panel2, borderColor: C.line, opacity: mailboxBusy || !mailboxState?.configured ? .55 : 1 }]}>
            <Text style={[l.btnT, { color: C.text }]}>{mailboxBusy ? 'Creating inbox…' : mailboxState?.configured ? 'Create Bot inbox' : 'Admin must configure AgentMail first'}</Text>
          </Pressable>
        )}
        {!mailboxState?.configured && <Text style={l.cap}>Add the AgentMail service API key to Host Vault as <Text style={{ fontWeight: '800' }}>agentmail:api_key</Text>, and set the public HTTPS service URL.</Text>}
        {!!mailboxState?.mailbox?.email && <>
          <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginTop: 12 }}>
            <Text style={[l.lbl, { marginTop: 0, marginBottom: 0 }]}>Email drafts{mailboxDrafts.length ? ' · ' + mailboxDrafts.length : ''}</Text>
            <Pressable onPress={loadMailboxDrafts} disabled={draftsBusy}><Text style={{ color: C.solid, fontWeight: '800' }}>{draftsBusy ? 'LOADING…' : 'REFRESH'}</Text></Pressable>
          </View>
          {mailboxDrafts.length ? mailboxDrafts.slice(0, 10).map((draft, index) => {
            const draftId = String(draft.draft_id || draft.id || index);
            const recipients = Array.isArray(draft.to) ? draft.to.join(', ') : String(draft.to || 'Recipient not set');
            return <Pressable key={draftId} onPress={() => reviewMailboxDraft(draft)} style={[m.toolRow, { marginTop: 7 }]}>
              <View style={{ flex: 1 }}><Text style={[l.cap, { color: C.text, marginBottom: 2, fontWeight: '800' }]} numberOfLines={1}>{draft.subject || '(No subject)'}</Text><Text style={[l.cap, { fontSize: 11, marginBottom: 0 }]} numberOfLines={1}>To {recipients}{draft.preview ? ' · ' + draft.preview : ''}</Text></View>
              <Text style={{ color: C.solid, fontWeight: '800', fontSize: 11 }}>REVIEW</Text>
            </Pressable>;
          }) : <Text style={l.cap}>{draftsBusy ? 'Loading drafts…' : 'No email drafts waiting for review.'}</Text>}
          {!!activeDraft && <View style={[m.toolRow, { marginTop: 8, flexDirection: 'column', alignItems: 'stretch' }]}>
            <Text style={[l.cap, { color: C.text, fontWeight: '900' }]}>Review before sending</Text>
            <Text style={[l.cap, { marginBottom: 2 }]}>To</Text>
            <TextInput style={l.inl} value={activeDraft.to} onChangeText={(to) => setActiveDraft((d) => ({ ...d, to }))} autoCapitalize="none" keyboardType="email-address" placeholder="recipient@example.com" placeholderTextColor={C.muted} />
            <Text style={[l.cap, { marginBottom: 2, marginTop: 6 }]}>Subject</Text>
            <TextInput style={l.inl} value={activeDraft.subject || ''} onChangeText={(subject) => setActiveDraft((d) => ({ ...d, subject }))} placeholder="Email subject" placeholderTextColor={C.muted} maxLength={300} />
            <Text style={[l.cap, { marginBottom: 2, marginTop: 6 }]}>Message</Text>
            <TextInput style={[l.inl, { minHeight: 120, textAlignVertical: 'top' }]} value={activeDraft.text || ''} onChangeText={(text) => setActiveDraft((d) => ({ ...d, text }))} multiline placeholder="Email body" placeholderTextColor={C.muted} maxLength={10000} />
            <View style={{ flexDirection: 'row', gap: 8, marginTop: 8 }}>
              <Pressable onPress={saveMailboxDraft} disabled={draftSaving} style={[l.btn, { flex: 1, opacity: draftSaving ? .5 : 1 }]}><Text style={l.btnT}>{draftSaving ? 'Saving…' : 'Save edits'}</Text></Pressable>
              <Pressable onPress={sendMailboxDraft} style={[l.btn, { flex: 1, backgroundColor: C.ok, borderColor: C.ok }]}><Text style={l.btnT}>Send</Text></Pressable>
              <Pressable onPress={discardMailboxDraft} style={[l.btn, { flex: 1, backgroundColor: C.panel2, borderColor: C.line }]}><Text style={[l.btnT, { color: C.text }]}>Discard</Text></Pressable>
            </View>
          </View>}
        </>}
        <Pressable onPress={() => { setSaving(false); onClose(); Alert.alert('Delete bot?', 'This permanently deletes the bot and all its chats.', [
          { text: 'Cancel', style: 'cancel' },
          { text: 'Delete', style: 'destructive', onPress: async () => {
            try { await api('/api/bots/' + bot.id, { method: 'DELETE' }); onClose(); if (onBotDeleted) onBotDeleted(bot.id); } catch (e) { Alert.alert('Could not delete', String(e.message || e)); }
          } },
        ]) }} style={[l.btn, { backgroundColor: C.bad, borderColor: C.bad }]}><Text style={[l.btnT, { color: C.onSolid }]}>Delete this Bot</Text></Pressable>
      </ScrollView>
    </View>
  );
}

// ----------------------------------------------------------------- settings
// The machine the Bots live on. Everything here comes from Instabox's own API
function HostCard({ onManage }) {
  const [d, setD] = useState(null);
  const [busy, setBusy] = useState('');
  const load = useCallback(async (refresh) => {
    try { setD(await api('/api/host' + (refresh ? '?refresh=1' : ''))); }
    catch (e) { setD({ configured: true, error: String(e.message || e) }); }
  }, []);
  useEffect(() => {
    load(false);
    const t = setInterval(() => load(false), 20000);
    return () => clearInterval(t);
  }, [load]);
  const wake = async () => {
    setBusy('wake');
    try { await api('/api/host/wake', { method: 'POST', body: '{}' }); await load(true); }
    catch (e) { setD((p) => ({ ...(p || {}), configured: true, error: String(e.message || e) })); }
    setBusy('');
  };
  const m = (d && d.machine) || {};
  const st = m.state || (d && d.configured ? 'unknown' : 'off');
  const tone = st === 'running' ? C.ok : (st === 'suspended' || st === 'paused' ? C.warn : C.bad);
  const cpu = (d && d.cpu && d.cpu.pct) || 0;
  const mem = (d && d.memory) || {};
  const disk = (d && d.disk) || {};
  const bar = (pct, color) => (
    <View style={{ height: 5, borderRadius: 3, backgroundColor: C.panel2, overflow: 'hidden', marginTop: 4 }}>
      <View style={{ height: 5, width: Math.max(2, Math.min(100, Number(pct) || 0)) + '%', backgroundColor: color }} />
    </View>
  );
  return (
    <View style={[n.row, { alignItems: 'stretch', flexDirection: 'column', gap: 8 }]}>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
        <View style={n.rowIc}><Text style={{ fontSize: 15 }}>🖥️</Text></View>
        <View style={{ flex: 1 }}>
          <Text style={n.rowL}>Server</Text>
          <Text style={n.rowS} numberOfLines={1}>{m.name || 'Instabox machine'}{m.template ? ' · ' + m.template + ' ' + (m.template_version || '') : ''}</Text>
        </View>
        <View style={[n.pill, { borderColor: tone, backgroundColor: 'transparent' }]}>
          <Text style={{ color: tone, fontSize: 11, fontWeight: '800' }}>{st}</Text>
        </View>
      </View>
      {!d ? <Text style={n.rowS}>Checking…</Text> : !d.configured ? (
        <Text style={n.rowS}>{d.hint || 'Instabox is not connected on the server.'}</Text>
      ) : (
        <>
          {!!d.error && <Text style={[n.rowS, { color: C.bad }]}>{d.error}</Text>}
          <View style={{ flexDirection: 'row', gap: 14 }}>
            <View style={{ flex: 1 }}>
              <Text style={n.rowS}>CPU {Math.round(cpu)}%</Text>
              {bar(cpu, C.ok)}
            </View>
            <View style={{ flex: 1 }}>
              <Text style={n.rowS}>RAM {Math.round(mem.pct || 0)}%</Text>
              {bar(mem.pct, (mem.pct || 0) > 85 ? C.bad : C.ok)}
            </View>
            <View style={{ flex: 1 }}>
              <Text style={n.rowS}>Disk {Math.round(disk.pct || 0)}%</Text>
              {bar(disk.pct, (disk.pct || 0) > 85 ? C.bad : C.ok)}
            </View>
          </View>
          <Text style={n.rowS} numberOfLines={1}>
            {(d.processes ? d.processes.count + ' processes' : '')}
            {m.oom_kills ? ' · ' + m.oom_kills + ' OOM kills' : ' · no OOM kills'}
            {m.auto_suspend_seconds ? ' · pauses after ' + Math.round(m.auto_suspend_seconds / 60) + ' min idle' : ''}
          </Text>
          <View style={{ flexDirection: 'row', gap: 8, flexWrap: 'wrap' }}>
            <Pressable onPress={onManage} style={n.appB}><Text style={n.appOk}>Manage server</Text></Pressable>
            {st !== 'running' && <Pressable onPress={wake} style={n.appB}><Text style={n.appOk}>{busy === 'wake' ? 'Waking…' : 'Wake'}</Text></Pressable>}
          </View>
        </>
      )}
    </View>
  );
}

// "It crashed" is not a bug report. This screen shows exactly which build is
// running, the last error the app caught, and what the server has received —
// so a crash on a handset becomes something that can be fixed.
function DiagModal({ onClose }) {
  const ins = useSafeAreaInsets();
  const [srv, setSrv] = useState(null);
  const [busy, setBusy] = useState('');
  const [msg, setMsg] = useState('');
  const [ota, setOta] = useState(null);
  const load = async () => {
    try { setSrv(await api('/api/client-log?limit=15')); }
    catch (e) { setSrv({ error: String(e.message || e) }); }
  };
  useEffect(() => { load(); try { setOta(otaStatus()); } catch (e) { /* ignore */ } }, []);
  const forceOta = async () => {
    setBusy('ota'); setMsg('');
    let res = 'none';
    try { res = await applyOta((t) => setMsg(t)); } catch (e) { res = 'error'; }
    setBusy('');
    try { setOta(otaStatus()); } catch (e) { /* ignore */ }
    if (res === 'none') setMsg('Already up to date for this build.');
    else if (res === 'error') setMsg('The update check failed — see the last error below.');
  };
  const le = lastError();
  const rows = (srv && srv.items) || [];
  const sendTest = async () => {
    setBusy('send'); setMsg('');
    const ok = le ? await resendLast() : await reportNow('manual', new Error('Diagnostics test from the phone'), 'settings');
    setBusy('');
    setMsg(ok ? 'Sent — the server has it.' : 'Could not send (check the connection).');
    load();
  };
  return (
    <Modal transparent visible animationType="slide" onRequestClose={onClose}>
      <View style={{ flex: 1, backgroundColor: 'rgba(0,0,0,.6)', justifyContent: 'flex-end' }}>
        <View style={{ backgroundColor: C.bg, borderTopLeftRadius: 22, borderTopRightRadius: 22, padding: 16, paddingBottom: 16 + (ins.bottom || 0), maxHeight: '88%' }}>
          <View style={{ flexDirection: 'row', alignItems: 'center', marginBottom: 8 }}>
            <Text style={{ color: C.text, fontSize: 17, fontWeight: '800', flex: 1 }}>Diagnostics</Text>
            <Pressable onPress={onClose} hitSlop={8}><Text style={{ color: C.muted, fontSize: 14, fontWeight: '700' }}>Close</Text></Pressable>
          </View>
          <ScrollView keyboardShouldPersistTaps="handled" style={{ maxHeight: 460 }}>
            <Text style={l.lbl}>This phone</Text>
            <Text style={[l.cap, { marginTop: 2 }]}>Version {APP_VERSION} (code {APP_CODE})</Text>
            <Text style={l.cap}>Bundle {OTA_ID ? String(OTA_ID).slice(0, 12) : 'built-in'}{OTA_CREATED ? ' · ' + OTA_CREATED : ''}</Text>
            <Text style={l.cap}>Server {conf().base || '—'}</Text>

            <Text style={[l.lbl, { marginTop: 12 }]}>Updates</Text>
            {!ota ? <Text style={l.cap}>Loading…</Text> : (
              <>
                <Text style={l.cap}>OTA {ota.enabled ? 'enabled' : 'not enabled'}{ota.reason ? ' — ' + ota.reason : ''}</Text>
                <Text style={l.cap}>Runtime {ota.runtimeVersion || '—'}{ota.channel ? ' · channel ' + ota.channel : ''}</Text>
                <Text style={l.cap}>Running bundle {String(ota.updateId || 'embedded').slice(0, 12)}{ota.createdAt ? ' · ' + ota.createdAt : ''}</Text>
                <Text style={l.cap}>Checks {ota.checkAutomatically || '—'}</Text>
              </>
            )}

            <Text style={[l.lbl, { marginTop: 12 }]}>Last error on this phone</Text>
            {le ? (
              <View style={{ backgroundColor: C.panel, borderRadius: 12, padding: 10, marginTop: 4, gap: 3 }}>
                <Text style={{ color: C.bad, fontSize: 12.5, fontWeight: '700' }}>{le.kind} · {le.t}</Text>
                <Text style={{ color: C.text, fontSize: 12.5 }} selectable>{le.message}</Text>
                {!!le.extra && <Text style={{ color: C.muted, fontSize: 11 }} selectable>{le.extra}</Text>}
                {!!le.stack && <Text style={{ color: C.muted, fontSize: 10.5 }} selectable numberOfLines={8}>{le.stack}</Text>}
              </View>
            ) : (
              <Text style={l.cap}>None caught since this launch.</Text>
            )}

            <Text style={[l.lbl, { marginTop: 12 }]}>Reported to the server</Text>
            {!srv ? <Text style={l.cap}>Loading…</Text> : srv.error ? (
              <Text style={[l.cap, { color: C.bad }]}>{srv.error}</Text>
            ) : !rows.length ? <Text style={l.cap}>Nothing reported yet.</Text> : rows.slice().reverse().map((r, i) => (
              <View key={i} style={{ borderTopWidth: 1, borderColor: C.line, paddingVertical: 6 }}>
                <Text style={{ color: C.muted, fontSize: 11 }}>{r.ts} · {r.kind} · v{r.app} · {String(r.ota || '').slice(0, 8)}</Text>
                <Text style={{ color: C.text, fontSize: 12.5 }} numberOfLines={3}>{r.message}</Text>
              </View>
            ))}
          </ScrollView>
          <View style={{ flexDirection: 'row', gap: 8, marginTop: 12 }}>
            <Pressable onPress={forceOta} disabled={busy === 'ota'} style={[n.appB, { flex: 1, alignItems: 'center' }]}>
              <Text style={n.appOk}>{busy === 'ota' ? 'Checking…' : 'Force update check'}</Text>
            </Pressable>
            <Pressable onPress={sendTest} disabled={busy === 'send'} style={[n.appB, { flex: 1, alignItems: 'center' }]}>
              <Text style={n.appOk}>{busy === 'send' ? 'Sending…' : (le ? 'Send the last error' : 'Send a test report')}</Text>
            </Pressable>
            <Pressable onPress={load} style={[n.appB, { alignItems: 'center' }]}>
              <Text style={n.appOk}>Refresh</Text>
            </Pressable>
          </View>
          {!!msg && <Text style={[l.cap, { marginTop: 8, marginBottom: 0 }]}>{msg}</Text>}
        </View>
      </View>
    </Modal>
  );
}

function Settings({ onOut, onCheck, onPlug, onMenu, onServer, modalOpenRef, compactNav = false, onCompactNav }) {
  const ins = useSafeAreaInsets();
  const [mail2, setMail2] = useState('');
  const [updMsg, setUpdMsg] = useState('');
  const [checking, setChecking] = useState(false);
  const [diagOpen, setDiagOpen] = useState(false);
  useEffect(() => { cfgGet(K_EMAIL).then((m) => setMail2(String(m || ''))).catch(() => {}); }, []);
  useEffect(() => { if (modalOpenRef) modalOpenRef.current = diagOpen ? () => setDiagOpen(false) : false; }, [diagOpen, modalOpenRef]);
  const check = async () => {
    setChecking(true); setUpdMsg('');
    try {
      // OTA first: if a newer JS bundle is published, this downloads it and
      // restarts straight into it (no APK, no second launch).
      const ota = await applyOta(setUpdMsg);
      if (ota === 'updated') { setChecking(false); return; }
      const u = await onCheck(true);
      setUpdMsg(u ? ('New app version ' + u.version + ' is available — tap the banner to download and install it.') : (ota === 'none' ? 'You are up to date.' : 'You are up to date (OTA check unavailable).'));
    } catch (e) { setUpdMsg('Could not check: ' + (e.message || 'network')); }
    setChecking(false);
  };
  let host = '';
  try { host = new URL(conf().base).host; } catch (e) { host = conf().base || ''; }
  return (
    <View style={n.screen}>
      <View style={[n.hdr, { paddingTop: 14 + (ins.top || 0) }]}>
        <Pressable onPress={onMenu} hitSlop={8}><View style={n.hbtn}><Text style={{ fontSize: 16, color: C.text }}>☰</Text></View></Pressable>
        <View style={{ flex: 1 }}>
          <Text style={n.brand}>Settings</Text>
          <Text style={n.sub}>app v{BUILD_STAMP}</Text>
        </View>
      </View>
      <FlatList
        data={null}
        ListHeaderComponent={
          <View style={{ padding: 16, gap: 10, paddingBottom: 30 + (ins.bottom || 0) }}>
            <View style={[n.card, { paddingVertical: 15 }]}>
              <View style={[n.av, { backgroundColor: C.solid, borderColor: C.solid }]}>
                <Text style={{ fontSize: 20 }}>{mail2 ? '👤' : '🤖'}</Text>
              </View>
              <View style={{ flex: 1 }}>
                <Text style={n.name} numberOfLines={1}>{mail2 || 'Signed in'}</Text>
                <Text style={n.job} numberOfLines={1}>on {host || 'your server'}</Text>
              </View>
              <View style={n.pill}><Text style={{ color: C.ok, fontSize: 11, fontWeight: '800' }}>● online</Text></View>
            </View>
            <Row icon="🧩" label="Connectors & MCP" sub="Gmail, Slack, GitHub, Notion, MCP servers…" onPress={onPlug} />
            <Pressable onPress={() => onCompactNav && onCompactNav(!compactNav)} style={({ pressed }) => [n.row, pressed && { opacity: .9 }]} accessibilityRole="switch" accessibilityState={{ checked: compactNav }}>
              <View style={n.rowIc}><Text style={{ fontSize: 15 }}>▦</Text></View>
              <View style={{ flex: 1 }}><Text style={n.rowL}>Compact navigation</Text><Text style={n.rowS}>Hide bottom-bar labels to keep more room for content</Text></View>
              <View style={{ width: 42, height: 24, borderRadius: 12, padding: 3, backgroundColor: compactNav ? C.solid : C.panel2, justifyContent: 'center' }}><View style={{ width: 18, height: 18, borderRadius: 9, backgroundColor: compactNav ? '#fff' : C.muted, alignSelf: compactNav ? 'flex-end' : 'flex-start' }} /></View>
            </Pressable>
            <Row icon="⬇️" label="Check for updates" sub={checking ? 'Checking…' : (updMsg || (OTA_CREATED ? 'Bundle of ' + OTA_CREATED + ' · tap to check' : 'Tap to check for a new bundle'))} onPress={check} />
            <HostCard onManage={onServer} />
            <Row icon="🩺" label="Diagnostics" sub="Which build is running, and the last error it caught" onPress={() => setDiagOpen(true)} />
            <Row icon="🔗" label="API address" sub={host || conf().base} />
            <Pressable onPress={onOut} style={({ pressed }) => [n.row, { borderColor: '#5c2723' }, pressed && { opacity: .9 }]}>
              <View style={n.rowIc}><Text style={{ fontSize: 15 }}>🚪</Text></View>
              <View style={{ flex: 1 }}><Text style={[n.rowL, { color: C.bad }]}>Sign out</Text><Text style={n.rowS}>Clears this phone's saved sign-in</Text></View>
            </Pressable>
            <Text style={l.cap}>Your Bots keep running on the server either way — sign-out only affects this phone. Sign in with Google or the same email + password as the web app.</Text>
          </View>
        }
      />
      {diagOpen && <DiagModal onClose={() => setDiagOpen(false)} />}
    </View>
  );
}

function Row({ icon, label, sub, onPress }) {
  const body = (
    <>
      <View style={n.rowIc}><Text style={{ fontSize: 15 }}>{icon}</Text></View>
      <View style={{ flex: 1 }}><Text style={n.rowL}>{label}</Text>{!!sub && <Text style={n.rowS} numberOfLines={2}>{sub}</Text>}</View>
      {onPress ? <Text style={n.chev}>›</Text> : null}
    </>
  );
  return onPress
    ? <Pressable onPress={onPress} style={({ pressed }) => [n.row, pressed && { opacity: .9 }]}>{body}</Pressable>
    : <View style={n.row}>{body}</View>;
}

const l = StyleSheet.create({
  box: { flex: 1, backgroundColor: C.bg, justifyContent: 'center', padding: 22, gap: 8 },
  seg: { flexDirection: 'row', gap: 6, marginTop: 8, marginBottom: 2 },
  segB: { flex: 1, paddingVertical: 9, borderRadius: 999, backgroundColor: C.panel2, borderWidth: 1, borderColor: C.line, alignItems: 'center' },
  segOn: { backgroundColor: C.solid, borderColor: C.solid },
  segT: { color: C.muted, fontSize: 13.5, fontWeight: '700' },
  tiny: { color: C.muted, fontSize: 12, textDecorationLine: 'underline', marginTop: 10 },
  h1: { color: C.text, fontSize: 26, fontWeight: '900', marginBottom: 2 },
  h2: { color: C.text, fontSize: 18, fontWeight: '800' },
  cap: { color: C.muted, fontSize: 13, marginBottom: 8 },
  lbl: { color: C.muted, fontSize: 12, textTransform: 'uppercase', letterSpacing: 1 },
  inl: { backgroundColor: C.panel, borderWidth: 1, borderColor: C.line, borderRadius: 12, color: C.text, padding: 11, fontSize: 15 },
  btn: { backgroundColor: C.solid, borderRadius: 12, padding: 13, alignItems: 'center', marginTop: 6 },
  btnT: { color: C.onSolid, fontWeight: '800', fontSize: 15 },
  btnG: { backgroundColor: '#fff', borderRadius: 12, borderWidth: 1, borderColor: C.line, padding: 13, alignItems: 'center', marginTop: 6 },
  btnGT: { color: '#1f1f1f', fontWeight: '800', fontSize: 15 },
  err: { color: C.bad, fontSize: 13 },
  toggle: { flexDirection: 'row', justifyContent: 'center', marginTop: 6 },
  toggleT: { color: C.muted, fontSize: 13, textDecorationLine: 'underline' },
});

// login screen — the web app's blob card (web/style.css #login)
const lg = StyleSheet.create({
  screen: { flex: 1, backgroundColor: C.panel },
  wrap: { flexGrow: 1, justifyContent: 'center', padding: 20 },
  card: {
    alignSelf: 'center', width: '100%', maxWidth: 420,
    backgroundColor: C.bg, borderRadius: 26, overflow: 'hidden',
    paddingVertical: 34, paddingHorizontal: 24,
    elevation: 8, shadowColor: '#111', shadowOpacity: 0.08, shadowRadius: 18, shadowOffset: { width: 0, height: 6 },
  },
  blobField: { position: 'absolute', left: 0, right: 0, top: 0, bottom: 0 },
  bf: { position: 'absolute', opacity: 0.9 },
  bfGreen: { width: 58, height: 58, backgroundColor: '#22C55E', borderRadius: 29, top: 18, left: 18 },
  bfOrange: {
    width: 62, height: 58, backgroundColor: '#FF9500', top: 30, right: 16,
    borderTopLeftRadius: 34, borderTopRightRadius: 24, borderBottomRightRadius: 32, borderBottomLeftRadius: 26,
  },
  bfRed: {
    width: 24, height: 24, backgroundColor: '#FF3B30', bottom: 4, left: 16,
    borderTopLeftRadius: 10, borderTopRightRadius: 14, borderBottomRightRadius: 13, borderBottomLeftRadius: 12,
    transform: [{ rotate: '-14deg' }],
  },
  bfBlue: {
    width: 28, height: 28, backgroundColor: '#2E7CF6', bottom: 4, right: 14,
    borderTopLeftRadius: 15, borderTopRightRadius: 13, borderBottomRightRadius: 12, borderBottomLeftRadius: 16,
  },
  bfPink: {
    width: 60, height: 56, backgroundColor: '#FF2D78', bottom: -18, left: '46%',
    borderTopLeftRadius: 29, borderTopRightRadius: 31, borderBottomRightRadius: 35, borderBottomLeftRadius: 25,
  },
  inner: { gap: 12 },
  h1: { color: C.text, fontSize: 30, fontWeight: '800', letterSpacing: -0.02, textAlign: 'center', marginTop: 12 },
  cap: { color: C.muted, fontSize: 13, textAlign: 'center', marginHorizontal: 20, marginBottom: 8 },
  lbl: { marginTop: 4 },
  btn: { backgroundColor: C.solid, borderRadius: 999, paddingVertical: 14, alignItems: 'center', marginTop: 6 },
  btnT: { color: C.onSolid, fontWeight: '800', fontSize: 15 },
  divider: { flexDirection: 'row', alignItems: 'center', gap: 10, marginTop: 6, marginBottom: 2 },
  dline: { flex: 1, height: 1, backgroundColor: C.line },
  dt: { color: C.muted, fontSize: 12 },
  google: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 10,
    backgroundColor: '#fff', borderWidth: 1, borderColor: C.line, borderRadius: 999, paddingVertical: 13,
  },
  googleT: { color: '#1f1f1f', fontWeight: '700', fontSize: 15 },
  gIcon: { fontWeight: '700', fontSize: 18, color: '#4285f4' },
});

const n = StyleSheet.create({
  screen: { flex: 1, backgroundColor: C.bg },
  hdr: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 16, paddingTop: 14, paddingBottom: 10, borderBottomWidth: 1, borderColor: C.line },
  brand: { color: C.text, fontSize: 24, fontWeight: '900', letterSpacing: -.5 },
  sub: { color: C.muted, fontSize: 12.5, marginTop: 2 },
  hbtn: { width: 40, height: 40, borderRadius: 20, backgroundColor: C.panel2, borderWidth: 1, borderColor: C.line, alignItems: 'center', justifyContent: 'center' },
  badgeDot: { position: 'absolute', top: 5, right: 6, width: 9, height: 9, borderRadius: 4.5, backgroundColor: C.bad, borderWidth: 1.5, borderColor: C.panel2 },
  card: { flexDirection: 'row', alignItems: 'center', gap: 12, backgroundColor: C.panel, borderWidth: 1, borderColor: C.line, borderRadius: 18, padding: 14 },
  av: { width: 46, height: 46, borderRadius: 23, backgroundColor: C.panel2, borderWidth: 1, borderColor: C.line, alignItems: 'center', justifyContent: 'center' },
  name: { color: C.text, fontSize: 15.5, fontWeight: '800' },
  job: { color: C.muted, fontSize: 12.5 },
  pill: { backgroundColor: C.okSoft, borderWidth: 1, borderColor: C.line, borderRadius: 999, paddingHorizontal: 10, paddingVertical: 5 },
  chev: { color: C.muted, fontSize: 22, fontWeight: '600' },
  empty: { alignItems: 'center', gap: 6, padding: 30, paddingTop: 60 },
  emptyT: { color: C.text, fontSize: 19, fontWeight: '800' },
  emptyS: { color: C.muted, fontSize: 13.5, textAlign: 'center', lineHeight: 19 },
  fab: { position: 'absolute', right: 16, bottom: 72, backgroundColor: C.solid, borderRadius: 999, paddingHorizontal: 18, paddingVertical: 13, elevation: 6 },
  fabT: { color: C.onSolid, fontWeight: '800', fontSize: 15 },
  bar: { flexDirection: 'row', borderTopWidth: 1, borderColor: C.line, backgroundColor: C.panel, paddingHorizontal: 6, paddingVertical: 5, elevation: 10 },
  tabItem: { flex: 1, alignItems: 'center', gap: 1, paddingVertical: 3, borderRadius: 12 },
  tabIc: { fontSize: 19, opacity: .55 },
  tabL: { color: C.muted, fontSize: 10.5, fontWeight: '700' },
  appCard: { backgroundColor: C.panel, borderWidth: 1, borderColor: C.warn, borderRadius: 16, padding: 12, gap: 4 },
  appB: { backgroundColor: C.panel2, borderWidth: 1, borderColor: C.line, borderRadius: 999, paddingHorizontal: 11, paddingVertical: 6 },
  appOk: { color: C.ok, fontSize: 12.5, fontWeight: '800' },
  appNo: { color: C.bad, fontSize: 12.5, fontWeight: '800' },
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, backgroundColor: C.panel, borderWidth: 1, borderColor: C.line, borderRadius: 16, padding: 13 },
  rowIc: { width: 38, height: 38, borderRadius: 12, backgroundColor: C.panel2, borderWidth: 1, borderColor: C.line, alignItems: 'center', justifyContent: 'center' },
  rowL: { color: C.text, fontSize: 15, fontWeight: '700' },
  rowS: { color: C.muted, fontSize: 12, marginTop: 1 },
});
const st2 = { on: { opacity: 1, color: C.text } };
const sh = StyleSheet.create({
  banner: { backgroundColor: C.okSoft, borderTopWidth: 1, borderColor: C.line, paddingVertical: 12, paddingHorizontal: 14, justifyContent: 'center' },
  bannerT: { color: C.ok, fontWeight: '700', fontSize: 13 },
});
const m = StyleSheet.create({
  scrim: { position: 'absolute', inset: 0, backgroundColor: 'rgba(0,0,0,.65)', alignItems: 'center', justifyContent: 'center', padding: 20 },
  modal: { width: '100%', backgroundColor: C.panel, borderWidth: 1, borderColor: C.line, borderRadius: 18, padding: 16, gap: 8, maxHeight: '88%' },
  emojiRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginTop: 4 },
  emojiB: { width: 40, height: 40, borderRadius: 12, borderWidth: 1, borderColor: C.line, backgroundColor: C.panel2, alignItems: 'center', justifyContent: 'center' },
  emojiOn: { borderColor: C.solid, backgroundColor: C.solid, opacity: .95 },
  chip: { flexDirection: 'row', alignItems: 'center', gap: 6, borderRadius: 999, borderWidth: 1, borderColor: C.line, backgroundColor: C.panel2, paddingHorizontal: 12, paddingVertical: 8, maxWidth: 190 },
  chipOn: { borderColor: C.solid, backgroundColor: C.solid },
  chipT: { color: C.muted, fontSize: 13, fontWeight: '600', flexShrink: 1 },
  chipTOn: { color: C.onSolid },
  toolRow: { flexDirection: 'row', alignItems: 'center', gap: 10, backgroundColor: C.panel2, borderWidth: 1, borderColor: C.line, borderRadius: 12, paddingHorizontal: 10, paddingVertical: 8 },
  toolOn: { borderColor: C.ok, backgroundColor: '#12261c' },
  memList: { gap: 4, maxWidth: '100%' },
  memRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
});
const st3 = { gap: { flex: 1 } };


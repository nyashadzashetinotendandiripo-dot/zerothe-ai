import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { View, Text, TextInput, Pressable, FlatList, StyleSheet, KeyboardAvoidingView, Platform, Image, ActivityIndicator, ScrollView, Alert, Linking, Animated, Easing, Dimensions, Modal } from 'react-native';
import Svg, { Circle, Path, Text as SvgText } from 'react-native-svg';
import { WebView } from 'react-native-webview';
import { api, API_BASE, conf, agentMessages, threadExportText } from './session';
import md from './md';
import { aiBody, uiPlain, uiStreamText } from './widgets';
import { Icon, Dot } from './uikit';
import { breadcrumb, note, noteOnce } from './diag';
import * as ImagePicker from 'expo-image-picker';
import * as DocumentPicker from 'expo-document-picker';
import * as FileSystem from 'expo-file-system/legacy';
import * as Sharing from 'expo-sharing';
import * as Clipboard from 'expo-clipboard';

// Chat theme: light default, dark toggle (feature 9).
const C = {
  light: { BG: '#F6F7FB', PANEL: '#EFF2F8', BUBBLE: '#FFFFFF', CARD: '#FFFFFF', TEXT: '#0F172A', MUTED: '#6B7280', LINE: '#E5E9F2', ACCENT: '#2563EB', OFF: '#D7DEEB', SOFT: '#EAF0FF', BORDER: '#C9D8FF' },
  dark:  { BG: '#0B1120', PANEL: '#151E31', BUBBLE: '#1A2437', CARD: '#141C2B', TEXT: '#E8EDF7', MUTED: '#94A3B8', LINE: '#2A3549', ACCENT: '#7DA2FF', OFF: '#334155', SOFT: '#1E2A42', BORDER: '#2C3B57' },
};
// Status ink (fixed, both palettes): online green, working blue, attention amber, error red.
const ST_OK = '#16A34A', ST_WORK = '#2563EB', ST_WARN = '#D97706', ST_BAD = '#E5484D';
// Module constants must not reference the component's `theme` state from any
// place inline (module scope) â€” use the light palette here. Otherwise the
// bundle crashes at require time: ReferenceError: Property 'theme' doesn't exist.
// The palette is mutable so the in-chat theme toggle can repaint the screen.
// Every binding below is re-assigned by applyTheme(), and the stylesheet is
// rebuilt so surfaces (cards, bubbles, composer) follow the theme too.
let themeKey = 'light';
const t = (key) => C[themeKey][key];
let BG = t('BG');
let PANEL = t('PANEL');
let BUBBLE = t('BUBBLE');
let CARD = t('CARD');
let TEXT = t('TEXT');
let MUTED = t('MUTED');
let LINE = t('LINE');
let ACCENT = t('ACCENT');
let OFF = t('OFF');
let SOFT = t('SOFT');
let BORDER = t('BORDER');

function AnsRow({ onSend, placeholder, secure = false }) {
  const [v, setV] = useState('');
  const go = () => { const t = v.trim(); if (t) { onSend(t); setV(''); } };
  return (
    <View style={{ flexDirection: 'row', gap: 8, marginTop: 8 }}>
      <TextInput
        value={v}
        onChangeText={setV}
        placeholder={placeholder}
        placeholderTextColor={MUTED}
        style={st.ansIn}
        autoCapitalize="none"
        autoCorrect={false}
        secureTextEntry={secure}
        accessibilityHint={secure ? 'This value is hidden and sent once for the current action.' : undefined}
        returnKeyType="send"
        onSubmitEditing={go}
      />
      <Pressable onPress={go} style={({ pressed }) => [st.ansBtn, pressed && { opacity: 0.85 }]}>
        <Text style={st.ansBtnT}>Send</Text>
      </Pressable>
    </View>
  );
}

function SecureLoginForm({ onSend, hint }) {
  const [username, setUsername] = useState(hint || '');
  const [password, setPassword] = useState('');
  const [remember, setRemember] = useState(false);
  return (
    <View style={{ gap: 7, marginTop: 8 }}>
      <Text style={{ color: MUTED, fontSize: 11.5 }}>Credentials go directly to the browser sign-in form and are not added to chat history.</Text>
      <TextInput value={username} onChangeText={setUsername} placeholder="Email or username" placeholderTextColor={MUTED} autoCapitalize="none" autoCorrect={false} keyboardType="email-address" style={st.ansIn} />
      <TextInput value={password} onChangeText={setPassword} placeholder="Password" placeholderTextColor={MUTED} autoCapitalize="none" autoCorrect={false} secureTextEntry style={st.ansIn} />
      <Pressable onPress={() => setRemember(!remember)} style={{ flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 4 }} accessibilityRole="checkbox" accessibilityState={{ checked: remember }}>
        <View style={{ width: 19, height: 19, borderRadius: 5, borderWidth: 1.5, borderColor: remember ? ACCENT : '#AAB3C2', backgroundColor: remember ? ACCENT : 'transparent', alignItems: 'center', justifyContent: 'center' }}><Text style={{ color: '#fff', fontSize: 12, fontWeight: '900' }}>{remember ? '✓' : ''}</Text></View>
        <Text style={{ color: MUTED, fontSize: 11.5 }}>Save in encrypted credential vault for this site</Text>
      </Pressable>
      <Pressable disabled={!password} onPress={() => onSend({ username, password, remember })} style={{ alignSelf: 'flex-start', borderRadius: 999, paddingHorizontal: 14, paddingVertical: 8, backgroundColor: password ? ACCENT : OFF }}>
        <Text style={{ color: '#fff', fontWeight: '800', fontSize: 12 }}>Continue securely</Text>
      </Pressable>
    </View>
  );
}

function fmtT(it) {
  const d2 = parseDate(it);
  return d2 ? d2.toTimeString().slice(0, 5) : '';
}

function _fmtSize(n) {
  if (n == null) return '';
  for (const unit of ['B', 'KB', 'MB', 'GB']) {
    if (n < 1024) return unit === 'B' ? n + ' ' + unit : n.toFixed(2) + ' ' + unit;
    n /= 1024;
  }
  return n.toFixed(2) + ' TB';
}

const MAX_ATTACHMENT_BYTES = 12 * 1024 * 1024;
const pendingMessageFile = (threadId) => (FileSystem.documentDirectory || '') + 'pending-message-' + String(threadId || '').replace(/[^a-zA-Z0-9_-]/g, '_') + '.json';
const pendingQueue = (value) => Array.isArray(value) ? value : (value && typeof value === 'object' ? [value] : []);
function mcpAppResource(raw, csp) {
  const list = (key) => Array.isArray(csp && csp[key]) ? csp[key].filter((x) => typeof x === 'string' && /^(?:https:\/\/[A-Za-z0-9.-]+(?::\d{1,5})?|wss:\/\/[A-Za-z0-9.-]+(?::\d{1,5})?)$/.test(x)).slice(0, 24) : [];
  const urls = (key) => list(key).join(' ') || "'none'";
  const policy = [
    "default-src 'none'",
    "script-src 'unsafe-inline' 'unsafe-eval' data: " + urls('resourceDomains'),
    "style-src 'unsafe-inline' data: " + urls('resourceDomains'),
    "img-src data: blob: " + urls('resourceDomains'),
    "font-src data: " + urls('resourceDomains'),
    "media-src data: blob: " + urls('resourceDomains'),
    "connect-src " + urls('connectDomains'),
    "frame-src " + urls('frameDomains'),
    "base-uri 'self' " + urls('baseUriDomains'),
    "object-src 'none'", "form-action 'none'",
  ].join('; ');
  let html = String(raw || '');
  if (!/<html(?:\s[^>]*)?>/i.test(html)) html = `<!doctype html><html><head></head><body>${html}</body></html>`;
  if (!/<head(?:\s[^>]*)?>/i.test(html)) html = html.replace(/<html(?:\s[^>]*)?>/i, (m) => `${m}<head></head>`);
  const tag = `<meta http-equiv="Content-Security-Policy" content="${policy.replace(/&/g, '&amp;').replace(/\"/g, '&quot;')}">`;
  return html.replace(/<head(?:\s[^>]*)?>/i, (m) => m + tag);
}
function mcpAppDocument() {
  return `<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-src about:; connect-src 'none'; object-src 'none'; base-uri 'none'"><style>html,body,#view{margin:0;width:100%;height:100%;border:0;overflow:hidden}#view{display:block;background:white}</style></head><body><iframe id="view" title="MCP App" sandbox="allow-scripts" referrerpolicy="no-referrer"></iframe><script>(function(){var frame=document.getElementById('view'),ready=false;function nativeSend(m){try{window.ReactNativeWebView.postMessage(JSON.stringify({__mcpAppMessage:m}));}catch(e){}}function sendToView(m){if(frame&&frame.contentWindow)frame.contentWindow.postMessage(m,'*');}window.__mcpHostSend=function(m){if(!m||typeof m!=='object')return;if(m.method==='ui/notifications/sandbox-resource-ready'){var p=m.params||{};if(typeof p.html==='string')frame.srcdoc=p.html;return;}sendToView(m);};frame.addEventListener('load',function(){if(!ready){ready=true;nativeSend({jsonrpc:'2.0',method:'ui/notifications/sandbox-proxy-ready',params:{}});}});window.addEventListener('message',function(e){if(e.source!==frame.contentWindow)return;var m=e.data;if(!m||typeof m!=='object')return;if(typeof m.method==='string'&&m.method.indexOf('ui/notifications/sandbox-')===0)return;nativeSend(m);});})();</script></body></html>`;
}

function McpAppFrame({ app, callId, botId, threadId, send, displayMode, onDisplayMode, onHeight, theme, height }) {
  const ref = useRef(null);
  const initialized = useRef(false);
  const declaredModes = useRef(['inline']);
  const sendHost = (message) => {
    try {
      if (!ref.current) return;
      const packet = JSON.stringify(message).replace(/</g, '\\u003c');
      ref.current.injectJavaScript(`window.__mcpHostSend(${packet});true;`);
    } catch (_e) {}
  };
  useEffect(() => {
    if (initialized.current) sendHost({ jsonrpc: '2.0', method: 'ui/notifications/host-context-changed', params: { theme } });
  }, [theme]);
  const respond = (message, result, error) => {
    if (!ref.current || message?.id == null) return;
    sendHost(error ? { jsonrpc: '2.0', id: message.id, error: { code: -32000, message: String(error) } } : { jsonrpc: '2.0', id: message.id, result });
  };
  return <WebView ref={ref} originWhitelist={['about:blank']} javaScriptEnabled domStorageEnabled={false} allowFileAccess={false}
    allowUniversalAccessFromFileURLs={false} mixedContentMode="never" source={{ html: mcpAppDocument() }}
    style={{ width: '100%', height: displayMode === 'fullscreen' ? '100%' : (displayMode === 'pip' ? 190 : (height || 300)), backgroundColor: '#fff' }}
    onShouldStartLoadWithRequest={(request) => request.url === 'about:blank'}
    onMessage={(ev) => {
      let msg; try { const outer = JSON.parse(ev.nativeEvent.data || '{}'); msg = outer.__mcpAppMessage || outer; if (typeof msg === 'string') msg = JSON.parse(msg); } catch (_e) { return; }
      if (!msg || typeof msg !== 'object') return;
      if (msg.method === 'ui/notifications/sandbox-proxy-ready') {
        sendHost({ jsonrpc: '2.0', method: 'ui/notifications/sandbox-resource-ready', params: { html: mcpAppResource(app.html, app.csp) } });
        return;
      }
      if (msg.method === 'ui/initialize') {
        const declared = msg.params?.appCapabilities?.availableDisplayModes;
        declaredModes.current = Array.isArray(declared) ? declared.filter((x) => ['inline', 'fullscreen', 'pip'].includes(x)) : ['inline'];
        respond(msg, { protocolVersion: msg.params?.protocolVersion || '2026-01-26', hostInfo: { name: 'ZerotheBot', version: '1.0' },
          hostCapabilities: { openLinks: {}, serverTools: { listChanged: false }, serverResources: { listChanged: false }, sandbox: { permissions: {}, csp: app.csp || {} } },
          hostContext: { toolInfo: { id: callId, tool: app.tool || {} }, theme: theme || 'light', displayMode,
            availableDisplayModes: ['inline', 'fullscreen', 'pip'], containerDimensions: { maxWidth: Math.max(320, Dimensions.get('window').width - 20), maxHeight: Math.max(480, Dimensions.get('window').height - 80) },
            locale: Intl.DateTimeFormat().resolvedOptions().locale || 'en', timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
            styles: { variables: theme === 'dark' ? {
              '--color-background-primary': '#111827', '--color-background-secondary': '#1F2937',
              '--color-text-primary': '#F9FAFB', '--color-text-secondary': '#D1D5DB', '--color-border-primary': '#374151',
              '--color-accent': '#3B82F6', '--font-sans': 'system-ui, sans-serif',
            } : {
              '--color-background-primary': '#FFFFFF', '--color-background-secondary': '#F3F6FC',
              '--color-text-primary': '#111827', '--color-text-secondary': '#475569', '--color-border-primary': '#E5E9F2',
              '--color-accent': '#2563EB', '--font-sans': 'system-ui, sans-serif',
            } },
            platform: 'mobile', deviceCapabilities: { touch: true, hover: false } } });
        return;
      }
      if (msg.method === 'ui/notifications/initialized' || msg.method === 'notifications/initialized') {
        initialized.current = true;
        sendHost({ jsonrpc: '2.0', method: 'ui/notifications/tool-input', params: { arguments: app.tool?.arguments || {} } });
        sendHost({ jsonrpc: '2.0', method: 'ui/notifications/tool-result', params: app.tool_result || { content: [] } });
        return;
      }
      if (String(msg.method || '').startsWith('ui/notifications/sandbox-')) return;
      if (msg.method === 'ui/notifications/size-changed') { const h = Number(msg.params?.height); if (Number.isFinite(h)) onHeight?.(Math.max(180, Math.min(850, Math.round(h)))); return; }
      if (msg.method === 'ping') { respond(msg, {}); return; }
      if (msg.id != null && !initialized.current) { respond(msg, null, 'Complete the MCP App initialize handshake before sending requests.'); return; }
      if (msg.method === 'tools/list' || msg.method === 'resources/list') {
        if (!app.server_id || !botId) { respond(msg, null, 'This app is not linked to an authorized MCP server.'); return; }
        const suffix = msg.method === 'tools/list' ? 'tools' : 'resources';
        api(`/api/mcp/${encodeURIComponent(app.server_id)}/apps/${suffix}?bot_id=${encodeURIComponent(botId)}`).then((out) => respond(msg, out)).catch((e) => respond(msg, null, e.message || 'List could not be loaded.'));
        return;
      }
      if (msg.method === 'ui/message') {
        const content = msg.params?.content;
        const prompt = Array.isArray(content) ? content.map((x) => x?.text || '').join('\n') : (content && typeof content === 'object' ? String(content.text || '') : String(msg.params?.text || ''));
        if (prompt.trim()) send(prompt.trim()); respond(msg, {}); return;
      }
      if (msg.method === 'ui/open-link') {
        const url = String(msg.params?.url || '');
        if (!/^https:\/\//i.test(url)) { respond(msg, null, 'Only HTTPS links can be opened.'); return; }
        Alert.alert('Open link?', url, [{ text: 'Cancel', style: 'cancel', onPress: () => respond(msg, null, 'User cancelled.') }, { text: 'Open', onPress: () => { Linking.openURL(url).catch(() => {}); respond(msg, {}); } }]); return;
      }
      if (msg.method === 'tools/call') {
        const name = String(msg.params?.name || ''), args = msg.params?.arguments && typeof msg.params.arguments === 'object' ? msg.params.arguments : {};
        if (!app.server_id || !botId) { respond(msg, null, 'This app is not linked to an authorized bot connector.'); return; }
        Alert.alert('Allow connector action?', `${app.server_name || 'MCP connector'} wants to run “${name}”.\n\nReview the arguments before continuing:\n${JSON.stringify(redactMcpArgs(args)).slice(0, 900)}`, [
          { text: 'Cancel', style: 'cancel', onPress: () => respond(msg, null, 'User cancelled this action.') },
          { text: 'Allow once', onPress: async () => { try { const out = await api(`/api/mcp/${encodeURIComponent(app.server_id)}/apps/call`, { method: 'POST', body: JSON.stringify({ bot_id: botId, name, arguments: args, confirmed: true }) }); respond(msg, out); sendHost({ jsonrpc: '2.0', method: 'ui/notifications/tool-result', params: out }); }
            catch (e) { const message = e.message || 'Connector action failed.'; sendHost({ jsonrpc: '2.0', method: 'ui/notifications/tool-result', params: { content: [{ type: 'text', text: String(message).slice(0, 2000) }], isError: true } }); respond(msg, null, message); } } },
        ]); return;
      }
      if (msg.method === 'resources/read') {
        if (!app.server_id || !botId) { respond(msg, null, 'This app is not linked to an authorized MCP server.'); return; }
        api(`/api/mcp/${encodeURIComponent(app.server_id)}/apps/resource`, { method: 'POST', body: JSON.stringify({ bot_id: botId, uri: String(msg.params?.uri || '') }) }).then((out) => respond(msg, out)).catch((e) => respond(msg, null, e.message || 'Resource read failed.')); return;
      }
      if (msg.method === 'ui/update-model-context') {
        if (!app.server_id || !botId || !threadId) { respond(msg, null, 'This app is not linked to an authorized conversation.'); return; }
        api(`/api/mcp/${encodeURIComponent(app.server_id)}/apps/context`, { method: 'POST', body: JSON.stringify({ bot_id: botId, thread_id: threadId, context: msg.params || {} }) }).then((out) => respond(msg, out)).catch((e) => respond(msg, null, e.message || 'Context could not be saved.')); return;
      }
      if (msg.method === 'ui/request-display-mode') {
        const requested = String(msg.params?.mode || 'inline');
        const next = declaredModes.current.includes(requested) && ['inline', 'fullscreen', 'pip'].includes(requested) ? requested : displayMode;
        respond(msg, { mode: next });
        if (next !== displayMode) { onDisplayMode?.(next); sendHost({ jsonrpc: '2.0', method: 'ui/notifications/host-context-changed', params: { displayMode: next } }); }
        return;
      }
      if (msg.method === 'notifications/message' || msg.method === 'ui/resource-teardown' || msg.method === 'ui/notifications/request-teardown') { if (msg.id != null) respond(msg, {}); return; }
      if (msg.id != null) respond(msg, null, 'Unsupported MCP App request method: ' + String(msg.method || ''));
    }} />;
}
function redactMcpArgs(value) {
  if (Array.isArray(value)) return value.slice(0, 30).map(redactMcpArgs);
  if (!value || typeof value !== 'object') return value;
  const out = {};
  Object.keys(value).slice(0, 50).forEach((key) => {
    out[key] = /password|secret|token|api.?key|credential|authorization/i.test(key) ? '[hidden]' : redactMcpArgs(value[key]);
  });
  return out;
}

function ImageMarkupEditor({ image, onClose, onSave }) {
  const [natural, setNatural] = useState({ width: 1, height: 1 });
  const [noteText, setNoteText] = useState('');
  const [anchor, setAnchor] = useState({ x: 0.5, y: 0.5 });
  const [strokes, setStrokes] = useState((image && image.markup && image.markup.strokes) || []);
  const [comments, setComments] = useState((image && image.markup && image.markup.comments) || []);
  const [frame, setFrame] = useState({ width: Dimensions.get('window').width - 32, height: Dimensions.get('window').height * 0.55 });
  const current = useRef([]);
  const scale = Math.min(frame.width / natural.width, frame.height / natural.height);
  const width = Math.max(1, natural.width * (Number.isFinite(scale) ? scale : 1));
  const height = Math.max(1, natural.height * (Number.isFinite(scale) ? scale : 1));
  const uri = image && (image.uri || ('data:' + image.type + ';base64,' + image.data));
  const point = (event) => ({ x: Math.max(0, Math.min(1, event.nativeEvent.locationX / width)), y: Math.max(0, Math.min(1, event.nativeEvent.locationY / height)) });
  const touchStart = (event) => { const p = point(event); current.current = [p]; setAnchor(p); };
  const touchMove = (event) => { const p = point(event); if (current.current.length < 100) current.current = [...current.current, p]; setAnchor(p); };
  const touchEnd = () => { if (current.current.length > 1) setStrokes((prev) => [...prev, current.current]); current.current = []; };
  const addComment = () => {
    const text = noteText.trim();
    if (!text) return;
    if (comments.length >= 20) { Alert.alert('Comment limit reached', 'An image can have up to 20 numbered comments.'); return; }
    setComments((prev) => [...prev, { x: anchor.x, y: anchor.y, text: text.slice(0, 500) }]);
    setNoteText('');
  };
  return (
    <Modal visible animationType="slide" onRequestClose={onClose}>
      <View style={{ flex: 1, backgroundColor: '#F6F7FB', paddingTop: 20, paddingHorizontal: 16, paddingBottom: 20 }}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10, marginBottom: 12 }}>
          <Text style={{ color: '#0F172A', fontSize: 18, fontWeight: '800', flex: 1 }}>Mark up image</Text>
          <Pressable onPress={onClose} hitSlop={8}><Text style={{ color: '#475569', fontWeight: '700' }}>Cancel</Text></Pressable>
        </View>
        <Text style={{ color: '#64748B', fontSize: 12, marginBottom: 8 }}>Draw over the image. Tap where a numbered comment should point, write the change request, then save.</Text>
        <View style={{ flex: 1, minHeight: 180, alignItems: 'center', justifyContent: 'center' }} onLayout={(e) => setFrame({ width: Math.max(1, e.nativeEvent.layout.width), height: Math.max(1, e.nativeEvent.layout.height * 0.78) })}>
          <View style={{ width, height, maxWidth: '100%', backgroundColor: '#fff', overflow: 'hidden' }} onStartShouldSetResponder={() => true} onMoveShouldSetResponder={() => true} onResponderGrant={touchStart} onResponderMove={touchMove} onResponderRelease={touchEnd} onResponderTerminate={touchEnd}>
            {!!uri && <Image source={{ uri }} resizeMode="stretch" onLoad={(e) => setNatural({ width: Math.max(1, e.nativeEvent.source.width || 1), height: Math.max(1, e.nativeEvent.source.height || 1) })} style={{ position: 'absolute', width: '100%', height: '100%' }} />}
            <Svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} pointerEvents="none">
              {[...strokes, ...(current.current.length > 1 ? [current.current] : [])].map((stroke, i) => <Path key={'s' + i} d={(stroke || []).map((p, j) => `${j ? 'L' : 'M'} ${Number(p.x || 0) * width} ${Number(p.y || 0) * height}`).join(' ')} stroke="#EF4444" strokeWidth={3} fill="none" strokeLinecap="round" strokeLinejoin="round" />)}
              {comments.map((c, i) => <React.Fragment key={'c' + i}><Circle cx={c.x * width} cy={c.y * height} r={13} fill="#2563EB" /><SvgText x={c.x * width} y={c.y * height + 4} fontSize="11" fontWeight="bold" fill="#fff" textAnchor="middle">{String(i + 1)}</SvgText></React.Fragment>)}
            </Svg>
          </View>
        </View>
        <View style={{ flexDirection: 'row', gap: 8, marginVertical: 8 }}>
          <TextInput value={noteText} onChangeText={setNoteText} placeholder={`Comment for point ${comments.length + 1}`} placeholderTextColor="#6B7280" style={{ flex: 1, backgroundColor: '#fff', borderWidth: 1, borderColor: '#E5E9F2', borderRadius: 12, paddingHorizontal: 12, color: '#0F172A' }} />
          <Pressable onPress={addComment} style={{ backgroundColor: '#EAF0FE', borderRadius: 12, justifyContent: 'center', paddingHorizontal: 14 }}><Text style={{ color: '#2563EB', fontWeight: '800' }}>Add point</Text></Pressable>
        </View>
        <ScrollView keyboardShouldPersistTaps="handled" style={{ maxHeight: 130 }}>
          {comments.map((c, i) => <View key={i} style={{ flexDirection: 'row', gap: 8, marginVertical: 3, alignItems: 'center' }}><Text style={{ color: '#2563EB', fontWeight: '900' }}>{i + 1}.</Text><Text style={{ color: '#0F172A', flex: 1, fontSize: 12 }}>{c.text}</Text><Pressable onPress={() => setComments((prev) => prev.filter((_x, j) => j !== i))}><Text style={{ color: '#E5484D' }}>Remove</Text></Pressable></View>)}
        </ScrollView>
        <View style={{ flexDirection: 'row', gap: 8, marginTop: 8 }}>
          <Pressable onPress={() => { setStrokes([]); setComments([]); }} style={{ flex: 1, borderWidth: 1, borderColor: '#E5E9F2', borderRadius: 13, padding: 12, alignItems: 'center' }}><Text style={{ color: '#475569', fontWeight: '700' }}>Clear marks</Text></Pressable>
          <Pressable onPress={() => onSave({ strokes: strokes.slice(0, 12), comments: comments.slice(0, 20) })} style={{ flex: 1, backgroundColor: '#2563EB', borderRadius: 13, padding: 12, alignItems: 'center' }}><Text style={{ color: '#fff', fontWeight: '800' }}>Save markup</Text></Pressable>
        </View>
      </View>
    </Modal>
  );
}

// Upload files as multipart data as soon as they are selected.  The message
// request then carries small file IDs instead of embedding megabytes of base64
// in JSON (which was the main source of mobile timeouts and duplicate sends).
async function uploadChatFile(uri, name, mime) {
  const form = new FormData();
  form.append('file', { uri, name: name || 'file.bin', type: mime || 'application/octet-stream' });
  const result = await api('/api/files/upload', { method: 'POST', body: form, timeout: 90000 });
  const a = result && result.attachment;
  if (!a || !result.file_id) throw new Error('The server did not register the attachment.');
  return { ...a, file_id: result.file_id, uri };
}

function parseDate(it) {
  const v = it && it.ts;
  if (v == null) return null;
  if (typeof v === 'number' || (typeof v === 'string' && /^\d+(\.\d+)?$/.test(v))) {
    const n = Number(v);
    if (!isFinite(n) || n <= 0) return null;
    const d = new Date(n > 1e12 ? n : n * 1000);
    return isNaN(d.getTime()) ? null : d;
  }
  const d = new Date(String(v));
  return isNaN(d.getTime()) ? null : d;
}

const REACTS = ['ðŸ‘', 'â¤ï¸', 'ðŸŽ‰', 'ðŸ˜„', 'ðŸš€', 'ðŸ‘€'];

// extra separators and blank lines while leaving Markdown headings for the renderer.
function plainText(src) {
  const clean = (part) => {
    let t = part;
    t = t.replace(/^[ \t]*([-*_])\1{2,}[ \t]*$/gm, '');        // ---, ***, ___ rules
    t = t.replace(/^[ \t]*>[ \t]?/gm, '');                     // block quotes
    t = t.replace(/[ \t]+$/gm, '');                            // trailing spaces
    t = t.replace(/\n{3,}/g, '\n\n');                          // extra blank lines
    return t;
  };
  const parts = String(src == null ? '' : src).split(/```/);
  // Odd segments are fenced code â€” leave them byte-for-byte alone.
  return parts.map((p, i) => (i % 2 ? '```' + p + '```' : clean(p))).join('').trim();
}

// If a model forgets a UI block while explicitly asking the user to choose,
// turn its short bullet/numbered choices into safe, ordinary chat replies automatically.
function suggestedReplies(src) {
  const text = uiPlain(String(src || '')).trim();
  if (!text || !/(\?|choose|pick one|which option|which would|would you prefer|select one|reply with|tell me which)/i.test(text)) return [];
  const lines = text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  // Only treat actual list items as choices. This avoids echoing the bot's own
  // question/greeting back as a "suggested reply" (QA bug: bot greeting was shown
  // as a tappable suggestion, which is not a plausible user reply).
  const options = [];
  // Anti-echo: a choice that is already explained in a NON-list line of the
  // answer is not a suggestion, it is a repeat. Drop those labels so chips
  // only offer genuinely new next steps, not the answer read back.
  const proseEcho = lines.filter((l) => !/^(?:[-*\u2022]|\d+[.)])\s+/.test(l)).join('\n').toLowerCase();
  for (const line of lines) {
    const m = line.match(/^(?:[-*\u2022]|\d+[.)])\s+(.+)/);
    if (!m) continue;
    const label = m[1].replace(/[.!?]+$/, '').trim();
    if (!label || label.length > 100 || /^https?:\/\//i.test(label)) continue;
    // Skip labels that are basically the whole message/question echoed back.
    if (text.length < 220 && label.toLowerCase() === text.toLowerCase().replace(/[.!?]+$/, '').trim()) continue;
    if (label.length >= 8 && proseEcho.includes(label.toLowerCase())) continue;
    options.push(label);
  }
  const uniq = [...new Set(options)];
  if (uniq.length >= 2) return uniq.slice(0, 4).map((label) => ({ label, reply: label }));

  // Turn natural either/or questions into taps too. This gives users a clear
  // next step when a provider asks in prose and forgets to emit a ui block.
  const eitherOr = text.match(/\b(?:want me to|would you like me to|do you want me to|should i|choose|pick)\s+(.+?)\s*,?\s+or\s+(.+?)(?:\?|$)/i);
  if (eitherOr) {
    const first = eitherOr[1].replace(/[.!?]+$/, '').trim();
    const other = eitherOr[2].replace(/[.!?]+$/, '').trim();
    const firstLabel = first ? first.charAt(0).toUpperCase() + first.slice(1) : '';
    const secondLabel = /specific|something else|another request|different task/i.test(other)
      ? 'I have a specific request'
      : (other ? other.charAt(0).toUpperCase() + other.slice(1) : '');
    return [firstLabel, secondLabel].filter((label) => label && label.length <= 80).map((label) => ({ label, reply: label }));
  }

  const yesNo = text.match(/\b(?:want me to|would you like me to|do you want me to|should i)\s+(.+?)\?/i);
  if (yesNo && yesNo[1].length <= 70) {
    const action = yesNo[1].replace(/[.!?]+$/, '').trim();
    const label = action.charAt(0).toUpperCase() + action.slice(1);
    return [{ label: 'Yes, ' + label, reply: 'Yes, ' + action }, { label: 'No, thanks', reply: 'No, thanks' }];
  }
  return [];
}

// Living backdrop: two slow aurora glows over near-black. Cheap (native driver),
// non-interactive, and sits behind the message list so the chat feels alive.
function ChatBackdrop() {
  const a = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    const loop = Animated.loop(Animated.sequence([
      Animated.timing(a, { toValue: 1, duration: 11000, easing: Easing.inOut(Easing.quad), useNativeDriver: true }),
      Animated.timing(a, { toValue: 0, duration: 11000, easing: Easing.inOut(Easing.quad), useNativeDriver: true }),
    ]));
    loop.start();
    return () => loop.stop();
  }, [a]);
  const teal = a.interpolate({ inputRange: [0, 1], outputRange: [0.10, 0.22] });
  const indigo = a.interpolate({ inputRange: [0, 1], outputRange: [0.16, 0.07] });
  return (
    <View pointerEvents="none" style={StyleSheet.absoluteFill}>
      <Animated.View style={{
        position: 'absolute', top: -140, left: -120, width: 380, height: 380, borderRadius: 190,
        backgroundColor: '#00a884', opacity: teal,
        transform: [{ scale: a.interpolate({ inputRange: [0, 1], outputRange: [0.9, 1.15] }) }],
      }} />
      <Animated.View style={{
        position: 'absolute', bottom: 40, right: -150, width: 420, height: 420, borderRadius: 210,
        backgroundColor: '#5b7cfa', opacity: indigo,
        transform: [{ scale: a.interpolate({ inputRange: [0, 1], outputRange: [1.1, 0.92] }) }],
      }} />
      <View style={{ position: 'absolute', top: '34%', right: -80, width: 220, height: 220, borderRadius: 110, backgroundColor: '#00d4a0', opacity: 0.045 }} />
    </View>
  );
}

const TOOL_GLYPH = { running: 'running', ok: 'done', error: 'error', denied: 'denied', blocked: 'blocked' };
const RECOVERY_LABEL = {
  approve: 'Review and approve the requested action',
  reconnect: 'Reconnect the provider or connector',
  retry: 'Retry the failed step',
  review_task: 'Review the task details and input',
  open_usage: 'Review usage and provider billing settings',
  start_new_chat: 'Start a new chat with a shorter request',
  open_computer: 'Reopen the Bot computer and retry',
};

// One assistant message can carry several rows (the text plus each tool call), and
// they share the message id â€” so identity needs the type and the tool call id.
// Never index-based: keys must stay stable across polls or the list re-mounts.
const asText = (v) => (v == null ? '' : (typeof v === 'string' ? v : (typeof v === 'number' ? String(v) : '')));
const visibleMessageText = (v) => asText(v).replace(/\s*<untrusted_attachment>[\s\S]*?<\/untrusted_attachment>\s*/g, '\n').trim();
const asList = (v) => (Array.isArray(v) ? v : []);
const keyOf = (i) => asText(i && i.id) + '|' + asText(i && i.type) + '|' + asText(i && i.call_id);

export default function Chat(props) {
  return <ChatBoundary><ChatScreen {...props} /></ChatBoundary>;
}

// A chat that cannot draw one message must not take the whole app with it: show
// a reload button and stay signed in.
class ChatBoundary extends React.Component {
  constructor(props) { super(props); this.state = { err: null }; }
  static getDerivedStateFromError(err) { return { err }; }
  componentDidCatch(err, info) { note('render', err, 'chat screen'); }
  render() {
    if (this.state.err) {
      return (
        <View style={{ flex: 1, backgroundColor: BG, alignItems: 'center', justifyContent: 'center', padding: 26, gap: 10 }}>
          <Icon name="wrench" size={34} color={C.muted} />
          <Text style={{ color: TEXT, fontSize: 17, fontWeight: '800' }}>This chat hit a snag</Text>
          <Text style={{ color: MUTED, fontSize: 13, textAlign: 'center' }}>{String((this.state.err && this.state.err.message) || 'Unknown error')}</Text>
          <Pressable onPress={() => this.setState({ err: null })} style={{ backgroundColor: '#00a884', borderRadius: 999, paddingHorizontal: 22, paddingVertical: 11, marginTop: 6 }}>
            <Text style={{ color: '#fff', fontWeight: '800' }}>Reload the chat</Text>
          </Pressable>
          <Text style={{ color: MUTED, fontSize: 11.5, textAlign: 'center' }}>Your Bots keep running on the server â€” nothing was lost.</Text>
        </View>
      );
    }
    return this.props.children;
  }
}

function ChatScreen({ thread, threads, botId, approvalMode = 'ask', botName: propsBotName, onSwitch, onBack, onGoSkills, onEvent, onMenu, modalOpenRef, onNewChat, onThreadsRefresh }) {
  const ins = useSafeAreaInsets();
  // The app passes the active bot separately from the minimal thread object.
  // Keep one authoritative ID for browser takeover and screen input requests.
  const activeBotId = asText(botId || (thread && (thread.botId || thread.bot_id)) || '');
  const [approvalModeLocal, setApprovalModeLocal] = useState(approvalMode);
  useEffect(() => { setApprovalModeLocal(approvalMode || 'ask'); }, [botId, approvalMode]);
  const [items, setItems] = useState([]);
  const [apps, setApps] = useState([]);              // pending approvals on this thread
  const [accessSelection, setAccessSelection] = useState({});
  const [streams, setStreams] = useState({});        // stream_id -> accumulated text
  const [busy, setBusy] = useState(null);            // {status, steps}
  const [execOpen, setExecOpen] = useState(false);   // execution summary expanded (default: slim collapsed bar)
  const [replyTo, setReplyTo] = useState(null);
  const [pick, setPick] = useState(null);            // bubble long-pressed for react/reply
  const [expandedMsgs, setExpandedMsgs] = useState({}); // long-message Show more state
  const [quickActions, setQuickActions] = useState(null);  // {item, x, y} for quick-action menu
  const [text, setText] = useState('');
  const composerRef = useRef(null);
  const sendLockRef = useRef(false);
  const queuedTapRef = useRef([]);   // widget/suggestion taps made while a turn runs: queued, never dropped
  const failedRequestRef = useRef(null);
  const sendRef = useRef(null);
  const queueReadyRef = useRef(false);
  const onlineBeforeRef = useRef(false);
  const [spaceSaving, setSpaceSaving] = useState(false);
  const [loading, setLoading] = useState(true);
  const [liveFull, setLiveFull] = useState(false);
  const [liveUrl, setLiveUrl] = useState('');
  const [liveBusy, setLiveBusy] = useState(false);
  const [liveErr, setLiveErr] = useState('');
  const [liveInteractive, setLiveInteractive] = useState(false);   // interactive takeover mode
  const [typeText, setTypeText] = useState('');                    // text posted to the live desktop
  const [typeBusy, setTypeBusy] = useState(false);
  const [zoom, setZoom] = useState(1);                             // live desktop fit scale
  // Bot-browser takeover: LIVE desktop stream (MJPEG over HTTPS via backend
  // 8765). Publisher blocks WS upgrades, so noVNC is impossible. The view is a
  // WebView showing the REAL VM desktop (Chrome tabs + address bar) so the user
  // can tap the real address bar and type. Desktop mode (default) injects
  // input via xdotool at desktop coords; Page mode falls back to Playwright
  // page screenshot+input. Pinch-zoom/pan is handled RN-side so tap mapping
  // stays correct at zoom.
  const [browserOpen, setBrowserOpen] = useState(false);           // full-screen browser view visible
  const [controlling, setControlling] = useState(false);           // user is driving (takeover started)
  const [liveNonce, setLiveNonce] = useState(0);                   // bumped to remount the live WebView on Retry
  const [liveFailed, setLiveFailed] = useState(false);             // stream not connected (VM waking / down)
  const [frameDims, setFrameDims] = useState({ w: 1280, h: 800 }); // replaced by the page-reported true size
  const [shotBox, setShotBox] = useState({ w: 0, h: 0 });
  const [viewMode, setViewMode] = useState('desktop');             // 'desktop' (real Chrome UI) | 'page'
  const [viewZoom, setViewZoom] = useState(1);                     // user zoom (1 = fit)
  const [viewPan, setViewPan] = useState({ x: 0, y: 0 });
  const panRef = useRef({ x: 0, y: 0, zoom: 1, tracking: false, moved: false, sx: 0, sy: 0, ox: 0, oy: 0, pinching: false, pinchDist: 0, pinchZoom: 1, lastTap: 0 });
  const botLiveUrl = activeBotId
    ? API_BASE + '/api/bots/' + encodeURIComponent(activeBotId) + '/' + (viewMode === 'desktop' ? 'desktop_live' : 'live') + '?token=' + encodeURIComponent(conf().token || '') + '&_token=' + encodeURIComponent(conf().token || '') + (viewMode === 'desktop' ? '&q=6' : '')
    : '';
  const liveTimerRef = useRef(null);
  useEffect(() => { panRef.current.zoom = viewZoom; }, [viewZoom]);
  useEffect(() => { panRef.current.x = viewPan.x; panRef.current.y = viewPan.y; }, [viewPan]);
  useEffect(() => {
    if (!browserOpen) return undefined;
    setLiveFailed(false);
    const t = setTimeout(() => setLiveFailed(true), 14000);
    liveTimerRef.current = t;
    return () => clearTimeout(t);
  }, [browserOpen, liveNonce, viewMode]);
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
  const clampPan = (x, y, z, w, h, fw, fh) => {
    const base = Math.min(w / fw, h / fh) || 1;
    const sw = fw * base * z; const sh = fh * base * z;
    const minX = Math.min(0, w - sw); const minY = Math.min(0, h - sh);
    return { x: Math.max(minX, Math.min(0, x)), y: Math.max(minY, Math.min(0, y)) };
  };
  const browserTapAt = async (px, py) => {
    const { w, h } = shotBox;
    const fw = frameDims.w || 1280; const fh = frameDims.h || 800;
    if (!w || !h || !activeBotId) return;
    const z = panRef.current.zoom || 1;
    const pan = { x: panRef.current.x || 0, y: panRef.current.y || 0 };
    const base = Math.min(w / fw, h / fh);
    if (!(base > 0)) return;
    const contentX = (px - pan.x) / z;
    const contentY = (py - pan.y) / z;
    const imgX = (w - fw * base) / 2; const imgY = (h - fh * base) / 2;
    const x = Math.max(0, Math.min(fw - 1, Math.round((contentX - imgX) / base)));
    const y = Math.max(0, Math.min(fh - 1, Math.round((contentY - imgY) / base)));
    try {
      await api('/api/bots/' + encodeURIComponent(activeBotId) + '/screen/input', { method: 'POST', body: JSON.stringify({ type: 'click', x, y, target: viewMode }) });
    } catch (err) { setBrowserErr(String(err.message || err)); }
  };
  const onBrowserTouchStart = (e) => {
    const touches = e.nativeEvent.touches || [];
    const p = panRef.current;
    if (touches.length === 2) {
      const dx = touches[0].pageX - touches[1].pageX; const dy = touches[0].pageY - touches[1].pageY;
      p.pinching = true; p.pinchDist = Math.sqrt(dx*dx+dy*dy) || 1; p.pinchZoom = p.zoom || 1; p.tracking = false; p.moved = true;
      return;
    }
    const t = touches[0] || e.nativeEvent;
    p.tracking = true; p.moved = false; p.sx = t.pageX; p.sy = t.pageY; p.ox = p.x; p.oy = p.y; p.pinching = false;
  };
  const onBrowserTouchMove = (e) => {
    const touches = e.nativeEvent.touches || [];
    const p = panRef.current;
    if (touches.length === 2) {
      const dx = touches[0].pageX - touches[1].pageX; const dy = touches[0].pageY - touches[1].pageY;
      const dist = Math.sqrt(dx*dx+dy*dy) || 1;
      const nz = Math.max(1, Math.min(4, p.pinchZoom * (dist / (p.pinchDist || dist))));
      const { w, h } = shotBox; const fw = frameDims.w || 1280; const fh = frameDims.h || 800;
      const next = clampPan(p.x, p.y, nz, w, h, fw, fh);
      setViewZoom(nz); setViewPan(next);
      return;
    }
    if (!p.tracking) return;
    const t = touches[0] || e.nativeEvent;
    const dx = t.pageX - p.sx; const dy = t.pageY - p.sy;
    if (Math.abs(dx) > 6 || Math.abs(dy) > 6) p.moved = true;
    if ((p.zoom || 1) > 1 && p.moved) {
      const { w, h } = shotBox; const fw = frameDims.w || 1280; const fh = frameDims.h || 800;
      const next = clampPan(p.ox + dx, p.oy + dy, p.zoom || 1, w, h, fw, fh);
      setViewPan(next);
    }
  };
  const onBrowserTouchEnd = (e) => {
    const p = panRef.current;
    if (p.pinching) { p.pinching = false; p.tracking = false; return; }
    if (!p.tracking) return;
    p.tracking = false;
    if (!p.moved) {
      const t = (e.nativeEvent.changedTouches && e.nativeEvent.changedTouches[0]) || e.nativeEvent;
      browserTapAt(t.locationX != null ? t.locationX : 0, t.locationY != null ? t.locationY : 0);
    }
  };
  const browserTap = async (e) => { // legacy fallback
    const t = e.nativeEvent || {};
    return browserTapAt(t.locationX != null ? t.locationX : 0, t.locationY != null ? t.locationY : 0);
  };
  const browserScroll = async (dy) => {
    try {
      await api('/api/bots/' + encodeURIComponent(activeBotId) + '/screen/input', { method: 'POST', body: JSON.stringify({ type: 'scroll', dy, target: viewMode }) });
    } catch (err) { setBrowserErr(String(err.message || err)); }
  };
  const [browserErr, setBrowserErr] = useState('');
  const [browserText, setBrowserText] = useState('');
  const [browserTextBusy, setBrowserTextBusy] = useState(false);
  const [teachOpen, setTeachOpen] = useState(false);
  const [teachName, setTeachName] = useState('');
  const [teachGoal, setTeachGoal] = useState('');
  const [teachState, setTeachState] = useState('idle');
  const [teachBusy, setTeachBusy] = useState(false);
  const [teachError, setTeachError] = useState('');
  const [teachRecordingId, setTeachRecordingId] = useState('');
  const [teachSkill, setTeachSkill] = useState(null);
  const browserOpenRef = useRef(false);                            // takeover view still open
  const [attachOpen, setAttachOpen] = useState(false);              // photo/file chooser sheet
  const [markupTarget, setMarkupTarget] = useState(null);
  const [screenCaptureBusy, setScreenCaptureBusy] = useState(false);
  const [filePrev, setFilePrev] = useState(null);                   // {name, path, mime, url} for side preview
  const [histOpen, setHistOpen] = useState(false);
  const [histQ, setHistQ] = useState('');
  const [renId, setRenId] = useState(null);          // thread being renamed in the drawer
  const [renVal, setRenVal] = useState('');
  const [expBusy, setExpBusy] = useState(false);     // export/share in flight
  const [err, setErr] = useState('');
  const [turnFailed, setTurnFailed] = useState(false);
  const [deletePending, setDeletePending] = useState(false);
  const deleteTimerRef = useRef(null);
  const [attachments, setAttachments] = useState([]);
  const listRef = useRef(null);
  const liveRef = useRef(null);
  const fastRef = useRef(0);            // keep fast polling for a while after sending
  const busyRef = useRef(null);
  busyRef.current = busy;
  const atBottom = useRef(true);        // only auto-scroll when the user is already at the bottom
  const [showJump, setShowJump] = useState(false);
  const prevMsgCountRef = useRef(0);
  // ---- new frontend feature state ----
  const [theme, setTheme] = useState('light');   // 'light' | 'dark'
  const pickTheme = (next) => { applyTheme(next); setTheme(next); };
  const [online, setOnline] = useState(true);    // SSE / poll connection state
  const [queueReady, setQueueReady] = useState(false);
  const [notifCount, setNotifCount] = useState(0); // unread notification count
  const [chatSearch, setChatSearch] = useState(''); // filter messages in this thread
  const [searchOpen, setSearchOpen] = useState(false); // shows/hides the search bar
  const [schedTime, setSchedTime] = useState(null); // scheduled send epoch ms
  const [proactiveMsgs, setProactiveMsgs] = useState([]); // agent-initiated messages
  const [proactiveLoaded, setProactiveLoaded] = useState(false);
  const [mcpAppHeights, setMcpAppHeights] = useState({});
  const [mcpAppModes, setMcpAppModes] = useState({});
  useEffect(() => {
    let live = true;
    failedRequestRef.current = [];
    queueReadyRef.current = false;
    onlineBeforeRef.current = false;
    setQueueReady(false);
    setErr('');
    const restore = async () => {
      if (!thread?.id || !FileSystem.documentDirectory) { queueReadyRef.current = true; setQueueReady(true); return; }
      try {
        const path = pendingMessageFile(thread.id);
        const info = await FileSystem.getInfoAsync(path);
        if (!info.exists) return;
        const queued = pendingQueue(JSON.parse(await FileSystem.readAsStringAsync(path))).filter((q) => q && q.threadId === thread.id && q.requestId && q.text);
        if (!live || !queued.length) return;
        failedRequestRef.current = queued;
        setText(queued[0].text);
        setItems((prev) => [...prev, ...queued.filter((q) => !prev.some((item) => item && item.requestId === q.requestId)).map((q) => ({ id: 'pending-' + q.requestId, type: 'user', text: q.text, requestId: q.requestId, ts: (q.savedAt || Date.now()) / 1000, pending: true }))]);
        setErr(queued.length > 1 ? queued.length + ' messages are saved on this device and waiting to retry.' : 'A message is saved on this device and waiting to retry.');
      } catch (e) { note('offline-queue', e, 'restore pending chat message'); }
      finally { if (live) { queueReadyRef.current = true; onlineBeforeRef.current = false; setQueueReady(true); } }
    };
    restore();
    return () => { live = false; };
  }, [thread?.id]);
  // Tell the hardware back button to close open sheets/modals instead of quitting.
  useEffect(() => {
    if (!modalOpenRef) return;
    // BackHandler must invoke the actual dismiss action. A boolean only consumed
    // the hardware event and left the overlay visible, making Back feel stuck.
    if (browserOpen) modalOpenRef.current = stopBrowserScreen;
    else if (liveFull) modalOpenRef.current = closeLive;
    else if (attachOpen) modalOpenRef.current = () => setAttachOpen(false);
    else if (histOpen) modalOpenRef.current = () => setHistOpen(false);
    else if (pick) modalOpenRef.current = () => setPick(null);
    else modalOpenRef.current = false;
    return () => { if (modalOpenRef.current) modalOpenRef.current = false; };
  }, [histOpen, pick, attachOpen, liveFull, browserOpen, modalOpenRef]);
  useEffect(() => {
    return () => {
      if (deleteTimerRef.current) { clearTimeout(deleteTimerRef.current); deleteTimerRef.current = null; }
    };
  }, []);
  // scrollToEnd can throw when the list has no rows yet (or is mid-measure), and
  // that throw happens in a native callback where React cannot catch it.
  const scrollEnd = useCallback((force) => {
    const forced = force === true;
    if (!forced && !atBottom.current) return;
    const doScroll = () => {
      try { if (listRef.current) listRef.current.scrollToEnd({ animated: forced }); } catch (e) { /* not laid out yet */ }
    };
    doScroll();
    // Retry once after layout settles (Android FlatList often ignores first call).
    requestAnimationFrame(() => { doScroll(); });
  }, []);
  const forceScrollToBottom = useCallback(() => {
    atBottom.current = true;
    setShowJump(false);
    scrollEnd(true);
    setTimeout(() => { try { if (listRef.current) listRef.current.scrollToEnd({ animated: true }); } catch (e) {} }, 120);
  }, [scrollEnd]);
  const onScroll = useCallback((e) => {
    // Decide whether the user is still at the bottom: if the visible window
    // reaches within 120 px of the content end, new messages can autoscroll.
    const layout = e.nativeEvent.layoutMeasurement;
    const content = e.nativeEvent.contentSize;
    const offset = e.nativeEvent.contentOffset.y;
    const bottom = content.height - layout.height - offset;
    const near = bottom <= 120;
    atBottom.current = near;
    setShowJump((prev) => (prev === !near ? prev : !near));
  }, []);
  useEffect(() => {
    const grew = items.length > prevMsgCountRef.current;
    prevMsgCountRef.current = items.length;
    if (grew && atBottom.current) {
      // New message/output arrived while user is at/near bottom -> follow.
      requestAnimationFrame(() => scrollEnd(false));
      setTimeout(() => { if (atBottom.current) scrollEnd(false); }, 120);
    }
  }, [items.length, scrollEnd]);

  const applySigRef = useRef('');
  const apply = useCallback((d, quiet) => {
    const rows = asList(d && d.items);
    // Poll-signature guard (perf): the idle poll fires every 15 s (1.5 s while
    // busy) and used to setItems/setApps with fresh arrays every time, forcing
    // a full FlatList re-render even when nothing changed -- taps felt sticky.
    // Skip the state writes entirely when the server payload is unchanged.
    const sig = rows.map((i) => keyOf(i) + ':' + asText(i.status) + ':' + asText(i.text || i.summary).length).join('|')
      + '#' + asList(d && d.approvals).map((a) => a.id).join(',')
      + '#' + asList(d && d.running).map((r) => r.turn_id + ':' + r.status + ':' + r.steps).join(',');
    if (quiet && sig && sig === applySigRef.current) return;
    applySigRef.current = sig;
    setItems((prev) => {
      if (!quiet) return rows;
      // Merge by row identity instead of only appending: a streaming answer and
      // a tool step keep the same id while their text/status change, so appending
      // alone left the screen stuck on the first, empty version of the reply.
      const prevByKey = new Map(prev.map((i) => [keyOf(i), i]));
      const merged = rows.map((i) => prevByKey.get(keyOf(i)) || i);
      const seen = new Set(rows.map(keyOf));
      // Optimistic bubbles are only a placeholder for the server's copy.
      const keep = prev.filter((i) => !i.pending && !seen.has(keyOf(i)));
      return [...merged, ...keep];
    });
    setApps((prev) => {
      const nextApps = asList(d && d.approvals);
      return prev.length === nextApps.length && prev.every((a, i) => a.id === nextApps[i].id) ? prev : nextApps;
    });
    const running = !!(d && d.running && d.running.length);
    if (!running) setStreams((prev) => (Object.keys(prev).length ? {} : prev));
    const next = running ? 'running' : ((asList(d && d.approvals).length) ? 'waiting_approval' : null);
    const nextBusy = next ? { status: next } : null;
    busyRef.current = nextBusy;
    setBusy((prev) => ((prev && prev.status === next) ? prev : nextBusy));
    setErr('');
  }, []);

  const load = useCallback(async (quiet) => {
    try {
      const d = await api('/api/threads/' + thread.id, { timeout: 15000 });
      apply(d, !!quiet);
      // NOTE: loading must clear HERE, on the success path too -- returning
      // true first made setLoading(false) unreachable from both branches,
      // leaving the spinner up forever with messages never rendered
      // (QA-verified on 1.17.81/1.17.82: thread API answers in ~1s).
      setLoading(false);
      return true;
    } catch (e) {
      // Keep the screen usable even if the first load is slow â€” polling will
      // retry automatically, so "stuck on loading" never happens.
      noteOnce('load', 'net', e, 'thread ' + thread.id);
      if (!quiet) setErr(String(e.message || e));
      setLoading(false);
      return false;
    }
    setLoading(false);
  }, [thread.id, apply]);

  // Show cached items immediately if available (from SSE delta), then load fresh.
  useEffect(() => {
    let cancelled = false;
    // Reset conversation-scoped state before loading a different thread. Without
    // this, the previous Bot's execution card/approvals briefly survive a switch.
    setLoading(true);
    setItems([]);
    setApps([]);
    setStreams({});
    applySigRef.current = '';
      busyRef.current = null;
    setBusy(null);
    setExecOpen(false);
    setErr('');
    atBottom.current = true;
    setShowJump(false);
    prevMsgCountRef.current = 0;
    (async () => {
      // First, try a fast load with a short timeout so the screen isn't blank.
      try {
        const d = await api('/api/threads/' + thread.id, { timeout: 8000 });
        if (!cancelled) {
          apply(d, true);
          // Show messages immediately on fast-load success; the follow-up
          // loadWithConn refreshes quietly. Without this, a slow/failed second
          // load leaves the spinner up and the chat looks empty.
          setLoading(false);
        }
      } catch (e) {
        // Fall through to the normal load below.
      }
      if (!cancelled) loadWithConn(false);
    })();
    return () => { cancelled = true; };
  }, [thread.id, load, apply]);

  // Load agent-initiated proactive messages for this chat.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      if (proactiveLoaded) return;
      try {
        const d = await agentMessages();
        if (!cancelled) {
          setProactiveMsgs(d.messages || []);
          setProactiveLoaded(true);
        }
      } catch (e) {
        // Proactive messages are optional; don't block the chat.
      }
    })();
    return () => { cancelled = true; };
  }, [proactiveLoaded]);

  // Merge agent-initiated proactive messages into the chat items for display.
  useEffect(() => {
    if (!proactiveLoaded || !proactiveMsgs.length) return;
    setItems((prev) => {
      const existing = new Set(prev.map((i) => i.id));
      const newRows = proactiveMsgs
        .filter((m) => !existing.has(m.id))
        .map((m) => ({
          id: m.id,
          author: 'agent',
          role: 'agent',
          kind: 'text',
          content: [ { type: 'text', text: m.content || m.text || '' } ],
          created_at: m.created_at || m.ts,
          thread_id: m.thread_id,
          bot_id: m.bot_id,
          pending: false,
        }));
      return [...prev, ...newRows];
    });
  }, [proactiveLoaded, proactiveMsgs]);

  // Safety net: the phone's SSE can be blocked by a proxy or killed by the OS, and
  // then the answer never appeared while the screen kept saying "working". Poll the
  // thread as well â€” every 1.5 s while a turn runs (or just after you send), then
  // back off to 15 s when idle: SSE already pushes live updates, so a fast idle
  // poll only burned battery and server time.
  useEffect(() => {
    let alive = true;
    let t = null;
    const tick = async () => {
      await loadWithConn(true);
      if (!alive) return;
      const fast = busyRef.current || Date.now() < fastRef.current;
      t = setTimeout(tick, fast ? 1500 : 15000);
    };
    t = setTimeout(tick, ((busyRef.current || Date.now() < fastRef.current) ? 1500 : 15000));
    return () => { alive = false; if (t) clearTimeout(t); };
  }, [load]);

  // Poll for unread notifications (approvals, errors, etc.) so the user sees a badge
  // even when the SSE stream is silent.
  useEffect(() => {
    let alive = true;
    let t = null;
    const tick = async () => {
      try {
        const d = await api('/api/notifications?unread_only=1', { timeout: 8000 });
        if (!alive) return;
        const n = Array.isArray(d) ? d.length : 0;
        setNotifCount(n);
      } catch (e) { /* ignore - notifications are a nice-to-have */ }
      if (!alive) return;
      t = setTimeout(tick, 10000);
    };
    t = setTimeout(tick, 10000);
    return () => { alive = false; if (t) clearTimeout(t); };
  }, []);

  // Track connection: if a poll fails, mark offline; on success, back online.
  const _origLoad = load;
  const loadWithConn = async (quiet) => {
    try {
      const ok = await _origLoad(quiet);
      if (ok) { if (!online) setOnline(true); }
      else if (online) setOnline(false);
      return !!ok;
    } catch (e) {
      if (online) setOnline(false);
      throw e;
    }
  };

  useEffect(() => {
    onEvent.current = (ev) => {
      // This runs from a socket callback, outside React: an exception here is
      // uncaught and used to close the app. Keep it contained.
      try {
        if (!ev || typeof ev !== 'object') return;
        const eventThread = ev.thread_id == null ? '' : String(ev.thread_id);
        const eventBot = ev.bot_id == null ? '' : String(ev.bot_id);
        const threadScoped = ['message', 'delta', 'delta_reset', 'turn'].includes(String(ev.type || ''));
        if (eventThread && eventThread !== String(thread.id)) return;
        if (eventBot && activeBotId && eventBot !== String(activeBotId)) return;
        // Never let an unscoped stream/turn update change this chat's execution UI.
        if (threadScoped && !eventThread) return;
        if (ev.type === 'message' && Array.isArray(ev.items)) {
          setItems((prev) => {
            const known = new Set(prev.map(keyOf));
            const add = ev.items.filter((i) => !known.has(keyOf(i)));
            return add.length ? [...prev, ...add] : prev;
          });
          setStreams({});
        } else if (ev.type === 'delta') {
          setStreams((s) => ({ ...s, [ev.stream_id]: asText(ev.text) }));
        } else if (ev.type === 'delta_reset') {
          setStreams((s) => { const o = { ...s }; delete o[ev.stream_id]; return o; });
        } else if (ev.type === 'turn') {
          if (['done', 'stopped', 'error', 'limit', 'skipped'].includes(ev.status)) { busyRef.current = null; setBusy(null); setTurnFailed(['error','limit','skipped'].includes(ev.status)); loadWithConn(); }
          else { const next = { status: ev.status, steps: ev.steps }; busyRef.current = next; setBusy(next); }
        }
      } catch (e) {
        note('event', e, 'chat event ' + asText(ev && ev.type));
      }
    };
    return () => { onEvent.current = null; };
  }, [thread.id, activeBotId, load]);

  const pickImage = async () => {
    try {
      const result = await ImagePicker.launchImageLibraryAsync({
        mediaTypes: ['images'],
        allowsMultipleSelection: true,
        maxResults: 5,
        quality: 0.7,
      });
      if (!result.canceled && result.assets) {
        const next = [];
        let failed = 0;
        for (const a of result.assets) {
          try {
            const meta = await FileSystem.getInfoAsync(a.uri);
            if (meta && meta.size > MAX_ATTACHMENT_BYTES) throw new Error('Each attachment must be 12 MB or smaller.');
            next.push(await uploadChatFile(a.uri, a.fileName || 'photo.jpg', a.mimeType || 'image/jpeg'));
          } catch (e) { failed += 1; note('upload', e, 'read attachment'); }
        }
        if (next.length) setAttachments((prev) => [...prev, ...next].slice(0, 6));
        if (failed) Alert.alert('Could not add file', failed + ' file(s) could not be read. Try a different file.');
      }
    } catch (e) {
      note('upload', e, 'image picker');
      Alert.alert('Could not open files', (e && e.message) || 'The file picker failed to open.');
    }
  };

  const captureImage = async () => {
    try {
      const permission = await ImagePicker.requestCameraPermissionsAsync();
      if (!permission.granted) { Alert.alert('Camera permission needed', 'Allow camera access to attach a photo.'); return; }
      const result = await ImagePicker.launchCameraAsync({ quality: 0.65, allowsEditing: false });
      if (result.canceled || !result.assets?.length) return;
      const a = result.assets[0];
      const meta = await FileSystem.getInfoAsync(a.uri);
      if (meta && meta.size > MAX_ATTACHMENT_BYTES) throw new Error('The photo must be 12 MB or smaller.');
      const uploaded = await uploadChatFile(a.uri, 'camera-photo.jpg', a.mimeType || 'image/jpeg');
      setAttachments((prev) => [...prev, uploaded].slice(0, 6));
    } catch (e) { note('upload', e, 'camera'); Alert.alert('Could not capture photo', String(e?.message || e)); }
  };

  const pointAndChat = async () => {
    if (!activeBotId) { Alert.alert('Select a Bot first', 'Open this conversation from the Bot you want to work with.'); return; }
    if (attachments.length >= 6) { Alert.alert('Attachment limit reached', 'A message can contain up to 6 files. Remove a file before capturing the screen.'); return; }
    setScreenCaptureBusy(true);
    try {
      const { token } = conf();
      if (!token) throw new Error('Sign in again to capture this Bot’s screen.');
      const target = (FileSystem.cacheDirectory || FileSystem.documentDirectory || '') + 'point-chat-' + Date.now() + '.jpg';
      const url = API_BASE + '/api/bots/' + encodeURIComponent(activeBotId) + '/screen.jpg?token=' + encodeURIComponent(token) + '&q=78';
      const downloaded = await FileSystem.downloadAsync(url, target);
      if (downloaded.status < 200 || downloaded.status >= 300) throw new Error('The Bot screen could not be captured. Open its computer once and retry.');
      const uploaded = await uploadChatFile(downloaded.uri, 'selected-screen-region.jpg', 'image/jpeg');
      const index = attachments.length;
      setAttachments((prev) => [...prev, uploaded].slice(0, 6));
      setAttachOpen(false);
      setMarkupTarget(index);
    } catch (e) { note('point-chat', e, 'capture bot screen'); Alert.alert('Could not capture screen', String(e.message || e)); }
    finally { setScreenCaptureBusy(false); }
  };

  const pickFile = async () => {
    try {
      const result = await DocumentPicker.getDocumentAsync({
        multiple: true,
        copyToCacheDirectory: true,
        type: '*/*',
      });
      if (result.canceled || !result.assets) return;
      const next = [];
      let failed = 0;
      for (const a of result.assets) {
        try {
          const meta = await FileSystem.getInfoAsync(a.uri);
          if (meta && meta.size > MAX_ATTACHMENT_BYTES) throw new Error('Each attachment must be 12 MB or smaller.');
          next.push(await uploadChatFile(a.uri, a.name || 'file.bin', a.mimeType || 'application/octet-stream'));
        } catch (e) { failed += 1; note('upload', e, 'read file'); }
      }
      if (next.length) setAttachments((prev) => [...prev, ...next].slice(0, 6));
      if (failed) Alert.alert('Could not add file', failed + ' file(s) could not be read. Try a different file.');
    } catch (e) {
      note('upload', e, 'document picker');
      Alert.alert('Could not open files', (e && e.message) || 'The file picker failed to open.');
    }
  };

  const send = async (widgetText, retryRequestId = '', retryPayload = null) => {
    const fromWidget = typeof widgetText === 'string' && !retryPayload;
    const t = retryPayload ? String(retryPayload.text || '').trim() : (fromWidget ? widgetText.trim() : text.trim());
    if (!t && (!attachments.length || fromWidget)) return;
    if (!fromWidget && attachments.length > 6) {
      Alert.alert('Too many attachments', 'A message can contain up to 6 files.');
      return;
    }
    if (!fromWidget) {
      const bytes = attachments.reduce((sum, a) => sum + Math.floor(String(a.data || '').length * 0.75), 0);
      if (bytes > 48 * 1024 * 1024) {
        Alert.alert('Attachments are too large', 'Keep the combined attachments under 48 MB.');
        return;
      }
    }
    if (!thread?.id) return;
    if (sendLockRef.current || busyRef.current) {
      // A tapped suggestion/button/form while a turn is still running used to
      // silently vanish (dead-button reports). Queue widget taps and drain
      // them when the turn ends (effect below); typed composer sends still
      // return immediately so the user keeps their draft.
      if (fromWidget || retryPayload) {
        queuedTapRef.current.push(t);
        breadcrumb('widget-queued', t.slice(0, 60), 'chat');
        setErr('Got it — that will send as soon as the current reply finishes.');
      }
      return;
    }
    // Feature 12: scheduled send â€” if a time is set and we haven't reached it,
    // stash the message and fire again at the scheduled time.
    if (!retryPayload && !fromWidget && schedTime && Date.now() < schedTime) {
      try {
        await api('/api/threads/' + thread.id + '/schedule', { method: 'POST', body: JSON.stringify({ text: t, run_at: schedTime / 1000 }) });
        setText(''); setAttachments([]); setSchedTime(null);
        Alert.alert('Scheduled', 'The backend will send this message even if the app is closed.');
      } catch (e) { Alert.alert('Could not schedule', String(e?.message || e)); }
      return;
    }
    const requestId = retryRequestId || ('msg-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10));
    const pid = replyTo ? replyTo.id : 0;
    let snapshot = t;
    if (!fromWidget) {
      const annotations = attachments.filter((a) => a && a.markup && ((a.markup.comments || []).length || (a.markup.strokes || []).length));
      if (annotations.length) {
        const notes = annotations.map((a, index) => {
          const comments = (a.markup.comments || []).slice(0, 20).map((c, i) => `${i + 1}. At ${(Number(c.x || 0) * 100).toFixed(0)}% across and ${(Number(c.y || 0) * 100).toFixed(0)}% down: ${String(c.text || '').slice(0, 500)}`);
          const strokes = (a.markup.strokes || []).slice(0, 12).map((stroke) => (stroke || []).slice(0, 60).map((p) => `${Math.round(Number(p.x || 0) * 100)},${Math.round(Number(p.y || 0) * 100)}`).join(' → ')).filter(Boolean);
          return `${a.name || 'Attached image ' + (index + 1)}${comments.length ? '\nNumbered comments:\n' + comments.join('\n') : ''}${strokes.length ? '\nMarked regions, approximate normalized coordinates: ' + strokes.join(' | ') : ''}`;
        }).join('\n\n');
        snapshot = (snapshot ? snapshot + '\n\n' : '') + 'Image review instructions (the original attached image is included):\n' + notes;
      }
    }
    const pending = pendingQueue(failedRequestRef.current);
    if (pending.length && !retryPayload) {
      const queued = { threadId: thread.id, requestId, text: snapshot, parentId: pid,
        fileIds: attachments.map((a) => a.file_id).filter(Boolean), savedAt: Date.now() };
      const nextQueue = [...pending, queued];
      failedRequestRef.current = nextQueue;
      setText(''); setAttachments([]); setReplyTo(null); setErr(nextQueue.length + ' messages are saved on this device and waiting to retry.');
      atBottom.current = true; setShowJump(false);
      setItems((prev) => [...prev, { id: 'pending-' + requestId, type: 'user', text: snapshot, requestId, ts: Date.now() / 1000, pending: true }]);
      setTimeout(() => { try { if (listRef.current) listRef.current.scrollToEnd({ animated: true }); } catch (e) {} }, 60);
      try {
        if (FileSystem.documentDirectory) await FileSystem.writeAsStringAsync(pendingMessageFile(thread.id), JSON.stringify(nextQueue), { encoding: FileSystem.EncodingType.UTF8 });
        else Alert.alert('Message is not saved offline', 'Keep ZerotheBot open until the saved message queue can be sent.');
      } catch (e) { note('offline-queue', e, 'persist queued chat message'); Alert.alert('Could not save message', 'This message could not be stored on the device. Keep the app open until it can be sent.'); }
      return;
    }
    sendLockRef.current = true;
    setTurnFailed(false);
    breadcrumb('send', snapshot.slice(0, 80));
    if (!fromWidget) setText('');
    setReplyTo(null); setErr('');
    fastRef.current = Date.now() + 120000;     // poll fast until the answer lands
    busyRef.current = { status: 'running' };
    setExecOpen(false);                         // a new invocation starts collapsed (slim bar only)
    setBusy(busyRef.current);                   // show "working" at once, start fast polling
    // Show the message immediately (WhatsApp does), then replace it with the
    // server's row as soon as the POST returns or a poll sees it.
    const tmp = 'tmp' + Date.now() + Math.random().toString(36).slice(2, 6);
    if (!retryPayload) {
      atBottom.current = true; setShowJump(false);
      setItems((prev) => [...prev, { id: tmp, type: 'user', text: snapshot, requestId, ts: Date.now() / 1000, pending: true }]);
      setTimeout(() => { try { if (listRef.current) listRef.current.scrollToEnd({ animated: true }); } catch (e) {} }, 60);
    }
    try {
      // The POST is the one call that must not hang: a stuck request used to
      // leave the bubble saying "sending" with no way out.
      await api('/api/threads/' + thread.id + '/messages', { method: 'POST', timeout: 60000, body: JSON.stringify({
        request_id: requestId, text: snapshot,
        file_ids: retryPayload ? (retryPayload.fileIds || []) : (fromWidget ? [] : attachments.map((a) => a.file_id).filter(Boolean)),
        // Keep compatibility with older servers for attachments selected before
        // the multipart endpoint was available.
        images: retryPayload || fromWidget ? [] : attachments.filter((a) => a.data).map((a) => ({ data: a.data, type: a.type, name: a.name })),
        parent_id: retryPayload ? (retryPayload.parentId || 0) : pid,
      }) });
      const remaining = pendingQueue(failedRequestRef.current).filter((q) => q && q.requestId !== requestId);
      failedRequestRef.current = remaining;
      if (remaining.length) setErr(remaining.length + ' messages are saved on this device and waiting to retry.');
      else setErr('');
      try {
        const queuePath = pendingMessageFile(thread.id);
        if (remaining.length && FileSystem.documentDirectory) {
          await FileSystem.writeAsStringAsync(queuePath, JSON.stringify(remaining), { encoding: FileSystem.EncodingType.UTF8 });
        } else {
          await FileSystem.deleteAsync(queuePath, { idempotent: true });
        }
      } catch (e) { note('offline-queue', e, 'update sent message queue'); }
      setItems((prev) => prev.filter((item) => item.requestId !== requestId));
      sendLockRef.current = false;
      breadcrumb('send:ok', snapshot.slice(0, 40));
      await loadWithConn();
      if (remaining.length && online) {
        const next = remaining[0];
        setTimeout(() => { if (sendRef.current) sendRef.current(next.text, next.requestId, next); }, 300);
      }
      if (!fromWidget) setAttachments([]);            // keep draft attachments when a widget is used
    } catch (e) {
      sendLockRef.current = false;
      busyRef.current = null;
      breadcrumb('send:fail', String(e && e.message || e));
      note('send', e, 'thread ' + thread.id);
      setText(snapshot);                       // never lose the message
      setBusy(null);
      setErr(String(e.message || e));
      const failed = { threadId: thread.id, requestId, text: snapshot, parentId: pid,
        fileIds: retryPayload ? (retryPayload.fileIds || []) : (fromWidget ? [] : attachments.map((a) => a.file_id).filter(Boolean)),
        savedAt: Date.now() };
      const queue = pendingQueue(failedRequestRef.current);
      const nextQueue = queue.some((q) => q && q.requestId === requestId) ? queue : [...queue, failed];
      failedRequestRef.current = nextQueue;
      try {
        if (FileSystem.documentDirectory) await FileSystem.writeAsStringAsync(pendingMessageFile(thread.id), JSON.stringify(nextQueue), { encoding: FileSystem.EncodingType.UTF8 });
        else Alert.alert('Message is not saved offline', 'Keep ZerotheBot open until the saved message queue can be sent.');
      } catch (queueErr) { note('offline-queue', queueErr, 'persist failed chat message'); Alert.alert('Could not save message', 'The failed message remains in memory only. Keep the app open until it can be sent.'); }
      setItems((prev) => {
        const withoutTmp = prev.filter((i) => i.id !== tmp);
        return withoutTmp.some((i) => i.requestId === requestId)
          ? withoutTmp.map((i) => i.requestId === requestId ? { ...i, pending: true } : i)
          : [...withoutTmp, { id: 'pending-' + requestId, type: 'user', text: snapshot, requestId, ts: Date.now() / 1000, pending: true }];
      });
    }
  };
  sendRef.current = send;

  // Drain queued widget taps when the running turn finishes.
  useEffect(() => {
    if (busy || sendLockRef.current || !queuedTapRef.current.length) return undefined;
    const nextText = queuedTapRef.current.shift();
    const timer = setTimeout(() => { if (sendRef.current) sendRef.current(nextText); }, 350);
    return () => clearTimeout(timer);
  }, [busy]);

  // Drain restored/offline requests once when connectivity comes back. The
  // server deduplicates request IDs, and retries stay ordered so user messages
  // cannot overtake each other after a disconnect.
  useEffect(() => {
    if (!online) { onlineBeforeRef.current = false; return; }
    if (onlineBeforeRef.current) return;
    onlineBeforeRef.current = true;
    if (!queueReady || !queueReadyRef.current) return;
    const queued = pendingQueue(failedRequestRef.current);
    if (!queued.length) return;
    const first = queued[0];
    const timer = setTimeout(() => {
      if (!sendLockRef.current && !busyRef.current && sendRef.current) sendRef.current(first.text, first.requestId, first);
    }, 700);
    return () => clearTimeout(timer);
  }, [online, queueReady, thread?.id]);

  const copyMessage = async (value) => {
    try {
      await Clipboard.setStringAsync(plainText(uiPlain(asText(value))));
      Alert.alert('Copied', 'Message copied to the clipboard.');
    } catch (e) {
      Alert.alert('Could not copy', String(e && e.message || e));
    }
  };
  const editPrompt = (value) => {
    setText(asText(value));
    setTimeout(() => composerRef.current && composerRef.current.focus(), 100);
  };

  const deleteConversation = async () => {
    try {
      await api('/api/threads/' + thread.id, { method: 'DELETE' });
      try { await FileSystem.deleteAsync(pendingMessageFile(thread.id), { idempotent: true }); } catch (e) { /* queue already cleared */ }
      failedRequestRef.current = [];
      setItems([]); setStreams({}); setApps([]); setErr('');
      setText(''); setAttachments([]); setReplyTo(null);
      busyRef.current = null; setBusy(null); setTurnFailed(false);
      if (!activeBotId) { if (onThreadsRefresh) await onThreadsRefresh(); onBack(); return; }
      if (onNewChat) { onNewChat(); return; }
      let rows = [];
      try { rows = await api('/api/bots/' + encodeURIComponent(activeBotId) + '/threads'); } catch (e) { /* create a new chat below */ }
      if (onThreadsRefresh) await onThreadsRefresh();
      const main = rows.find((row) => row.main) || rows[0];
      if (main && main.id) onSwitch(main.id);
      else if (onNewChat) onNewChat();
      else onBack();
    } catch (e) {
      Alert.alert('Could not delete', String(e.message || e));
    }
  };

  // Delay the destructive request briefly so an accidental tap can be undone.
  const queueDeleteConversation = () => {
    if (deletePending) return;
    setDeletePending(true);
    deleteTimerRef.current = setTimeout(async () => {
      deleteTimerRef.current = null;
      setDeletePending(false);
      await deleteConversation();
    }, 5000);
  };
  const undoDeleteConversation = () => {
    if (deleteTimerRef.current) clearTimeout(deleteTimerRef.current);
    deleteTimerRef.current = null;
    setDeletePending(false);
  };

  // Download URL for a workspace file (uses the same auth token as the API).
  const fileUrl = (p) => {
    const { base, token } = conf();
    return base + '/api/computer/file?path=' + encodeURIComponent(p) + '&download=1&token=' + encodeURIComponent(token || '');
  };

  const shotUrl = (name) => {
    const { base, token } = conf();
    return base + '/api/files/shots/' + encodeURIComponent(String(name || '')) + '?token=' + encodeURIComponent(token || '');
  };

  // A file attachment row with an icon and a download button.
  const FileRow = ({ f }) => {
    const mime = (f && f.mime) || 'application/octet-stream';
    const isImage = mime.startsWith('image/');
    const kind = isImage ? 'image'
      : mime.startsWith('video/') || /\.(mp4|m4v|mov|webm|mkv|avi)$/.test((f && f.name || '').toLowerCase()) ? 'video'
      : mime.startsWith('audio/') || /\.(mp3|m4a|wav|ogg|flac)$/.test((f && f.name || '').toLowerCase()) ? 'audio'
      : /\.pdf$/.test((f && f.name || '').toLowerCase()) ? 'pdf'
      : /\.docx$/.test((f && f.name || '').toLowerCase()) ? 'docx'
      : /\.(xlsx|xlsm)$/.test((f && f.name || '').toLowerCase()) ? 'spreadsheet'
      : /\.pptx$/.test((f && f.name || '').toLowerCase()) ? 'presentation'
      : /\.(txt|md|csv|json|log|py|xml|html|yaml|yml)$/.test((f && f.name || '').toLowerCase()) || mime.startsWith('text/') ? 'text'
      : 'binary';
    const icon = kind === 'image' ? 'image' : kind === 'pdf' ? 'doc' : kind === 'docx' ? 'doc' : kind === 'text' ? 'file' : 'file';
    return (
      <Pressable onPress={() => {
        const { base, token } = conf();
        setFilePrev({
          name: f && f.name,
          path: f && f.path,
          mime,
          kind,
          url: base + '/api/computer/file?path=' + encodeURIComponent(f && f.path) + '&download=1&token=' + encodeURIComponent(token || ''),
        });
        setAttachOpen(false);
      }} style={st.fileRow}>
        <View style={st.fileIc}><Icon name={icon} size={17} color={MUTED} /></View>
        <View style={{ flex: 1 }}>
          <Text style={st.fileName} numberOfLines={1}>{asText(f && f.name) || 'file'}</Text>
          <Text style={st.fileSize}>{f && f.size ? _fmtSize(f.size) : ''}</Text>
        </View>
        <Pressable onPress={(e) => { e.stopPropagation(); Linking.openURL(fileUrl(f && f.path)).catch(() => {}) }} style={st.fileBtn}>
          <Text style={st.fileBtnT}>â†“</Text>
        </Pressable>
      </Pressable>
    );
  };

  const stop = async () => {
    try { await api('/api/threads/' + thread.id + '/stop', { method: 'POST', body: '{}' }); } catch (e) { /* already done */ }
    setTimeout(() => loadWithConn(), 600);
  };
  const retryLastTurn = () => {
    const queue = pendingQueue(failedRequestRef.current);
    if (queue.length) {
      const retry = queue[0];
      send(retry.text, retry.requestId, retry);
      return;
    }
    const lastUser = [...items].reverse().find((item) => item && item.type === 'user' && !item.pending && String(item.text || '').trim());
    if (lastUser) send(visibleMessageText(lastUser.text), lastUser.requestId || '');
  };

  // ---- history drawer: rename + export + new chat -------------------------
  const startRename = (t) => { setRenId(t.id); setRenVal(asText(t.title) || ''); };
  const saveRename = async () => {
    const title = renVal.trim();
    if (renId && title) {
      try {
        await api('/api/threads/' + renId, { method: 'PUT', body: JSON.stringify({ title }) });
        if (onThreadsRefresh) await onThreadsRefresh();
      } catch (e) { Alert.alert('Could not rename', String(e.message || e)); }
    }
    setRenId(null); setRenVal('');
  };
  // Export the whole conversation as a markdown file and hand it to the
  // Android share sheet (save to Drive, mail it, and so on).
  const exportChat = async () => {
    if (expBusy) return;
    setExpBusy(true);
    try {
      const mdText = await threadExportText(undefined, thread.id);
      const safe = (asText(thread.title) || 'chat').replace(/[^\w\-]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 40) || 'chat';
      const file = (FileSystem.cacheDirectory || '') + safe + '.md';
      await FileSystem.writeAsStringAsync(file, mdText, { encoding: FileSystem.EncodingType.UTF8 });
      if (await Sharing.isAvailableAsync()) {
        await Sharing.shareAsync(file, { mimeType: 'text/markdown', dialogTitle: 'Share chat export' });
      } else {
        Alert.alert('Exported', 'Saved as ' + safe + '.md in the app cache.');
      }
    } catch (e) { Alert.alert('Could not export', String(e.message || e)); }
    setExpBusy(false);
  };

  // A real live view of the machine's desktop (Instabox VNC link in a WebView).
  // `control` opens it with keyboard/mouse control so the user can log in, solve
  // a CAPTCHA or finish a step themselves.
  const startLive = async (control) => {
    setLiveFull(true); setLiveErr(''); setLiveBusy(true);
    if (control) setLiveInteractive(true);
    try {
      if (liveUrl) { try { await api('/api/host/desktop', { method: 'DELETE' }); } catch (e) { /* already expired */ } }
      setLiveUrl('');
      const d = await api('/api/host/desktop', { method: 'POST', body: JSON.stringify({ viewOnly: !control, ttl: 3600 }) });
      if (!d || !d.url) throw new Error('The server did not return a live link.');
      setLiveUrl(d.url);
      setLiveInteractive(!!control);
    } catch (e) {
      setLiveErr(String(e.message || e));
    }
    setLiveBusy(false);
  };
  const openLive = () => startLive(false);
  const openInteractive = () => startLive(true);
  const closeLive = () => {
    setLiveFull(false); setLiveUrl(''); setLiveInteractive(false); setZoom(1);
    api('/api/host/desktop', { method: 'DELETE' }).catch(() => {});
  };
  const startBrowserScreen = async () => {
    if (!activeBotId) { setBrowserErr('This conversation is not linked to a bot.'); return; }
    setBrowserErr('');
    setControlling(true);
    setLiveFailed(false);
    setViewZoom(1); setViewPan({ x: 0, y: 0 });
    setBrowserOpen(true);
    browserOpenRef.current = true;
    try {
      // Ensure the persistent desktop/page exists (the live MJPEG view then
      // attaches to that same page). If the VM is still waking, the view
      // stays open in its reconnecting state — never a screenshot fallback.
      await api('/api/bots/' + encodeURIComponent(activeBotId) + '/computer', {
        method: 'POST', body: JSON.stringify({ action: 'open', takeover: true, viewOnly: false, ttl: 3600 })
      });
    } catch (desktopError) {
      setLiveFailed(true);
      setBrowserErr(String(desktopError && desktopError.message || desktopError));
    }
  };
  const retryLive = () => {
    setLiveFailed(false);
    setLiveNonce((n) => n + 1);
    startBrowserScreen();
  };
  const stopBrowserScreen = async () => {
    if (teachState === 'recording' || teachState === 'paused') await finishTeaching();
    browserOpenRef.current = false;
    setBrowserOpen(false);
    try { await api('/api/bots/' + encodeURIComponent(activeBotId) + '/takeover', { method: 'POST', body: JSON.stringify({ action: 'handback' }) }); } catch (e) { /* best effort */ }
    setControlling(false); setBrowserErr(''); setBrowserText('');
    setLiveFailed(false); setFrameDims({ w: 1280, h: 800 });
    // Handback keeps the browser session alive: the Bot resumes on the same
    // tab with its logins intact. Closing happens only from Computer settings.
  };
  // The takeover surface is a real Playwright Chromium tab on the server. A
  // native TextInput is deliberately kept outside the screenshot so Android's
  // keyboard can type into password/search/custom fields reliably. The text is
  // sent to the focused page; secrets are never echoed into the chat transcript.
  const browserType = async (submit = false) => {
    const value = browserText;
    if ((!value.trim() && !submit) || browserTextBusy) return;
    setBrowserTextBusy(true);
    try {
      await api('/api/host/type', { method: 'POST', body: JSON.stringify({ text: value, enter: !!submit, bot_id: activeBotId }) });
      setBrowserText('');
    } catch (e) { setBrowserErr(String(e.message || e)); }
    finally { setBrowserTextBusy(false); }
  };
  // Paste is unreliable through a VNC canvas on mobile WebViews (the remote
  // X clipboard is empty), so paste explicitly: read the PHONE clipboard and
  // type it into the focused remote field via the same xdotool path the
  // keyboard bar uses. This is the user explicitly providing text to paste.
  const browserPaste = async () => {
    if (browserTextBusy) return;
    setBrowserTextBusy(true);
    try {
      const clip = await Clipboard.getStringAsync().catch(() => '');
      if (!String(clip || '').trim()) { setBrowserErr('Phone clipboard is empty — copy text first, then tap Paste.'); return; }
      await api('/api/host/type', { method: 'POST', body: JSON.stringify({ text: String(clip).slice(0, 4000), enter: false, bot_id: activeBotId }) });
    } catch (e) { setBrowserErr(String(e.message || e)); }
    finally { setBrowserTextBusy(false); }
  };
  const browserKey = async (key) => {
    try {
      await api('/api/bots/' + encodeURIComponent(activeBotId) + '/screen/input', { method: 'POST', body: JSON.stringify({ type: 'key', key: String(key || ''), target: viewMode }) });
    } catch (e) { setBrowserErr(String(e.message || e)); }
  };

  const startTeaching = async () => {
    if (!activeBotId || !teachName.trim() || !teachGoal.trim() || teachBusy) return;
    setTeachBusy(true); setTeachError('');
    try {
      setTeachRecordingId(''); setTeachSkill(null);
      const started = await api('/api/bots/' + encodeURIComponent(activeBotId) + '/record', {
        method: 'POST', body: JSON.stringify({ action: 'start', name: teachName.trim() })
      });
      if (!started || !started.id) throw new Error('The server did not start a recording.');
      setTeachRecordingId(started.id);
      await api('/api/bots/' + encodeURIComponent(activeBotId) + '/record', {
        method: 'POST', body: JSON.stringify({ action: 'note', text: 'Intended outcome: ' + teachGoal.trim() })
      });
      setTeachState('recording'); setTeachOpen(false);
    } catch (e) { setTeachError(String(e && e.message || e)); }
    finally { setTeachBusy(false); }
  };
  const pauseTeaching = async (paused) => {
    if (!activeBotId || teachBusy) return;
    setTeachBusy(true); setTeachError('');
    try {
      await api('/api/bots/' + encodeURIComponent(activeBotId) + '/record', {
        method: 'POST', body: JSON.stringify({ action: 'pause', paused })
      });
      setTeachState(paused ? 'paused' : 'recording');
    } catch (e) { setTeachError(String(e && e.message || e)); }
    finally { setTeachBusy(false); }
  };
  const finishTeaching = async () => {
    if (!activeBotId || teachBusy) return;
    setTeachBusy(true); setTeachError(''); setTeachState('drafting');
    let recordingId = teachRecordingId;
    try {
      if (!recordingId) {
        const recording = await api('/api/bots/' + encodeURIComponent(activeBotId) + '/record', {
          method: 'POST', body: JSON.stringify({ action: 'stop' })
        });
        recordingId = recording && recording.id;
        if (!recordingId) throw new Error('The recording did not return a reviewable ID.');
        setTeachRecordingId(recordingId);
      }
      const skill = await api('/api/recordings/' + encodeURIComponent(recordingId) + '/draft_skill', {
        method: 'POST', body: JSON.stringify({ name: teachName.trim() })
      });
      setTeachSkill(skill); setTeachState('ready'); setTeachOpen(true);
    } catch (e) { setTeachError(String(e && e.message || e)); setTeachState(recordingId ? 'stopped' : 'recording'); }
    finally { setTeachBusy(false); }
  };

  // The VNC canvas swallows the phone keyboard, so text and special keys are
  // posted to the VM desktop and typed into the focused Chrome window.
  const desktopType = async (enter) => {
    const t = typeText;
    if (!t && !enter) return;
    setTypeBusy(true);
    try {
      await api('/api/host/type', { method: 'POST', body: JSON.stringify({ text: t, enter: !!enter, bot_id: activeBotId }) });
      setTypeText('');
    } catch (e) { setLiveErr(String(e.message || e)); }
    setTypeBusy(false);
  };
  const desktopKey = async (key) => {
    try { await api('/api/host/key', { method: 'POST', body: JSON.stringify({ key, bot_id: activeBotId }) }); }
    catch (e) { setLiveErr(String(e.message || e)); }
  };
  // Fit the whole desktop on the phone screen (the machine's display is 1280x800).
  const applyZoom = (z) => {
    setZoom(z);
    try {
      if (liveRef.current) {
        // CSS zoom (not transform) so the VNC client's own click/pointer mapping
        // stays valid at reduced zoom â€” transform:scale() makes taps land wrong.
        liveRef.current.injectJavaScript(
          "(function(){var b=document.body;if(!b)return;b.style.transform='';b.style.transformOrigin='';"
          + "b.style.width='';b.style.height='';b.style.zoom=" + z + ";})();true;");
      }
    } catch (e) { /* view not ready yet */ }
  };
  const react = async (mid, emoji) => { try { await api('/api/messages/' + mid + '/reactions', { method: 'POST', body: JSON.stringify({ emoji, author: 'user' }) }); loadWithConn(); } catch (e) { /* ignore */ } };
  const decide = async (a, approve, remember, answer, fullAccess = false) => {
    const previous = apps;
    setApps((cur) => cur.filter((x) => x.id !== a.id));
    const body = { approve, remember, full_access: !!fullAccess };
    if (answer) body.answer = answer;
    try { await api('/api/approvals/' + a.id + '/decide', { method: 'POST', body: JSON.stringify(body) }); }
    catch (e) { setApps(previous); Alert.alert('Approval was not saved', String(e.message || e)); }
    loadWithConn();
  };
  const [snoozedApps, setSnoozedApps] = useState({});
  const snoozeApproval = async (a) => {
    // "Not now": hide the card without deciding. The request stays pending in
    // the Inbox and still expires on schedule; nothing is approved or denied.
    setSnoozedApps((cur) => ({ ...cur, [a.id]: true }));
  };
  const toggleAccessResource = (approvalId, resource, selected) => {
    setAccessSelection((prev) => {
      const cur = Array.isArray(prev[approvalId]) ? prev[approvalId] : [];
      const next = selected ? cur.filter((x) => x !== resource) : [...cur, resource];
      return { ...prev, [approvalId]: next };
    });
  };
  const saveSpace = async (app) => {
    if (spaceSaving) return;
    setSpaceSaving(true);
    try {
      await api('/api/spaces', { method: 'POST', body: JSON.stringify({
        title: app.title || 'Saved Space', description: app.description || '',
        components: Array.isArray(app.components) ? app.components : [],
        bot_id: activeBotId, thread_id: thread.id, pinned: true,
      }) });
      Alert.alert('Space saved', 'It is pinned in your Spaces list and can be reopened from the app menu.');
    } catch (e) { Alert.alert('Could not save Space', String(e.message || e)); }
    finally { setSpaceSaving(false); }
  };
  const changeFullAccess = (enable) => Alert.alert(enable ? 'Enable Full Access?' : 'Turn off Full Access?',
    enable
      ? 'This bot will stop asking for routine approvals. Protected actions such as purchases or logins, and untrusted or tainted turns, can still require approval.'
      : 'This bot will return to asking before actions that require approval.',
    [
      { text: 'Cancel', style: 'cancel' },
      { text: enable ? 'Enable' : 'Turn off', style: enable ? 'destructive' : 'default', onPress: async () => {
        try {
          await api('/api/bots/' + encodeURIComponent(botId) , { method: 'PUT', body: JSON.stringify({ approval_mode: enable ? 'full_access' : 'ask' }) });
          setApprovalModeLocal(enable ? 'full_access' : 'ask');
          Alert.alert('Approval mode updated', enable ? 'Full Access is on for ' + botName + '.' : 'Ask mode is back on for ' + botName + '.');
        } catch (e) { Alert.alert('Could not update approval mode', String(e.message || e)); }
      } },
    ]);
  const accessMenuItem = botId ? {
    text: approvalModeLocal === 'full_access' ? 'Turn off Full Access' : 'Enable Full Access',
    onPress: () => changeFullAccess(approvalModeLocal !== 'full_access'),
  } : null;

  // Only the LATEST assistant message may carry suggestion chips: older
  // messages keep theirs forever otherwise, cluttering scrollback and
  // offering dead taps (a stale chip tapped mid-turn went nowhere).
  const lastAssistantId = useMemo(() => {
    for (let i = items.length - 1; i >= 0; i--) if (items[i] && items[i].type === 'assistant') return String(items[i].id);
    return '';
  }, [items]);
  const renderRow = ({ item }) => {
    if (!item || typeof item !== 'object') return null;
    if (item.day) return <View style={st.dayWrap}><Text style={st.dayT}>{asText(item.label)}</Text></View>;
    if (item.typing) return (
      <View style={st.typingWrap}><Text style={st.typingT}>typing</Text></View>
    );
    if (item.type === 'user') return (
      <View style={st.rowOut}>
        <Pressable onLongPress={() => item.id && setPick(item)} delayLongPress={350} style={st.bubbleOut}>
          {!!(item.images || []).length && <View style={st.userImageRow}>{(item.images || []).map((name, i) => <Image key={i} source={{ uri: shotUrl(name) }} style={st.userImageThumb} />)}</View>}
          <Text selectable style={st.bubbleOutT}>{visibleMessageText(item.text)}</Text>
          {!!(item.files || []).length && <View style={{ marginTop: 7, gap: 6 }}>{(item.files || []).map((f, i) => <FileRow key={(f.path || f.name || 'file') + i} f={f} />)}</View>}
          <MsgFoot it={item} time={fmtT(item)} outgoing />
        </Pressable>
        {!item.pending && <View style={st.messageActions}>
          <Pressable accessibilityRole="button" accessibilityLabel="Copy message" onPress={() => copyMessage(item.text)} style={st.messageAction}><Text style={st.messageActionT}>Copy</Text></Pressable>
          <Pressable accessibilityRole="button" accessibilityLabel="Edit and resend message" onPress={() => editPrompt(item.text)} style={st.messageAction}><Text style={st.messageActionT}>Edit & resend</Text></Pressable>
        </View>}
      </View>
    );
    if (item.type === 'assistant') {
      const rawText = asText(item.text);
      const isLong = rawText.length > 1400;
      const text = isLong && !expandedMsgs[item.id] ? rawText.slice(0, 1400) : rawText;
      // Special-case bodies keep their plain presentation; everything else is a
      // proper bubble with markdown rendering + files. All paths share one
      // returned wrapper so long-press, footer timestamps and quick actions work.
      // UI fences are structured widgets, not code samples. Let aiBody split
      // them before considering the legacy whole-message code/table views.
      const hasUiBlocks = /```ui[ \t]*\r?\n[\s\S]*?```/.test(text);
      const suggestions = (hasUiBlocks || String(item.id) !== lastAssistantId) ? [] : suggestedReplies(text);
      const isCode = !hasUiBlocks && (text.includes('```') || text.match(/^\s*\w+\s*::/m));
      let special = null;
      if (isCode) {
        special = (
          <View style={st.codeWrap}>
            <Text style={st.codeT} selectable>{text}</Text>
          </View>
        );
      } else if (!hasUiBlocks && (/^\{/.test(text.trim()) || /^\[/.test(text.trim()))) {
        try {
          const parsed = JSON.parse(text);
          special = (
            <View style={st.codeWrap}>
              <Text style={st.jsonT} selectable>{JSON.stringify(parsed, null, 2)}</Text>
            </View>
          );
        } catch { /* not JSON after all */ }
      }
      return (
        <View style={st.rowIn}>
          <Pressable onLongPress={() => item.id && setPick(item)} delayLongPress={350}>
            {special || (
              <View style={st.bubbleIn}>
                {aiBody(text, (t) => md(plainText(t), st.answerT), (r) => { send(r); }, String(item.id || 'message'), saveSpace)}
                {isLong ? <Pressable onPress={() => setExpandedMsgs((cur) => ({ ...cur, [item.id]: !cur[item.id] }))} hitSlop={8}><Text style={{ color: ACCENT, fontSize: 12.5, fontWeight: '700', marginTop: 6 }}>{expandedMsgs[item.id] ? 'Show less' : 'Show more'}</Text></Pressable> : null}
                {!!suggestions.length && <View style={{ marginTop: 8 }}><Text style={{ color: MUTED, fontSize: 11, fontWeight: '700', marginBottom: 5 }}>Suggested replies</Text><View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 6 }}>{suggestions.map((s, i) => <Pressable key={i} accessibilityRole="button" onPress={() => send(s.reply)} style={{ borderRadius: 999, paddingVertical: 7, paddingHorizontal: 11, backgroundColor: '#EAF0FF', borderWidth: 1, borderColor: '#C9D8FF' }}><Text style={{ color: ACCENT, fontSize: 12, fontWeight: '700' }} numberOfLines={2}>{s.label}</Text></Pressable>)}</View></View>}
                {(item.files || []).length ? (
                  <View style={{ marginTop: 6 }}>
                    {(item.files || []).map((f, i) => <FileRow key={i} f={f} />)}
                  </View>
                ) : null}
              </View>
            )}
            <MsgFoot it={item} time={fmtT(item)} />
          </Pressable>
          {!item.pending && <View style={[st.messageActions, { alignSelf: 'flex-start', paddingLeft: 8 }]}>
            <Pressable accessibilityRole="button" accessibilityLabel="Copy response" onPress={() => copyMessage(text)} style={st.messageAction}><Text style={st.messageActionT}>Copy</Text></Pressable>
          </View>}
        </View>
      );
    }
    if (item.type === 'tool') {
      // Compact tool row so the phone chat actually shows "working" per bot: what the bot
      // is doing right now, its status, and how long it took â€” Claude-style tool evidence.
      const dur = item.duration_ms ? ` Â· ${(item.duration_ms / 1000).toFixed(1)}s` : '';
      const images = Array.isArray(item.images) ? item.images : [];
      const mcpApp = item.mcp_app && typeof item.mcp_app === 'object' ? item.mcp_app : null;
      const appHtml = mcpApp && typeof mcpApp.html === 'string' ? mcpApp.html : '';
      return (
        <View style={st.toolGroup}>
          <View style={st.toolRow}>
            <View style={{ flex: 1 }}>
              <Text style={st.toolName}>{asText(item.tool || item.label || 'tool')}</Text>
              {!!item.summary && <Text style={st.toolSummary} numberOfLines={2}>{asText(item.summary)}</Text>}
              {!!item.recovery_action && item.status !== 'ok' && <Text style={{ color: '#8A5B00', fontSize: 11, lineHeight: 15, marginTop: 3 }}>{RECOVERY_LABEL[item.recovery_action] || 'Review this failed step'}</Text>}
            </View>
            <Text style={st.toolStatus}>{asText(item.status || '')}{dur}</Text>
          </View>
          {!!images.length && <View style={st.toolArtifact}>
            <Text style={st.artifactLabel}>Browser result</Text>
            <Pressable onPress={startBrowserScreen} accessibilityRole="button" accessibilityLabel="Open browser result">
              <Image source={{ uri: shotUrl(images[images.length - 1]) }} style={st.toolShot} resizeMode="contain" />
            </Pressable>
            <View style={st.artifactActions}>
              <Text style={st.artifactHint}>Snapshot when the Bot finished this step</Text>
              <Pressable onPress={startBrowserScreen} style={st.artifactBtn}><Text style={st.artifactBtnT}>Open live browser</Text></Pressable>
            </View>
          </View>}
          {!!mcpApp && !appHtml && <View style={st.toolArtifact}><Text style={st.artifactLabel}>Connector app</Text><Text style={st.artifactHint}>{String(mcpApp.uri || 'App')} returned no renderable interface; its text result is shown with this step.</Text></View>}
          {!!mcpApp && !!appHtml && (() => {
            const mode = mcpAppModes[item.call_id] || 'inline';
            const onMode = (next) => setMcpAppModes((old) => ({ ...old, [item.call_id]: next }));
            const frame = (displayMode) => <McpAppFrame key={item.call_id + ':' + displayMode} app={mcpApp} callId={item.call_id} botId={activeBotId} threadId={thread?.id}
              send={send} displayMode={displayMode} theme={themeKey} height={mcpAppHeights[item.call_id] || 300} onDisplayMode={onMode}
              onHeight={(height) => setMcpAppHeights((old) => ({ ...old, [item.call_id]: height }))} />;
            return <>
              <View style={st.mcpAppCard}>
                <View style={st.mcpAppHead}><Text style={st.artifactLabel}>Interactive MCP App</Text><Text style={st.mcpAppUri} numberOfLines={1}>{String(mcpApp.uri || '')}</Text></View>
                {mode === 'inline' && frame('inline')}
                {mode === 'pip' && <Modal visible transparent animationType="fade" statusBarTranslucent onRequestClose={() => onMode('inline')}>
                  <View style={st.mcpAppPipLayer} pointerEvents="box-none"><View style={st.mcpAppPipCard}>
                    <View style={st.mcpAppPipHead}><Text style={st.artifactLabel} numberOfLines={1}>Interactive MCP App</Text>
                      <Pressable onPress={() => onMode('fullscreen')} accessibilityRole="button"><Text style={st.artifactLabel}>Expand</Text></Pressable>
                      <Pressable onPress={() => onMode('inline')} accessibilityRole="button"><Text style={st.artifactLabel}>Close</Text></Pressable></View>
                    {frame('pip')}
                  </View></View>
                </Modal>}
                <Text style={st.artifactHint}>The app runs in a sandboxed frame. Connector actions require your confirmation and use this bot’s granted MCP connection.</Text>
              </View>
              <Modal visible={mode === 'fullscreen'} animationType="slide" presentationStyle="fullScreen" onRequestClose={() => onMode('inline')}>
                <View style={st.mcpAppFullscreen}>
                  <View style={st.mcpAppHead}><Text style={st.artifactLabel}>Interactive MCP App</Text><Pressable onPress={() => onMode('inline')} accessibilityRole="button"><Text style={st.artifactLabel}>Close</Text></Pressable></View>
                  {mode === 'fullscreen' && frame('fullscreen')}
                </View>
              </Modal>
            </>;
          })()}
        </View>
      );
    }
    if (item.type === 'notice') return item.level === 'cmd'
      ? null
      : <Text style={st.noteT}>{asText(item.text)}</Text>;
    if (item.type === 'system_note') return <Text style={st.noteT}>{asText(item.text).slice(0, 200)}</Text>;
    return null;
  };

  // A single unrenderable row (bad widget, odd markup) must not take the screen
  // down with it â€” report it and draw a placeholder instead.
  const renderRowRef = useRef(renderRow);
  renderRowRef.current = renderRow;
  // sendRef is declared once near the top of the component; redeclaring it
  // here is a hard SyntaxError that breaks the whole bundle (esbuild caught it).
  sendRef.current = send;
  const renderItem = useCallback((args) => {
    try {
      return renderRowRef.current(args);
    } catch (e) {
      note('render', e, 'chat row type=' + asText(args && args.item && args.item.type));
      return (
        <View style={st.rowIn}>
          <Text style={st.noteT}>This message could not be drawn. Pull the chat again to reload it.</Text>
        </View>
      );
    }
  }, []);
  const replyStable = useCallback((r) => sendRef.current(r), []);
  const streamAwareItem = useMemo(() => renderStreamAware(renderItem, replyStable), [renderItem, replyStable]);

  const streamRows = useMemo(() => Object.entries(streams).filter(([, t]) => t), [streams]);
  const acts = useMemo(() => items.filter((i) => i.type === 'tool'), [items]);
  const shotItems = acts.filter((i) => (i.images || []).length);
  const lastShot = shotItems.length ? String(shotItems[shotItems.length - 1].images.slice(-1)[0]) : null;
  const { base, token } = conf();
  const shotUri = lastShot ? API_BASE + '/api/files/shots/' + encodeURIComponent(lastShot) + '?token=' + encodeURIComponent(token || '') : null;
  const today = new Date().toDateString();
  const cs = chatSearch.trim().toLowerCase();
  const disp = useMemo(() => {
    const out = [];
    let lastDay = '';
    items.forEach((it, idx) => {
      if (it.type === 'tool') {
        const hasArtifact = (Array.isArray(it.images) && it.images.length)
          || (it.mcp_app && typeof it.mcp_app.html === 'string' && it.mcp_app.html);
        if (!hasArtifact) return;
      }
      if (cs && it.type !== 'day') {
        const haystack = (asText(it.text || '') + ' ' + (it.tool || '') + ' ' + (it.label || '')).toLowerCase();
        if (!haystack.includes(cs)) return;
      }
      const d2 = parseDate(it);
      const k = d2 ? d2.toDateString() : '';
      if (k && k !== lastDay) {
        out.push({ id: 'day' + idx, day: true, label: k === today ? 'Today' : (k === new Date(Date.now() - 864e5).toDateString() ? 'Yesterday' : k.slice(0, 10)) });
        lastDay = k;
      }
      out.push(it);
    });
    return out;
  }, [items, cs, today]);
  // Stable FlatList data identity: a fresh array on every render (e.g. every
  // composer keystroke) made the list re-render its cells while typing.
  // NOTE: must stay BELOW `disp` — spreading it before its declaration is a
  // TDZ crash ("Cannot convert undefined value to object" in arraySpread).
  const listData = useMemo(
    () => [...disp, ...streamRows.map(([sid, t]) => ({ id: 's' + sid, stream: t }))],
    [disp, streamRows],
  );

  // The header shows the Bot the user opened, never the conversation title
  // (a thread can be called "hi", which is not a name).
  const botName = propsBotName || 'ZerotheBot';
  const curThread = (threads || []).find((t) => t.id === thread.id);
  const threadLabel = curThread && !curThread.main ? asText(curThread.title) : '';
  const isBusy = !!busy;
  const statusText = busy
    ? (busy.status === 'waiting_approval' ? 'needs your approval' : 'working on your request')
    : (err ? 'offline â€” tap to retry' : (threadLabel ? 'online Â· ' + threadLabel : 'online'));
  const statusColor = busy
    ? (busy.status === 'waiting_approval' ? ST_WARN : ST_WORK)
    : (err ? ST_BAD : ST_OK);

  // Offline banner (feature 4)
  const offlineBanner = !online && (
    <View style={st.offlineBanner}>
      <Text style={st.offlineText}>You're offline â€” messages will send when reconnected</Text>
    </View>
  );

  return (
    <KeyboardAvoidingView style={{ flex: 1, backgroundColor: BG }} behavior="padding" keyboardVerticalOffset={10}>
      {offlineBanner}
      {deletePending && <View style={st.undoBar} accessibilityRole="alert">
        <Text style={st.undoText}>Conversation will be deleted</Text>
        <Pressable onPress={undoDeleteConversation} accessibilityRole="button" accessibilityLabel="Undo delete conversation" style={st.undoBtn}><Text style={st.undoBtnT}>Undo</Text></Pressable>
      </View>}
      {/* Compact header: back Â· name + live status Â· search Â· more */}
      <View style={[st.header, { paddingTop: (ins?.top || 0) + 6 }]}>
        <Pressable onPress={onBack} hitSlop={10} style={st.hBtn}>
          <Icon name="back" size={20} color={TEXT} width={2.4} />
        </Pressable>
        <Pressable style={st.headerCenter} onPress={() => { setHistQ(''); setHistOpen(true); }}>
          <Text style={st.htitle} numberOfLines={1}>{botName}</Text>
          <View style={st.statusWrap}>
            <Dot color={statusColor} size={7} />
            <Text style={[st.statusText, { color: statusColor }]}>{statusText}</Text>
          </View>
        </Pressable>
        <Pressable onPress={() => { setSearchOpen(!searchOpen); if (searchOpen) setChatSearch(''); }} hitSlop={8} style={st.hBtn}>
          <Icon name="search" size={20} color={TEXT} width={2.2} />
        </Pressable>
        <Pressable onPress={() => Alert.alert(botName, undefined, [
          ...(accessMenuItem ? [accessMenuItem] : []),
          { text: 'Delete conversation', style: 'destructive', onPress: queueDeleteConversation },
          { text: theme === 'light' ? 'Dark mode' : 'Light mode', onPress: () => pickTheme(theme === 'light' ? 'dark' : 'light') },
          { text: 'Chat history', onPress: () => { setHistQ(''); setHistOpen(true); } },
        ])} hitSlop={8} style={st.hBtn}>
          <Icon name="more" size={20} color={TEXT} width={2.4} />
        </Pressable>
      </View>

      {/* Feature 7: search within chat */}
      {searchOpen ? (
        <View style={st.searchBar}>
          <TextInput
            style={st.searchInput}
            value={chatSearch}
            onChangeText={setChatSearch}
            placeholder="Search messagesâ€¦"
            placeholderTextColor={MUTED}
            onSubmitEditing={() => {}}
            autoFocus
          />
          <Pressable onPress={() => { setSearchOpen(false); setChatSearch(''); }} hitSlop={8}>
            <Icon name="back" size={18} color={MUTED} width={2.2} style={{ transform: [{ rotate: '180deg' }] }} />
          </Pressable>
        </View>
      ) : null}

      {!!err && (
        <Pressable style={st.errBar} onPress={() => pendingQueue(failedRequestRef.current).length ? retryLastTurn() : (text.trim() ? send() : loadWithConn())}>
          <Text style={st.errT} numberOfLines={2}>{err} Â· tap to retry send</Text>
        </Pressable>
      )}

      <View style={{ flex: 1, backgroundColor: 'transparent' }}>
        {loading ? <ActivityIndicator style={{ marginTop: 28 }} color={MUTED} /> : (
          <FlatList
            ref={listRef}
            style={{ flex: 1 }}
            data={listData}
            keyExtractor={keyOf}
            renderItem={streamAwareItem}
            contentContainerStyle={st.list}
            keyboardShouldPersistTaps="handled"
            initialNumToRender={10}
            maxToRenderPerBatch={6}
            windowSize={5}
            updateCellsBatchingPeriod={50}
            removeClippedSubviews={Platform.OS === 'android'}
            onContentSizeChange={scrollEnd}
            onLayout={() => { if (atBottom.current) scrollEnd(false); }}
            onScroll={onScroll}
            ListEmptyComponent={!busy ? <Text style={st.empty}>Ask {botName} anything.</Text> : null}
          />
        )}
        {!loading && turnFailed && !busy ? <View style={{marginHorizontal:14,marginBottom:8,padding:12,borderRadius:14,backgroundColor:'#FDECEC',flexDirection:'row',alignItems:'center',gap:10}}><Text style={{color:'#9F252A',fontSize:12,flex:1}}>The last execution did not complete. Review its messages and retry the latest text request.</Text><Pressable onPress={retryLastTurn} style={{paddingHorizontal:12,paddingVertical:8,borderRadius:18,backgroundColor:'#2563EB'}}><Text style={{color:'#fff',fontWeight:'800',fontSize:12}}>Retry</Text></Pressable></View> : null}
        {showJump && !loading && items.length > 0 ? (
          <Pressable onPress={forceScrollToBottom} style={{ position: 'absolute', right: 16, bottom: 12, backgroundColor: CARD, borderWidth: 1, borderColor: LINE, borderRadius: 18, paddingHorizontal: 12, paddingVertical: 8, shadowColor: '#000', shadowOpacity: 0.12, shadowRadius: 6, elevation: 3 }} accessibilityLabel="Jump to latest message">
            <Text style={{ color: ACCENT, fontWeight: '800', fontSize: 12 }}>? Latest</Text>
          </Pressable>
        ) : null}
      </View>

      {!!busy && (() => {
        // Slim collapsed bar above the composer by default: it must never
        // cover the message history. Tap expands the (height-capped) steps;
        // sending a new message or switching threads collapses it again.
        const lastTurnId = acts.length ? asText(acts[acts.length - 1].turn_id) : '';
        const recent = (lastTurnId ? acts.filter((a) => asText(a.turn_id) === lastTurnId) : acts).slice(-8);
        const steps = recent.map((a) => ({
          label: asText(a.summary || a.label || a.tool || 'Working'),
          state: a.status === 'error' || a.status === 'failed' ? 'error' : (a.status === 'done' || a.status === 'ok' ? 'done' : 'run'),
        }));
        if (!steps.length) steps.push({ label: busy.status === 'waiting_approval' ? 'Waiting for your approval' : 'Working on your request', state: 'run' });
        const latest = steps[steps.length - 1];
        const doneCount = steps.filter((s) => s.state === 'done').length;
        const waiting = busy.status === 'waiting_approval';
        return <View style={{ paddingHorizontal: 14, paddingBottom: 6 }}>
          <View style={{ flexDirection: 'row', alignItems: 'center', backgroundColor: CARD, borderWidth: 1, borderColor: LINE, borderRadius: 999, paddingHorizontal: 12, paddingVertical: 7 }}>
            <Pressable onPress={() => setExecOpen((o) => !o)} hitSlop={6} accessibilityRole="button" accessibilityState={{ expanded: execOpen }} accessibilityLabel="Task execution details" style={{ flex: 1, flexDirection: 'row', alignItems: 'center', gap: 8, minWidth: 0 }}>
              <Dot color={waiting ? ST_WARN : ST_WORK} size={8} />
              <Text numberOfLines={1} style={{ flex: 1, color: TEXT, fontSize: 12.5, fontWeight: '700' }}>
                {waiting ? 'Needs your approval' : 'Working…'} · {latest.label} ({doneCount}/{steps.length})
              </Text>
              <Text style={{ color: MUTED, fontSize: 11.5, fontWeight: '800' }}>{execOpen ? 'Hide' : 'Details'}</Text>
            </Pressable>
            <Pressable onPress={stop} hitSlop={8} style={{ paddingLeft: 10 }}><Text style={st.stop}>Stop</Text></Pressable>
          </View>
          {execOpen && (
            <View style={{ backgroundColor: CARD, borderWidth: 1, borderColor: LINE, borderRadius: 14, padding: 10, marginTop: 6 }}>
              <ScrollView keyboardShouldPersistTaps="handled" style={{ maxHeight: 150 }} nestedScrollEnabled>
                {steps.map((s, i) => (
                  <View key={String(s.label) + i} style={{ flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 3 }}>
                    <Text style={{ color: s.state === 'error' ? ST_BAD : (s.state === 'done' ? ST_OK : ST_WORK), fontSize: 12, fontWeight: '900', width: 16, textAlign: 'center' }}>{s.state === 'done' ? '✓' : (s.state === 'error' ? '!' : '●')}</Text>
                    <Text numberOfLines={2} style={{ flex: 1, color: s.state === 'done' ? MUTED : TEXT, fontSize: 12.5, fontWeight: s.state === 'done' ? '500' : '700' }}>{s.label}</Text>
                  </View>
                ))}
              </ScrollView>
              {typeof busy.progress === 'number' && busy.progress >= 0 ? (
                <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 8 }}>
                  <View style={{ flex: 1, height: 5, borderRadius: 3, backgroundColor: PANEL }}>
                    <View style={{ width: Math.max(4, Math.min(100, Number(busy.progress))) + '%', height: 5, borderRadius: 3, backgroundColor: ACCENT }} />
                  </View>
                  <Text style={{ color: ACCENT, fontSize: 11.5, fontWeight: '800' }}>{Math.round(Number(busy.progress))}%</Text>
                </View>
              ) : null}
              <Text style={{ color: MUTED, fontSize: 11.5, marginTop: 8 }}>{waiting ? 'Needs your decision to continue.' : 'Tap Details to hide these steps.'}</Text>
            </View>
          )}
        </View>;
      })()}

      {!!apps.filter((x) => !snoozedApps[x.id]).length && (
        <View style={st.appCard}>
          {apps.filter((x) => !snoozedApps[x.id]).map((a, i) => {
            const isSecureForm = a.tool === 'login_fill';
            const isAsk = a.category === 'question' || a.tool === 'ask_code' || isSecureForm;
            const isAccess = a.category === 'access';
            const accessItems = isAccess && a.details && Array.isArray(a.details.resources) ? a.details.resources : [];
            const hasSelection = Object.prototype.hasOwnProperty.call(accessSelection, a.id);
            const selectedAccess = hasSelection ? accessSelection[a.id] : accessItems.map((item) => item.resource);
            return (
              <View key={a.id || i} style={st.appRow}>
                <View style={st.appHead}>
                  <View style={st.appDot} />
                  <Text style={st.appKind}>{asText(a.category).toUpperCase()}{a.tool ? ' Â· ' + asText(a.tool) : ''}{a.expires_at ? ' Â· expires in ' + Math.max(1, Math.round((Number(a.expires_at) - Date.now() / 1000) / 60)) + 'm' : ''}</Text>
                </View>
                {!!a.summary && <Text style={st.appT}>{asText(a.summary)}</Text>}
                {!!accessItems.length && <View style={{ gap: 6, marginTop: 8, marginBottom: 4 }}>
                  <Text style={{ color: MUTED, fontSize: 11.5, fontWeight: '700' }}>Choose which access to grant</Text>
                  {accessItems.map((item) => {
                    const on = selectedAccess.includes(item.resource);
                    return <Pressable key={item.resource} onPress={() => toggleAccessResource(a.id, item.resource, on)} style={{ flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 6 }} accessibilityRole="checkbox" accessibilityState={{ checked: on }}>
                      <View style={{ width: 20, height: 20, borderRadius: 6, borderWidth: 1.5, borderColor: on ? ACCENT : '#B9C1CC', backgroundColor: on ? ACCENT : '#fff', alignItems: 'center', justifyContent: 'center' }}><Text style={{ color: '#fff', fontSize: 13, fontWeight: '900' }}>{on ? '✓' : ''}</Text></View>
                      <View style={{ flex: 1 }}><Text style={{ color: TEXT, fontSize: 12.5, fontWeight: '700' }}>{asText(item.title || item.resource)}</Text><Text style={{ color: MUTED, fontSize: 11 }}>{item.configured ? 'Connected' : 'Needs account setup'}</Text></View>
                    </Pressable>;
                  })}
                </View>}
                {isSecureForm ? <SecureLoginForm hint={a.details?.username_hint} onSend={(v) => decide(a, true, false, JSON.stringify(v))} /> : null}
                {!isSecureForm && isAsk ? <AnsRow onSend={(t) => decide(a, true, false, t)} secure={a.tool === 'ask_code' || a.tool === 'whatsapp_link_phone'} placeholder={a.tool === 'ask_code' ? 'Enter the one-time code' : a.tool === 'whatsapp_link_phone' ? 'Enter number, e.g. +27821234567' : 'Type an answer'} /> : null}
                <View style={st.appBtns}>
                  {!isAsk && (
                    isAccess ? (
                      <Pressable disabled={accessItems.length > 0 && !selectedAccess.length} onPress={() => decide(a, true, false, JSON.stringify(selectedAccess))} style={[st.appBtnOk, accessItems.length > 0 && !selectedAccess.length && { opacity: .45 }]}><Text style={st.appOk}>{accessItems.length ? 'Allow selected once' : 'Allow once'}</Text></Pressable>
                    ) : <>
                      <Pressable onPress={() => decide(a, true, true)} style={st.appBtn}><Text style={st.appOkSoft}>Always</Text></Pressable>
                      <Pressable onPress={() => decide(a, true, false)} style={st.appBtnOk}><Text style={st.appOk}>Approve</Text></Pressable>
                      <Pressable onPress={() => Alert.alert('Enable Full Access for this bot?', 'This approves this action and switches this bot to Full Access for future tasks. Purchasing, login and other protected actions can still request approval.', [
                        { text: 'Cancel', style: 'cancel' },
                        { text: 'Approve & enable', onPress: () => decide(a, true, false, undefined, true) },
                      ])} style={st.appBtn}><Text style={st.appOkSoft}>Full Access</Text></Pressable>
                      {(a.category === 'takeover' || a.category === 'login') && (
                        <Pressable onPress={startBrowserScreen} style={st.appBtnOul}>
                          <Text style={st.appOk}>Take control</Text>
                        </Pressable>
                      )}
                    </>
                  )}
                  <Pressable onPress={() => decide(a, false, false)} style={st.appBtnNo}><Text style={st.appNo}>{isAsk ? "Can't do it" : 'Reject'}</Text></Pressable>
                  <Pressable onPress={() => snoozeApproval(a)} style={st.appBtn}><Text style={st.appOkSoft}>Not now</Text></Pressable>
                </View>
              </View>
            );
          })}
        </View>
      )}

      {!!replyTo && (
        <View style={st.replyBar}>
          <View style={{ flex: 1 }}>
            <Text style={st.replyWho}>{replyTo.type === 'user' ? 'You' : (asText(replyTo.name) || 'Bot')}</Text>
            <Text numberOfLines={1} style={st.replyTxt}>{asText(uiPlain(replyTo.text || '') || replyTo.text).slice(0, 80)}</Text>
          </View>
          <Pressable onPress={() => setReplyTo(null)} hitSlop={8}><Text style={st.replyX}>Close</Text></Pressable>
        </View>
      )}

      {/* WhatsApp-style composer: attach Â· input Â· round send */}
      <View style={[st.composerWrap, { paddingBottom: 8 + (ins?.bottom || 0) }]}>
        {!!attachments.length && (
          <View style={st.attachRow}>
            {attachments.map((a, i) => {
              const isImg = (a.type || '').startsWith('image/');
              return (
                <View key={i} style={[st.attachChip, isImg && { paddingHorizontal: 0, paddingVertical: 0, overflow: 'hidden' }]}>
                  {isImg ? (
                    <Image source={{ uri: a.uri || ('data:' + a.type + ';base64,' + a.data) }} style={st.attachThumb} />
                  ) : null}
                  <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6, paddingHorizontal: 8, paddingVertical: 6, maxWidth: 180 }}>
                    <Text numberOfLines={1} style={st.attachChipT}>{asText(a.name).slice(0, 22)}</Text>
                    {isImg && <Pressable onPress={() => setMarkupTarget(i)} hitSlop={6}><Text style={{ color: ACCENT, fontWeight: '800', fontSize: 11 }}>{a.markup ? 'Edit marks' : 'Mark up'}</Text></Pressable>}
                    <Pressable onPress={() => setAttachments((prev) => prev.filter((_x, j) => j !== i))} hitSlop={6}><Text style={{ color: MUTED, fontWeight: '800', fontSize: 13 }}>×</Text></Pressable>
                  </View>
                </View>
              );
            })}
          </View>
        )}
        {/* Feature 12: scheduled send chip */}
        {schedTime && (
          <View style={st.schedChip}>
            <Text style={st.schedChipT}>Sends at {new Date(schedTime).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'})}</Text>
            <Pressable onPress={() => setSchedTime(null)} style={st.schedClear}><Text style={st.schedClearT}>âœ•</Text></Pressable>
          </View>
        )}
        <View style={st.composer}>
          <Pressable onPress={() => setAttachOpen(true)} hitSlop={6} style={st.uploadBtn}>
            <Icon name="attach" size={19} color={TEXT} width={2.2} />
          </Pressable>
          <TextInput
            ref={composerRef}
            style={st.input}
            value={text}
            onChangeText={setText}
            placeholder="Message"
            placeholderTextColor={MUTED}
            multiline
            returnKeyType="send"
            onSubmitEditing={() => send()}
            blurOnSubmit={false}
          />
          {!!busy ? (
            <Pressable onPress={stop} hitSlop={6} style={st.stopBtn}>
              <Icon name="stop" size={16} color="#ffffff" width={2.6} />
            </Pressable>
          ) : (
            <Pressable onPress={send} disabled={!text.trim() && !attachments.length} hitSlop={6}
              style={[st.sendBtn, !text.trim() && !attachments.length && st.sendBtnOff]}>
              <Icon name="send" size={17} color="#ffffff" width={2.2} />
            </Pressable>
          )}
        </View>
      </View>

      {attachOpen && (
        <View style={st.scrimM} onStartShouldSetResponder={() => true}>
          <View style={[st.sheet, { paddingBottom: 16 + (ins?.bottom || 0) }]}>
            <View style={st.grabber} />
            <Text style={st.sheetT}>Add to this chat</Text>
            <Pressable onPress={() => { setAttachOpen(false); pickImage(); }} style={st.sheetBtn}>
              <Text style={st.sheetBtnT}>Photos & videos</Text>
            </Pressable>
            <Pressable onPress={() => { setAttachOpen(false); captureImage(); }} style={st.sheetBtn}>
              <Text style={st.sheetBtnT}>Camera</Text>
            </Pressable>
            {!!activeBotId && <Pressable disabled={screenCaptureBusy} onPress={pointAndChat} style={[st.sheetBtn, screenCaptureBusy && { opacity: .55 }]}>
              <Text style={st.sheetBtnT}>{screenCaptureBusy ? 'Capturing Bot screen…' : 'Point & chat about screen'}</Text>
            </Pressable>}
            <Pressable onPress={() => { setAttachOpen(false); pickFile(); }} style={st.sheetBtn}>
              <Text style={st.sheetBtnT}>Files (PDF, docs, zipâ€¦)</Text>
            </Pressable>
            <Pressable onPress={() => { setAttachOpen(false); setSchedTime(Date.now() + 30 * 60000); }} style={st.sheetBtn}>
              <Text style={st.sheetBtnT}>Send later â€” in 30 minutes</Text>
            </Pressable>
            <Pressable onPress={() => { setAttachOpen(false); setSchedTime(Date.now() + 2 * 3600000); }} style={st.sheetBtn}>
              <Text style={st.sheetBtnT}>Send later â€” in 2 hours</Text>
            </Pressable>
            <Pressable onPress={() => setAttachOpen(false)} style={[st.sheetBtn, { backgroundColor: 'transparent' }]}>
              <Text style={[st.sheetBtnT, { color: MUTED }]}>Cancel</Text>
            </Pressable>
          </View>
        </View>
      )}

      {markupTarget != null && attachments[markupTarget] && (
        <ImageMarkupEditor image={attachments[markupTarget]} onClose={() => setMarkupTarget(null)} onSave={(markup) => {
          setAttachments((prev) => prev.map((item, index) => index === markupTarget ? { ...item, markup } : item));
          setMarkupTarget(null);
        }} />
      )}

      {!!pick && (
        <View style={st.scrimM} onStartShouldSetResponder={() => true}>
          <View style={[st.sheet, { paddingBottom: 16 + (ins?.bottom || 0) }]}>
            <View style={st.grabber} />
            <Text style={st.sheetT}>{pick.type === 'user' ? 'Your message' : (asText(pick.name) || 'Bot')}</Text>
            <Text numberOfLines={3} style={st.sheetSub}>{asText(pick.text).slice(0, 140)}</Text>
            <View style={{ flexDirection: 'row', gap: 14, marginTop: 12, flexWrap: 'wrap' }}>
              {REACTS.map((e, i) => (
                <Pressable key={i} onPress={() => { react(pick.id, e); setPick(null); }} hitSlop={4}>
                  <Text style={{ fontSize: 26 }}>{e === 'ðŸ‘' ? 'Like' : e === 'â¤ï¸' ? 'Love' : e === 'ðŸŽ‰' ? 'Celebrate' : e === 'ðŸ˜„' ? 'Laugh' : e === 'ðŸš€' ? 'Rocket' : 'Look'}</Text>
                </Pressable>
              ))}
            </View>
            <View style={{ marginTop: 10 }}>
              <Pressable onPress={() => { setReplyTo(pick); setPick(null); }} style={st.sheetBtn}><Text style={st.sheetBtnT}>Reply</Text></Pressable>
              {pick.type === 'user' && (
                <>
                  <Pressable onPress={() => { setText(asText(pick.text)); setPick(null); }} style={st.sheetBtn}><Text style={st.sheetBtnT}>Edit & resend</Text></Pressable>
                  <Pressable onPress={() => { copyMessage(pick.text); setPick(null); }} style={st.sheetBtn}><Text style={st.sheetBtnT}>Copy text</Text></Pressable>
                </>
              )}
            </View>
            <Pressable onPress={() => setPick(null)} style={[st.sheetBtn, { backgroundColor: 'transparent' }]}><Text style={[st.sheetBtnT, { color: MUTED }]}>Cancel</Text></Pressable>
          </View>
        </View>
      )}

      {histOpen && (
        <View style={st.scrimM}>
          <View style={[st.sheet, { paddingBottom: 16 + (ins?.bottom || 0) }]}>
            <View style={st.grabber} />
            <Pressable onPress={() => { setHistOpen(false); if (onNewChat) onNewChat(); }} style={st.sheetBtn}>
              <Text style={st.sheetBtnT}>ï¼‹ New chat</Text>
            </Pressable>
            <TextInput style={st.histIn} value={histQ} onChangeText={setHistQ} placeholder="Search chats" placeholderTextColor={MUTED} autoCorrect={false} />
            <ScrollView keyboardShouldPersistTaps="handled" style={{ maxHeight: 320 }} nestedScrollEnabled>
              {(threads || []).filter((t) => !histQ.trim() || String(t.title || '').toLowerCase().includes(histQ.trim().toLowerCase())).map((t) => (
                <Pressable key={t.id} onPress={() => { onSwitch(t.id); setHistOpen(false); }} style={[st.histRow, t.id === thread.id && { backgroundColor: PANEL }]}>
                  <Text style={{ fontSize: 15 }}>{t.main ? 'Home' : 'Chat'}</Text>
                  <Text style={st.histT} numberOfLines={1}>{t.main ? 'Main' : (asText(t.title) || 'Chat')}</Text>
                  {!t.main && (
                    <Pressable hitSlop={8} onPress={() => startRename(t)}>
                      <Text style={{ color: MUTED, fontSize: 14 }}>Rename</Text>
                    </Pressable>
                  )}
                </Pressable>
              ))}
              {!(threads || []).length && <Text style={st.noteT}>No other chats yet.</Text>}
            </ScrollView>
            {renId ? (
              <View style={{ flexDirection: 'row', gap: 8, marginTop: 8 }}>
                <TextInput style={[st.histIn, { flex: 1 }]} value={renVal} onChangeText={setRenVal} placeholder="Chat name"
                  placeholderTextColor={MUTED} autoFocus onSubmitEditing={saveRename} />
                <Pressable onPress={saveRename} style={st.sheetBtn}><Text style={st.sheetBtnT}>Save</Text></Pressable>
                <Pressable onPress={() => { setRenId(null); setRenVal(''); }} style={st.sheetBtn}><Text style={st.sheetBtnT}>âœ•</Text></Pressable>
              </View>
            ) : null}
            <Pressable onPress={exportChat} disabled={expBusy} style={st.sheetBtn}>
              <Text style={st.sheetBtnT}>{expBusy ? 'Exportingâ€¦' : 'Export chat (.md)'}</Text>
            </Pressable>
            <Pressable onPress={() => setHistOpen(false)} style={st.sheetBtn}><Text style={st.sheetBtnT}>Close</Text></Pressable>
          </View>
        </View>
      )}

      {liveFull && (
        <View style={st.fullScr}>
          <View style={[st.fullBar, { paddingTop: (ins?.top || 0) + 8 }]}>
            <Text style={st.fullT}>{liveInteractive ? 'Desktop Â· in control' : 'Live desktop'}</Text>
            <View style={{ flex: 1 }} />
            <Pressable onPress={() => applyZoom(zoom === 1 ? 0.7 : zoom === 0.7 ? 0.5 : 1)} hitSlop={8} style={st.fullBtn}>
              <Text style={st.fullBtnT}>{zoom === 1 ? 'Fit' : Math.round(zoom * 100) + '%'}</Text>
            </Pressable>
            {!!liveInteractive ? (
              <Pressable onPress={closeLive} hitSlop={8} style={st.fullBtn}><Text style={st.fullBtnT}>End</Text></Pressable>
            ) : (
              <Pressable onPress={openInteractive} hitSlop={8} disabled={liveBusy}
                style={[st.fullBtn, { backgroundColor: '#00a884', borderColor: '#00a884' }]}>
                <Text style={[st.fullBtnT, { color: '#fff' }]}>{liveBusy ? 'Sending' : 'Control'}</Text>
              </Pressable>
            )}
            <Pressable onPress={stop} hitSlop={8}><Text style={st.stop}>Stop</Text></Pressable>
            <Pressable onPress={closeLive} hitSlop={8}><Text style={st.fullX}>Close</Text></Pressable>
          </View>
          {!!liveErr ? (
            <View style={st.fullErr}>
              <Text style={st.fullErrT}>{liveErr}</Text>
              <Pressable onPress={() => startLive(liveInteractive)} style={st.sheetBtn}><Text style={st.sheetBtnT}>Try again</Text></Pressable>
              {!!shotUri && <Image style={{ flex: 1, width: '100%' }} source={{ uri: shotUri }} resizeMode="contain" />}
            </View>
          ) : liveUrl ? (
            <WebView
              ref={liveRef}
              source={{ uri: liveUrl }}
              style={{ flex: 1, backgroundColor: '#000' }}
              javaScriptEnabled
              domStorageEnabled
              allowsInlineMediaPlayback
              mediaPlaybackRequiresUserAction={false}
              setSupportMultipleWindows={false}
              mixedContentMode="always"
              useWideViewPort
              loadWithOverviewMode
              scalesPageToFit
              originWhitelist={['*']}
              onLoadEnd={() => { if (zoom !== 1) applyZoom(zoom); }}
              onError={() => setLiveErr('The live view could not connect. Tap Try again.')}
            />
          ) : (
            <View style={st.fullErr}>
              <ActivityIndicator color={MUTED} />
              <Text style={st.fullErrT}>{liveBusy ? 'Starting the desktopâ€¦' : 'Connectingâ€¦'}</Text>
              <Text style={st.fullErrS}>{liveInteractive ? 'Interactive control startingâ€¦' : 'First start can take a few seconds.'}</Text>
            </View>
          )}
          {!!liveInteractive && (
            <View style={[st.typeBar, { paddingBottom: 8 + (ins?.bottom || 0) }]}>
              <View style={st.typeKeys}>
                {[['Enter', 'enter'], ['Tab', 'tab'], ['Esc', 'escape'], ['âŒ«', 'backspace']].map(([label, key]) => (
                  <Pressable key={key} onPress={() => desktopKey(key)} style={st.typeKey}>
                    <Text style={st.typeKeyT}>{label}</Text>
                  </Pressable>
                ))}
              </View>
              <View style={st.typeRow}>
                <TextInput
                  style={st.typeIn}
                  value={typeText}
                  onChangeText={setTypeText}
                  placeholder="Type here, then Send â€” it lands on the desktop"
                  placeholderTextColor={MUTED}
                  autoCapitalize="none"
                  autoCorrect={false}
                  onSubmitEditing={() => desktopType(false)}
                  returnKeyType="done"
                />
                <Pressable onPress={() => desktopType(false)} disabled={typeBusy || !typeText}
                  style={[st.typeSend, (typeBusy || !typeText) && { backgroundColor: '#e7e7e7' }]}>
                  <Text style={st.typeSendT}>{typeBusy ? 'â€¦' : 'Send'}</Text>
                </Pressable>
              </View>
            </View>
          )}
        </View>
      )}
      {browserOpen && (
        // NOTE: no onStartShouldSetResponder here -- claiming the responder on
        // the container stole every touch from the WebView/VNC canvas, so
        // tapping page targets/scrolling felt dead and only the buttons below
        // worked. The WebView must receive touches directly.
        <View style={st.fullScr}>
          <View style={[st.fullBar, { paddingTop: (ins?.top || 0) + 8 }]}>
            <Text style={st.fullT}>{controlling ? 'Browser Â· you are driving' : 'Browser Â· follow along'}</Text>
            <View style={{ flex: 1 }} />
            {teachState === 'recording' || teachState === 'paused' ? (
              <>
                <Text style={{ color: teachState === 'recording' ? '#b42318' : MUTED, fontSize: 12, fontWeight: '800', marginRight: 8 }}>
                  {teachState === 'recording' ? '● Recording' : 'Paused'}
                </Text>
                <Pressable onPress={() => pauseTeaching(teachState === 'recording')} disabled={teachBusy} style={[st.fullBtn, { marginRight: 6 }]}>
                  <Text style={st.fullBtnT}>{teachState === 'recording' ? 'Pause' : 'Resume'}</Text>
                </Pressable>
                <Pressable onPress={finishTeaching} disabled={teachBusy} style={[st.fullBtn, { backgroundColor: '#1769e0', borderColor: '#1769e0', marginRight: 6 }]}>
                  <Text style={[st.fullBtnT, { color: '#fff' }]}>{teachBusy ? 'Saving…' : 'Finish teaching'}</Text>
                </Pressable>
              </>
            ) : teachState === 'stopped' ? (
              <>
                <Text style={{ color: MUTED, fontSize: 12, fontWeight: '800', marginRight: 8 }}>Recording saved</Text>
                <Pressable onPress={finishTeaching} disabled={teachBusy} style={[st.fullBtn, { backgroundColor: '#1769e0', borderColor: '#1769e0', marginRight: 6 }]}>
                  <Text style={[st.fullBtnT, { color: '#fff' }]}>{teachBusy ? 'Drafting…' : 'Retry draft'}</Text>
                </Pressable>
              </>
            ) : (
              <Pressable onPress={() => { setTeachError(''); setTeachOpen(true); }} style={[st.fullBtn, { marginRight: 6 }]}>
                <Text style={st.fullBtnT}>Teach a task</Text>
              </Pressable>
            )}
            <Pressable onPress={stopBrowserScreen} hitSlop={8} style={[st.fullBtn, { backgroundColor: '#00a884', borderColor: '#00a884' }]}>
              <Text style={[st.fullBtnT, { color: '#fff' }]}>Hand back to Bot</Text>
            </Pressable>
            <Pressable onPress={stopBrowserScreen} hitSlop={8}><Text style={st.fullX}>Close</Text></Pressable>
          </View>
          <View style={{ flexDirection: 'row', alignItems: 'center', paddingHorizontal: 12, paddingVertical: 4, backgroundColor: '#000', gap: 6 }}>
            <Text style={{ color: liveFailed ? '#ffb4b4' : '#9fb4d8', fontSize: 11.5, flex: 1 }} numberOfLines={1}>{liveFailed ? 'Live stream unavailable ? VM may be waking up' : (viewMode === 'desktop' ? 'Real desktop ? tap address bar/tabs/page' : 'Page view ? tap to click')}</Text>
            <Pressable onPress={() => { setViewMode((m) => m === 'desktop' ? 'page' : 'desktop'); setLiveNonce((n)=>n+1); setLiveFailed(false); }} style={[st.typeKey, { paddingHorizontal: 8 }]} accessibilityLabel="Switch desktop/page view">
              <Text style={st.typeKeyT}>{viewMode === 'desktop' ? 'Page' : 'Desktop'}</Text>
            </Pressable>
          </View>
          <View style={{ flex: 1, backgroundColor: '#000', overflow: 'hidden' }} onLayout={(e) => setShotBox({ w: e.nativeEvent.layout.width, h: e.nativeEvent.layout.height })}>
            <View style={{ flex: 1, transform: [{ translateX: viewPan.x }, { translateY: viewPan.y }, { scale: viewZoom }] }} collapsable={false}>
              <WebView
                key={'live-' + viewMode + '-' + liveNonce}
                source={{ uri: botLiveUrl }}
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
            </View>
            <View style={{ position: 'absolute', top: 0, left: 0, right: 0, bottom: 0 }} onStartShouldSetResponder={() => true} onMoveShouldSetResponder={() => true} onResponderGrant={onBrowserTouchStart} onResponderMove={onBrowserTouchMove} onResponderRelease={onBrowserTouchEnd} onResponderTerminationRequest={() => false} accessibilityLabel="Bot desktop. Tap to click. Pinch to zoom, drag to pan when zoomed." />
            {liveFailed && (
              <View style={[st.fullErr, { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0, backgroundColor: 'rgba(0,0,0,0.85)' }]}>
                <ActivityIndicator color={MUTED} />
                <Text style={st.fullErrT}>VM is waking / reconnecting?</Text>
                {!!browserErr && <Text style={[st.fullErrT, { color: '#ffb4b4', fontSize: 12 }]}>{browserErr}</Text>}
                <Pressable onPress={retryLive} hitSlop={8} style={[st.fullBtn, { backgroundColor: '#1769e0', borderColor: '#1769e0', marginTop: 10 }]}>
                  <Text style={[st.fullBtnT, { color: '#fff' }]}>Retry live stream</Text>
                </Pressable>
              </View>
            )}
            <View style={{ position: 'absolute', right: 10, bottom: 10, gap: 6 }}>
              <Pressable onPress={() => { const z = Math.min(4, +(viewZoom + 0.25).toFixed(2)); const {w,h}=shotBox; const fw=frameDims.w||1280; const fh=frameDims.h||800; setViewZoom(z); setViewPan((p)=>clampPan(p.x,p.y,z,w,h,fw,fh)); }} style={[st.typeKey, { minWidth: 40, alignItems: 'center' }]} accessibilityLabel="Zoom in view"><Text style={st.typeKeyT}>+</Text></Pressable>
              <Pressable onPress={() => { const z = Math.max(1, +(viewZoom - 0.25).toFixed(2)); const {w,h}=shotBox; const fw=frameDims.w||1280; const fh=frameDims.h||800; setViewZoom(z); setViewPan((p)=>clampPan(p.x,p.y,z,w,h,fw,fh)); }} style={[st.typeKey, { minWidth: 40, alignItems: 'center' }]} accessibilityLabel="Zoom out view"><Text style={st.typeKeyT}>-</Text></Pressable>
              <Pressable onPress={() => { setViewZoom(1); setViewPan({x:0,y:0}); }} style={[st.typeKey, { minWidth: 40, alignItems: 'center' }]} accessibilityLabel="Fit view"><Text style={st.typeKeyT}>Fit</Text></Pressable>
            </View>
          </View>
          <View style={[st.typeBar, { paddingBottom: 8 + (ins?.bottom || 0) }]}>
            <View style={st.typeKeys}>
              {[['Ctrl+L','ctrl+l'], ['Backspace','Backspace'], ['Tab','Tab'], ['Enter','Enter']].map(([label, key]) => (
                <Pressable key={key} onPress={() => browserKey(key)} style={st.typeKey}><Text style={st.typeKeyT}>{label}</Text></Pressable>
              ))}
              <Pressable onPress={() => browserScroll(-600)} style={st.typeKey} accessibilityLabel="Scroll up"><Text style={st.typeKeyT}>?</Text></Pressable>
              <Pressable onPress={() => browserScroll(600)} style={st.typeKey} accessibilityLabel="Scroll down"><Text style={st.typeKeyT}>?</Text></Pressable>
              <Pressable onPress={() => browserKey('ctrl+-')} style={st.typeKey} accessibilityLabel="Chrome zoom out"><Text style={st.typeKeyT}>A-</Text></Pressable>
              <Pressable onPress={() => browserKey('ctrl+equal')} style={st.typeKey} accessibilityLabel="Chrome zoom in"><Text style={st.typeKeyT}>A+</Text></Pressable>
              <Pressable onPress={() => browserKey('ctrl+0')} style={st.typeKey} accessibilityLabel="Chrome zoom reset"><Text style={st.typeKeyT}>A0</Text></Pressable>
              <Pressable onPress={browserPaste} disabled={browserTextBusy} style={[st.typeKey, { backgroundColor: ACCENT }]} accessibilityLabel="Paste phone clipboard into the browser">
                <Text style={[st.typeKeyT, { color: '#fff' }]}>Paste</Text>
              </Pressable>
            </View>
            <View style={st.typeRow}>
              <TextInput
                value={browserText}
                onChangeText={setBrowserText}
                placeholder={viewMode === 'desktop' ? 'Type (address bar or focused field)' : 'Type into the page'}
                placeholderTextColor={MUTED}
                style={st.typeIn}
                autoCapitalize="none"
                autoCorrect={false}
                multiline
                returnKeyType="send"
                onSubmitEditing={() => browserType(true)}
                accessibilityLabel="Browser keyboard input"
              />
              <Pressable onPress={() => browserType(false)} disabled={browserTextBusy || !browserText.length} style={[st.typeSend, (browserTextBusy || !browserText.length) && { backgroundColor: '#e7e7e7' }]}>
                <Text style={st.typeSendT}>{browserTextBusy ? '?' : 'Type'}</Text>
              </Pressable>
            </View>
            <Text style={st.fullErrS}>Tap to focus/click ? pinch or +/- to zoom view ? A-/A+ zooms Chrome text ? Hand back when finished</Text>
          </View>
        </View>
      )}
      
      <Modal visible={teachOpen} transparent animationType="fade" onRequestClose={() => setTeachOpen(false)}>
        <View style={{ flex: 1, backgroundColor: 'rgba(12,18,32,0.58)', justifyContent: 'center', padding: 18 }}>
          <View style={{ backgroundColor: BG, borderRadius: 22, padding: 20, maxWidth: 520, width: '100%', alignSelf: 'center', gap: 12 }}>
            <Text style={{ color: TEXT, fontSize: 20, fontWeight: '900' }}>{teachState === 'ready' ? 'Draft skill created' : 'Teach this Bot a task'}</Text>
            {teachState === 'ready' ? (
              <>
                <Text style={{ color: MUTED, fontSize: 14, lineHeight: 20 }}>{teachSkill?.name || teachName} is saved as a draft. Review and test it in Skills before enabling it in a routine.</Text>
                <View style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 8, marginTop: 4 }}>
                  <Pressable onPress={() => { setTeachOpen(false); setTeachState('idle'); setTeachSkill(null); setTeachRecordingId(''); }} style={st.fullBtn}><Text style={st.fullBtnT}>Later</Text></Pressable>
                  <Pressable onPress={() => { setTeachOpen(false); setTeachState('idle'); setTeachSkill(null); setTeachRecordingId(''); if (onGoSkills) onGoSkills(); }} style={[st.fullBtn, { backgroundColor: '#1769e0', borderColor: '#1769e0' }]}><Text style={[st.fullBtnT, { color: '#fff' }]}>Review in Skills</Text></Pressable>
                </View>
              </>
            ) : (
              <>
                <Text style={{ color: MUTED, fontSize: 13, lineHeight: 19 }}>Describe the outcome, then demonstrate the steps in the browser. The generated skill stays a draft until you review and test it.</Text>
                <TextInput value={teachName} onChangeText={setTeachName} placeholder="Task name" placeholderTextColor={MUTED} style={{ color: TEXT, backgroundColor: '#f1f3f8', borderRadius: 12, padding: 12 }} maxLength={100} />
                <TextInput value={teachGoal} onChangeText={setTeachGoal} placeholder="What should the Bot accomplish?" placeholderTextColor={MUTED} style={{ color: TEXT, backgroundColor: '#f1f3f8', borderRadius: 12, padding: 12, minHeight: 86, textAlignVertical: 'top' }} multiline maxLength={1000} />
                {!!teachError && <Text style={{ color: '#b42318', fontSize: 12 }}>{teachError}</Text>}
                <View style={{ flexDirection: 'row', justifyContent: 'flex-end', gap: 8, marginTop: 2 }}>
                  <Pressable onPress={() => setTeachOpen(false)} style={st.fullBtn}><Text style={st.fullBtnT}>Cancel</Text></Pressable>
                  <Pressable onPress={startTeaching} disabled={teachBusy || !teachName.trim() || !teachGoal.trim()} style={[st.fullBtn, { backgroundColor: '#1769e0', borderColor: '#1769e0', opacity: teachBusy || !teachName.trim() || !teachGoal.trim() ? 0.55 : 1 }]}><Text style={[st.fullBtnT, { color: '#fff' }]}>{teachBusy ? 'Starting…' : 'Start recording'}</Text></Pressable>
                </View>
              </>
            )}
          </View>
        </View>
      </Modal>

      {filePrev && (
        <View style={st.scrimM} onStartShouldSetResponder={() => true}>
          <View style={[st.sheet, { paddingBottom: 16 + (ins?.bottom || 0) }]}>
            <View style={st.grabber} />
            <Text style={st.sheetT}>{filePrev.name ? String(filePrev.name) : 'File Preview'}</Text>
            <View style={{ marginTop: 10 }}>
              <FilePreviewBody f={filePrev} />
            </View>
            <View style={{ flexDirection: 'row', gap: 8 }}>
              <Pressable onPress={() => Linking.openURL(filePrev.url).catch(() => {})} style={[st.fileBtn, { flex: 1 }]}>
                <Text style={st.fileBtnT}>Download</Text>
              </Pressable>
              <Pressable onPress={() => setFilePrev(null)} style={[st.fileBtn, { backgroundColor: '#f2f2f2', flex: 1 }]}>
                <Text style={st.fileBtnT}>Close</Text>
              </Pressable>
            </View>
          </View>
        </View>
      )}
      
    </KeyboardAvoidingView>
  );
}

// Claude-style document preview: first PDF page inline with a page switch,
// extracted text for DOCX/TXT, image for images. Pages come from /api/computer/preview.
function FilePreviewBody({ f }) {
  const kind = (f && f.kind) || 'binary';
  const path = f && f.path;
  const [pages, setPages] = useState(null);
  const [page, setPage] = useState(1);
  const [text, setText] = useState('');
  const [err, setErr] = useState('');
  useEffect(() => {
    let live = true;
    (async () => {
      if (kind === 'image') return;
      try {
        const info = await api('/api/computer/preview?path=' + encodeURIComponent(path));
        if (!live) return;
        if (info && info.pages) setPages(info.pages);
        if (info && typeof info.text === 'string') setText(info.text.slice(0, 20000));
        if (info && info.kind && info.kind !== kind && info.kind !== 'binary') setErr('');
      } catch (e) { if (live) setErr(''); }
    })();
    return () => { live = false; };
  }, [path, kind]);
  const { base, token } = conf();
  const pageUri = (p) => base + '/api/computer/preview/page?path=' + encodeURIComponent(path)
    + '&page=' + p + '&token=' + encodeURIComponent(token || '');
  if (kind === 'pdf') {
    if (!pages) {
      return (
        <View style={st.fpLoading}><ActivityIndicator color={MUTED} /><Text style={st.fpNote}>loading previewâ€¦</Text></View>
      );
    }
    return (
      <View>
        <Image key={'pg' + page} style={st.fpPage} source={{ uri: pageUri(page) }} resizeMode="contain" />
        {pages > 1 ? (
          <View style={st.fpPager}>
            <Pressable disabled={page <= 1} onPress={() => setPage(page - 1)} style={[st.fpBtn, page <= 1 && { opacity: 0.3 }]}>
              <Text style={st.fpBtnT}>Prev</Text>
            </Pressable>
            <Text style={st.fpPageLbl}>{page} / {pages}</Text>
            <Pressable disabled={page >= pages} onPress={() => setPage(page + 1)} style={[st.fpBtn, page >= pages && { opacity: 0.3 }]}>
              <Text style={st.fpBtnT}>Next</Text>
            </Pressable>
          </View>
        ) : null}
      </View>
    );
  }
  if (kind === 'docx' || kind === 'spreadsheet' || kind === 'presentation' || kind === 'text') {
    if (!text && !err) {
      return (
        <View style={st.fpLoading}><ActivityIndicator color={MUTED} /><Text style={st.fpNote}>loading previewâ€¦</Text></View>
      );
    }
    return (
      <ScrollView keyboardShouldPersistTaps="handled" style={st.fpTextWrap} contentContainerStyle={st.fpTextPad} showsVerticalScrollIndicator>
        <Text selectable style={st.fpText}>{text || '(no text extracted)'}</Text>
      </ScrollView>
    );
  }
  if (kind === 'image') {
    return <Image style={st.filePrevImg} source={{ uri: f.url }} />;
  }
  if (kind === 'video') {
    return <View style={{ height: 240, borderRadius: 14, overflow: 'hidden', backgroundColor: '#0b1020' }}>
      <WebView source={{ uri: f.url }} style={{ flex: 1, backgroundColor: '#0b1020' }} javaScriptEnabled domStorageEnabled
        allowsInlineMediaPlayback mediaPlaybackRequiresUserAction setSupportMultipleWindows={false}
        allowsFullscreenVideo originWhitelist={['https://*', 'http://*']}
        onError={() => setErr('Video playback is unavailable in this viewer. Download the file to open it in a video player.')} />
      {!!err && <Text style={st.fpNote}>{err}</Text>}
    </View>;
  }
  return (
    <View style={st.filePrevDoc}>
      <Text style={{ fontSize: 24 }}>File</Text>
      <Text style={st.filePrevName}>{f.name}</Text>
      <Text style={st.filePrevMime}>{f.mime}</Text>
    </View>
  );
}

function renderStreamAware(fn, reply) {
  return ({ item }) => {
    if (item && item.stream != null) {
      try {
        return (
          <View style={st.rowIn}>
            <View style={st.answer}>
              {aiBody(uiStreamText(item.stream), (t) => md(plainText(t), st.answerT), reply, String(item.id || 'stream')) || md('â€¦', st.answerT)}
            </View>
          </View>
        );
      } catch (e) {
        note('render', e, 'stream');
        return (
          <View style={st.rowIn}>
            <Text style={st.noteT}>{asText(item.stream)}</Text>
          </View>
        );
      }
    }
    return fn({ item });
  };
}

function MsgFoot({ it, time, outgoing }) {
  const rx = asList(it && it.reactions);
  return (
    <View style={[st.foot, outgoing && { justifyContent: 'flex-end' }]}>
      {rx.map((r, i) => <Text key={i} style={st.rx}>{asText(r && r.emoji)}{r && r.count > 1 ? ' ' + r.count : ''}</Text>)}
      {!!time && <Text style={st.time}>{asText(time)}</Text>}
    </View>
  );
}

// Repaint everything for a theme: swap the palette bindings and rebuild styles.
function applyTheme(key) {
  const next = (key === 'dark' || key === 'light') ? key : 'light';
  themeKey = next;
  BG = t('BG'); PANEL = t('PANEL'); BUBBLE = t('BUBBLE'); CARD = t('CARD');
  TEXT = t('TEXT'); MUTED = t('MUTED'); LINE = t('LINE'); ACCENT = t('ACCENT');
  OFF = t('OFF'); SOFT = t('SOFT'); BORDER = t('BORDER');
  st = buildStyles();
}

// Stylesheet is rebuilt whenever the theme changes, so every surface follows it.
const buildStyles = () => StyleSheet.create({
  // header â€” white surface, hairline underline, icon actions
  header: { flexDirection: 'row', alignItems: 'center', gap: 4, paddingHorizontal: 8, paddingBottom: 8, backgroundColor: CARD, borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: LINE },
  hBtn: { width: 38, height: 38, borderRadius: 19, backgroundColor: CARD, alignItems: 'center', justifyContent: 'center' },
  hIcon: { color: TEXT, fontSize: 19 },
  hIconSm: { color: MUTED, fontSize: 17 },
  htitle: { color: TEXT, fontSize: 16.5, fontWeight: '800', textAlign: 'center', letterSpacing: -0.2 },
  hstatus: { color: MUTED, fontSize: 11.5, marginTop: 1, textAlign: 'center' },

  errBar: { backgroundColor: '#FDECEC', borderTopWidth: 1, borderBottomWidth: 1, borderColor: '#F5C6C8', paddingHorizontal: 14, paddingVertical: 8 },
  errT: { color: '#B42318', fontSize: 12.5 },

  list: { paddingHorizontal: 14, paddingTop: 10, gap: 2 },
  empty: { color: MUTED, fontSize: 15, textAlign: 'center', marginTop: 60 },

  rowOut: { alignItems: 'flex-end', marginTop: 10 },
  bubbleOut: { backgroundColor: '#2563EB', borderRadius: 18, borderTopRightRadius: 6, paddingHorizontal: 14, paddingVertical: 9, maxWidth: '84%' },
  bubbleOutT: { color: '#FFFFFF', fontSize: 15, lineHeight: 21.5 },
  userImageRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginBottom: 6 },
  userImageThumb: { width: 150, height: 120, borderRadius: 12, backgroundColor: '#1D4ED8' },
  messageActions: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 3 },
  messageAction: { paddingHorizontal: 8, paddingVertical: 4, borderRadius: 10 },
  messageActionT: { color: MUTED, fontSize: 11, fontWeight: '700' },

  rowIn: { marginTop: 12, paddingHorizontal: 2 },
  who: { color: MUTED, fontSize: 12, fontWeight: '700', marginBottom: 4, letterSpacing: 0.2 },
  answer: { marginTop: 1 },
  answerT: { color: TEXT, fontSize: 15, lineHeight: 22.5 },
  bubbleIn: { backgroundColor: CARD, borderWidth: 1, borderColor: LINE, borderRadius: 18, borderTopLeftRadius: 6, paddingHorizontal: 13, paddingVertical: 10, maxWidth: '92%' },
  codeWrap: { alignSelf: 'stretch', backgroundColor: CARD, borderWidth: 1, borderColor: LINE, borderRadius: 14, paddingHorizontal: 12, paddingVertical: 9, marginTop: 2, maxWidth: '92%' },
  codeT: { color: TEXT, fontSize: 13, lineHeight: 19 },
  tbleT: { color: TEXT, fontSize: 13.5, lineHeight: 19.5 },
  jsonWrap: { alignSelf: 'stretch', backgroundColor: '#0F172A', borderRadius: 14, paddingHorizontal: 12, paddingVertical: 9, marginTop: 2, maxWidth: '92%' },
  jsonT: { color: '#D6E3FF', fontSize: 13, lineHeight: 19 },

  foot: { flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 4 },
  time: { color: '#9AA3B2', fontSize: 10.5 },
  rx: { color: MUTED, fontSize: 12 },

  typingWrap: { marginTop: 14, paddingHorizontal: 2 },
  typingT: { color: MUTED, fontSize: 11, letterSpacing: 3 },

  toolWrap: { alignSelf: 'center', flexDirection: 'row', alignItems: 'center', gap: 6, backgroundColor: PANEL, borderWidth: 1, borderColor: LINE, borderRadius: 999, paddingHorizontal: 11, paddingVertical: 4, marginVertical: 4, flexWrap: 'wrap' },
  toolIc: { fontSize: 11, width: 12, textAlign: 'center' },
  toolT: { color: MUTED, fontSize: 11.5, maxWidth: 270 },
  shot: { width: 110, height: 70, borderRadius: 8, borderWidth: 1, borderColor: LINE },

  cmdNote: { backgroundColor: PANEL, borderRadius: 12, padding: 10, alignSelf: 'center', marginVertical: 4 },
  noteT: { color: MUTED, fontSize: 12.5, lineHeight: 18, textAlign: 'center', marginVertical: 6 },

  dayWrap: { alignItems: 'center', paddingVertical: 10 },
  dayT: { color: MUTED, fontSize: 11, fontWeight: '700', backgroundColor: PANEL, borderRadius: 999, overflow: 'hidden', paddingHorizontal: 10, paddingVertical: 3 },

  busyRow: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingHorizontal: 16, paddingBottom: 2 },
  stop: { color: '#B42318', fontWeight: '800', fontSize: 13 },

  replyBar: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingHorizontal: 14, paddingVertical: 7, backgroundColor: PANEL, borderTopWidth: StyleSheet.hairlineWidth, borderColor: LINE },
  replyWho: { color: ACCENT, fontSize: 12, fontWeight: '700' },
  replyTxt: { color: MUTED, fontSize: 12.5 },
  replyX: { color: MUTED, fontSize: 15 },

  composerWrap: { paddingHorizontal: 10, paddingTop: 6, backgroundColor: CARD, borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: LINE },
  composer: { flexDirection: 'row', alignItems: 'flex-end', gap: 6, backgroundColor: PANEL, borderRadius: 26, paddingLeft: 6, paddingRight: 6, paddingVertical: 5 },
  uploadBtn: { width: 38, height: 38, borderRadius: 19, backgroundColor: 'transparent', alignItems: 'center', justifyContent: 'center' },
  uploadT: { color: TEXT, fontSize: 14, lineHeight: 16 },
  input: { flex: 1, color: TEXT, fontSize: 15, lineHeight: 21, paddingVertical: 9, paddingHorizontal: 4, maxHeight: 120 },
  sendBtn: { width: 38, height: 38, borderRadius: 19, backgroundColor: '#2563EB', alignItems: 'center', justifyContent: 'center' },
  sendBtnOff: { backgroundColor: OFF },
  sendT: { color: '#FFFFFF', fontSize: 17, fontWeight: '800', lineHeight: 19, marginLeft: 1 },
  stopBtn: { width: 38, height: 38, borderRadius: 19, backgroundColor: '#E5484D', alignItems: 'center', justifyContent: 'center' },
  attachRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, paddingHorizontal: 4, paddingBottom: 6 },
  attachChip: { backgroundColor: PANEL, borderRadius: 999, paddingHorizontal: 10, paddingVertical: 6, borderWidth: 1, borderColor: LINE },
  attachChipT: { color: TEXT, fontSize: 12 },
  attachThumb: { width: 56, height: 56, borderRadius: 10 },

  emojiPanel: { flexDirection: 'row', flexWrap: 'wrap', gap: 4, backgroundColor: BG, paddingHorizontal: 10, paddingTop: 8 },
  emojiB: { width: 40, height: 40, alignItems: 'center', justifyContent: 'center', borderRadius: 10 },

  reasonBody: { maxHeight: 190, backgroundColor: PANEL, paddingHorizontal: 14, paddingVertical: 6, borderTopWidth: 1, borderBottomWidth: 1, borderColor: LINE },
  reasonRow: { flexDirection: 'row', gap: 8, alignItems: 'center', paddingVertical: 3 },
  reasonGlyph: { fontSize: 12, width: 14, textAlign: 'center' },
  reasonTxt: { color: TEXT, fontSize: 13, flex: 1 },
  reasonEmpty: { color: MUTED, fontSize: 12.5, paddingVertical: 4 },

  live: { backgroundColor: PANEL, borderBottomWidth: 1, borderColor: LINE },
  liveLbl: { color: ACCENT, fontSize: 12.5, fontWeight: '700', paddingHorizontal: 14, paddingTop: 7, paddingBottom: 4 },
  liveImgSm: { width: '100%', height: 90 },

  // approval cards above the composer
  appCard: { backgroundColor: CARD, borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: LINE },
  appRow: { paddingHorizontal: 14, paddingTop: 10, paddingBottom: 2, gap: 7 },
  appHead: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  appDot: { width: 8, height: 8, borderRadius: 4, backgroundColor: '#D97706' },
  appKind: { color: '#92580A', fontSize: 10.5, fontWeight: '800', letterSpacing: 0.6 },
  appT: { color: TEXT, fontSize: 13.5, lineHeight: 18.5, fontWeight: '600' },
  appBtns: { flexDirection: 'row', gap: 8, flexWrap: 'wrap', paddingBottom: 8 },
  appBtn: { backgroundColor: PANEL, borderRadius: 999, paddingHorizontal: 14, paddingVertical: 8 },
  appBtnOk: { backgroundColor: '#2563EB', borderRadius: 999, paddingHorizontal: 16, paddingVertical: 8 },
  appBtnOul: { backgroundColor: 'transparent', borderWidth: 1.4, borderColor: '#2563EB', borderRadius: 999, paddingHorizontal: 14, paddingVertical: 8 },
  appBtnNo: { backgroundColor: 'transparent', borderWidth: 1.4, borderColor: '#E5484D', borderRadius: 999, paddingHorizontal: 14, paddingVertical: 8 },
  appOk: { color: '#FFFFFF', fontSize: 13, fontWeight: '800' },
  appOkSoft: { color: '#44506B', fontSize: 13, fontWeight: '800' },
  appNo: { color: '#B42318', fontSize: 13, fontWeight: '800' },
  ansIn: { flex: 1, color: TEXT, fontSize: 14, backgroundColor: PANEL, borderRadius: 12, paddingHorizontal: 10, paddingVertical: 8 },
  ansBtn: { backgroundColor: '#2563EB', borderRadius: 12, paddingHorizontal: 16, justifyContent: 'center' },
  ansBtnT: { color: '#FFFFFF', fontSize: 13, fontWeight: '800' },

  scrimM: { position: 'absolute', inset: 0, backgroundColor: 'rgba(15,23,42,.55)', alignItems: 'center', justifyContent: 'flex-end' },
  sheet: { width: '100%', backgroundColor: CARD, borderTopLeftRadius: 24, borderTopRightRadius: 24, padding: 16, gap: 6, borderTopWidth: 1, borderColor: LINE },
  grabber: { alignSelf: 'center', width: 38, height: 4, borderRadius: 2, backgroundColor: OFF, marginBottom: 8 },
  sheetT: { color: TEXT, fontSize: 14, fontWeight: '800' },
  sheetSub: { color: MUTED, fontSize: 13, lineHeight: 18 },
  sheetBtn: { borderRadius: 14, padding: 13, alignItems: 'center', backgroundColor: PANEL, marginTop: 6 },
  sheetBtnT: { color: TEXT, fontSize: 14, fontWeight: '700' },
  histIn: { backgroundColor: PANEL, borderRadius: 999, color: TEXT, paddingHorizontal: 14, paddingVertical: 10, fontSize: 14, marginBottom: 8 },
  histRow: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 12, paddingHorizontal: 8, borderRadius: 10 },
  histT: { color: TEXT, fontSize: 14.5, flex: 1 },

  fullScr: { position: 'absolute', inset: 0, backgroundColor: '#000' },
  fullBar: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', paddingHorizontal: 10, paddingTop: 40, paddingBottom: 8, backgroundColor: BG, gap: 6 },
  fullT: { color: TEXT, fontSize: 15, fontWeight: '800', flexShrink: 1 },
  fullBtn: { minWidth: 34, minHeight: 34, paddingHorizontal: 9, borderRadius: 17, backgroundColor: PANEL, alignItems: 'center', justifyContent: 'center' },
  fullBtnT: { color: TEXT, fontSize: 13, fontWeight: '600', lineHeight: 15 },
  fullX: { color: TEXT, fontSize: 15, fontWeight: '700' },
  fullErr: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: 20, gap: 8 },
  fullErrT: { color: '#B42318', fontSize: 13.5, textAlign: 'center' },
  fullErrS: { color: MUTED, fontSize: 12 },
  typeBar: { backgroundColor: BG, borderTopWidth: 1, borderColor: LINE, paddingHorizontal: 10, paddingTop: 6, gap: 6 },
  typeKeys: { flexDirection: 'row', gap: 6 },
  typeKey: { backgroundColor: PANEL, borderRadius: 8, paddingHorizontal: 12, paddingVertical: 6, borderWidth: 1, borderColor: LINE },
  typeKeyT: { color: TEXT, fontSize: 12.5, fontWeight: '600' },
  typeRow: { flexDirection: 'row', gap: 8, alignItems: 'center' },
  typeIn: { flex: 1, backgroundColor: PANEL, borderRadius: 20, borderWidth: 1, borderColor: LINE, color: TEXT, paddingHorizontal: 14, paddingVertical: 9, fontSize: 14 },
  typeSend: { backgroundColor: '#2563EB', borderRadius: 999, paddingHorizontal: 16, paddingVertical: 10 },
  typeSendT: { color: '#fff', fontSize: 13, fontWeight: '800' },
  fileRow: { flexDirection: 'row', alignItems: 'center', gap: 8, backgroundColor: CARD, borderWidth: 1, borderColor: LINE, borderRadius: 12, paddingHorizontal: 10, paddingVertical: 8, marginVertical: 4 },
  fileIc: { fontSize: 20, width: 32, textAlign: 'center' },
  fileName: { color: TEXT, fontSize: 13, fontWeight: '600', numberOfLines: 1 },
  fileSize: { color: MUTED, fontSize: 11 },
  fileBtn: { backgroundColor: PANEL, borderRadius: 8, borderWidth: 1, borderColor: LINE, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 10, paddingVertical: 6 },
  fileBtnT: { color: ACCENT, fontSize: 14, fontWeight: '700' },
  filePrevImg: { width: '100%', height: 300, borderRadius: 12, backgroundColor: CARD },
  filePrevDoc: { alignItems: 'center', padding: 24, backgroundColor: CARD, borderRadius: 12 },
  fpPage: { width: '100%', height: 420, borderRadius: 8, backgroundColor: PANEL },
  fpPager: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 14, paddingVertical: 8 },
  fpBtn: { width: 40, height: 32, borderRadius: 8, backgroundColor: PANEL, alignItems: 'center', justifyContent: 'center' },
  fpBtnT: { color: TEXT, fontSize: 18, fontWeight: '700' },
  fpPageLbl: { color: MUTED, fontSize: 13 },
  fpTextWrap: { maxHeight: 380, backgroundColor: PANEL, borderRadius: 12 },
  fpTextPad: { padding: 14 },
  fpText: { color: TEXT, fontSize: 13.5, lineHeight: 20 },
  fpLoading: { padding: 22, alignItems: 'center', gap: 8 },
  fpNote: { color: MUTED, fontSize: 12.5 },
  toolGroup: { marginVertical: 5 },
  toolRow: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', backgroundColor: CARD, borderWidth: 1, borderColor: LINE, borderRadius: 12, paddingHorizontal: 10, paddingVertical: 7 },
  toolName: { color: ACCENT, fontSize: 12, fontWeight: '700' },
  toolSummary: { color: MUTED, fontSize: 11.5, lineHeight: 16, marginTop: 2 },
  toolStatus: { color: MUTED, fontSize: 11.5 },
  toolArtifact: { backgroundColor: CARD, borderWidth: 1, borderColor: LINE, borderTopWidth: 0, borderBottomLeftRadius: 12, borderBottomRightRadius: 12, padding: 8 },
  artifactLabel: { color: TEXT, fontSize: 12, fontWeight: '800', marginBottom: 6 },
  toolShot: { width: '100%', height: 180, borderRadius: 9, backgroundColor: '#0B1020' },
  artifactActions: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 7 },
  artifactHint: { color: MUTED, fontSize: 11.5, flex: 1 },
  mcpAppCard: { backgroundColor: CARD, borderWidth: 1, borderColor: LINE, borderRadius: 12, padding: 8, marginTop: 8, overflow: 'hidden' },
  mcpAppHead: { flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 6 },
  mcpAppFullscreen: { flex: 1, backgroundColor: BG, paddingTop: Platform.OS === 'android' ? 28 : 48, paddingHorizontal: 10, paddingBottom: 8 },
  mcpAppPipLayer: { flex: 1, backgroundColor: 'transparent', justifyContent: 'flex-end', alignItems: 'flex-end', padding: 12 },
  mcpAppPipCard: { width: Math.min(Dimensions.get('window').width - 24, 380), height: 236, backgroundColor: CARD, borderWidth: 1, borderColor: LINE, borderRadius: 16, overflow: 'hidden', elevation: 16, shadowColor: '#000', shadowOpacity: 0.22, shadowRadius: 12 },
  mcpAppPipHead: { height: 38, flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 10, borderBottomWidth: 1, borderColor: LINE },
  mcpAppUri: { color: MUTED, fontSize: 10, flex: 1 },
  mcpAppView: { height: 240, width: '100%', backgroundColor: '#fff', borderRadius: 8 },
  artifactBtn: { backgroundColor: SOFT, borderRadius: 999, paddingHorizontal: 11, paddingVertical: 7 },
  artifactBtnT: { color: ACCENT, fontSize: 11.5, fontWeight: '800' },
  filePrevName: { color: TEXT, fontSize: 16, fontWeight: '600', marginTop: 10 },
  filePrevMime: { color: MUTED, fontSize: 12, marginTop: 4 },
  // ---- new feature styles ----
  headerCenter: { flex: 1, alignItems: 'center', justifyContent: 'center', gap: 3, paddingHorizontal: 6 },
  statusWrap: { flexDirection: 'row', alignItems: 'center', gap: 5, marginTop: 1 },
  statusText: { fontSize: 11.5, fontWeight: '700' },
  switchBtn: { width: 32, height: 32, borderRadius: 16, backgroundColor: PANEL, alignItems: 'center', justifyContent: 'center' },
  switchBtnT: { color: TEXT, fontSize: 14 },
  themeBtn: { width: 32, height: 32, borderRadius: 16, backgroundColor: PANEL, alignItems: 'center', justifyContent: 'center' },
  themeBtnT: { fontSize: 16 },
  notifBadge: { position: 'absolute', top: 2, right: 2, width: 20, height: 20, borderRadius: 10, backgroundColor: '#B42318', alignItems: 'center', justifyContent: 'center', borderWidth: 2, borderColor: CARD },
  notifBadgeT: { color: '#FFFFFF', fontSize: 10, fontWeight: '800' },
  // search within chat
  searchBar: { flexDirection: 'row', alignItems: 'center', gap: 8, paddingHorizontal: 14, paddingVertical: 8, backgroundColor: CARD, borderBottomWidth: StyleSheet.hairlineWidth, borderColor: LINE },
  searchInput: { flex: 1, color: TEXT, fontSize: 14, backgroundColor: PANEL, borderRadius: 999, paddingHorizontal: 14, paddingVertical: 8 },
  searchClear: { width: 28, height: 28, borderRadius: 14, backgroundColor: PANEL, alignItems: 'center', justifyContent: 'center' },
  searchClearT: { color: TEXT, fontSize: 14 },
  searchBtn: { width: 34, height: 34, borderRadius: 17, backgroundColor: PANEL, alignItems: 'center', justifyContent: 'center' },
  searchBtnT: { fontSize: 16 },
  offlineBanner: { flexDirection: 'row', alignItems: 'center', paddingHorizontal: 14, paddingVertical: 6, backgroundColor: '#FDF3E4', borderBottomWidth: 1, borderColor: '#F1DBB2' },
  offlineText: { color: '#92580A', fontSize: 12, fontWeight: '600' },
  undoBar: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', paddingHorizontal: 14, paddingVertical: 8, backgroundColor: '#1E293B' },
  undoText: { color: '#FFFFFF', fontSize: 12.5, fontWeight: '600' },
  undoBtn: { paddingHorizontal: 12, paddingVertical: 5, borderRadius: 999, backgroundColor: '#FFFFFF' },
  undoBtnT: { color: '#1D4ED8', fontSize: 12, fontWeight: '800' },
  // scheduled send chip
  schedChip: { flexDirection: 'row', alignItems: 'center', gap: 6, backgroundColor: '#EAF0FE', borderRadius: 10, paddingHorizontal: 10, paddingVertical: 5, marginBottom: 6 },
  schedChipT: { color: '#2563EB', fontSize: 12, fontWeight: '700' },
  schedClear: { color: '#B42318', fontSize: 11, fontWeight: '700' },
});
let st = buildStyles();

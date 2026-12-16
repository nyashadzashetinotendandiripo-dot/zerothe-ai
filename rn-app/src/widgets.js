// Intelligent-UI widgets (React-Native port of the phone ```ui protocol, core/uiblocks.py).
import React, { useMemo, useState, useEffect } from 'react';
import { Text, View, TextInput, Pressable, ScrollView, StyleSheet, Image, Linking, Share, Modal } from 'react-native';
import Svg, { Rect, Circle, Line } from 'react-native-svg';
import { C } from './theme';
import * as SecureStore from 'expo-secure-store';
import { WebView } from 'react-native-webview';
import { api } from './session';

const TYPES = ['buttons', 'form', 'table', 'chart', 'steps', 'stats', 'calculator', 'cards', 'purchase', 'shipment', 'travel', 'live', 'map', 'app'];
const MAX = 4;
const FENCE = /```ui[ \t]*\r?\n([\s\S]*?)```/g;

export function uiSplit(text) {
  const segs = []; const s = String(text == null ? '' : text);
  let pos = 0, count = 0, m;
  FENCE.lastIndex = 0;
  while ((m = FENCE.exec(s)) != null) {
    if (m.index > pos) segs.push(['text', s.slice(pos, m.index)]);
    if (count < MAX) {
      let d = null;
      try { d = validateBlock(JSON.parse(m[1])); } catch (_e) { d = null; }
      segs.push(['ui', d]); count++; pos = m.index + m[0].length;
    } else { pos = m.index; break; }
  }
  if (pos < s.length) segs.push(['text', s.slice(pos)]);
  return segs.filter(([k, v]) => k === 'ui' || (typeof v === 'string' && v.trim()));
}

// Strict, bounded UI protocol validation. A model can request only registered
// native components; arbitrary HTML, scripts, styles and component props are ignored.
function validateBlock(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value) || !TYPES.includes(value.type)) return null;
  const d = value;
  const text = (v, max = 300) => String(v == null ? '' : v).slice(0, max);
  if (d.type === 'buttons') d.items = (Array.isArray(d.items) ? d.items : []).slice(0, 6).filter((x) => x && typeof x === 'object').map((x) => ({ label: text(x.label, 80), reply: text(x.reply, 1000), open: /^https:\/\//i.test(String(x.open || '')) ? text(x.open, 2048) : '' })).filter((x) => x.label);
  if (d.type === 'form') {
    d.title = text(d.title); d.fields = (Array.isArray(d.fields) ? d.fields : []).slice(0, 8).filter((x) => x && /^[\w.-]{1,40}$/.test(String(x.key || '')) && x.label).map((x) => ({ key: text(x.key, 40), label: text(x.label, 100), placeholder: text(x.placeholder, 160), default: text(x.default, 500), kind: ['text','long','choice','select','radio','toggle','checkbox','slider','date'].includes(x.kind) ? x.kind : 'text', options: (Array.isArray(x.options) ? x.options : []).slice(0, 12).map((o) => text(o, 100)), min: Number.isFinite(Number(x.min)) ? Number(x.min) : 0, max: Number.isFinite(Number(x.max)) ? Number(x.max) : 100, step: Number.isFinite(Number(x.step)) && Number(x.step) > 0 ? Number(x.step) : 1 })); d.submit = { label: text((d.submit || {}).label || 'Send', 80), message: text((d.submit || {}).message, 1500) };
  }
  if (d.type === 'table') { d.caption = text(d.caption); d.columns = (Array.isArray(d.columns) ? d.columns : []).slice(0, 8).map((x) => text(x, 80)); d.rows = (Array.isArray(d.rows) ? d.rows : []).slice(0, 30).map((r) => (Array.isArray(r) ? r : []).slice(0, 8).map((x) => text(x, 500))); }
  if (d.type === 'chart') { d.title = text(d.title); d.kind = d.kind === 'line' ? 'line' : 'bar'; d.labels = (Array.isArray(d.labels) ? d.labels : []).slice(0, 12).map((x) => text(x, 50)); d.series = (Array.isArray(d.series) ? d.series : []).slice(0, 3).map((s) => ({ name: text(s && s.name, 80), values: (Array.isArray(s && s.values) ? s.values : []).slice(0, 12).map((v) => Number.isFinite(Number(v)) ? Number(v) : 0) })); }
  if (d.type === 'steps') { d.items = (Array.isArray(d.items) ? d.items : []).slice(0, 12).filter((x) => x && x.label).map((x) => ({ label: text(x.label, 160), status: ['done','running','error','pending'].includes(x.status) ? x.status : 'pending' })); }
  if (d.type === 'stats') d.items = (Array.isArray(d.items) ? d.items : []).slice(0, 4).map((x) => ({ label: text(x && x.label, 80), value: text(x && x.value, 80) }));
  if (d.type === 'calculator') { d.title = text(d.title); d.expression = text(d.expression, 200); }
  if (d.type === 'cards') { d.title = text(d.title); d.cards = (Array.isArray(d.cards) ? d.cards : []).slice(0, 5).map((x) => ({ title: text(x && x.title, 120), price: text(x && x.price, 80), why: text(x && x.why, 300), specs: text(x && x.specs, 300), image: /^https:\/\//i.test(String(x && x.image || '')) ? text(x.image, 2048) : '', url: /^https:\/\//i.test(String(x && x.url || '')) ? text(x.url, 2048) : '' })); d.actions = (Array.isArray(d.actions) ? d.actions : []).slice(0, 4).map((x) => ({ label: text(x && x.label, 80), reply: text(x && x.reply, 1000), open: /^https:\/\//i.test(String(x && x.open || '')) ? text(x.open, 2048) : '' })); }
  if (d.type === 'purchase') { d.title = text(d.title || 'Purchase status', 120); d.status = ['awaiting_approval','placed','cancelled','failed','expired','unknown'].includes(d.status) ? d.status : 'unknown'; for (const k of ['seller','currency','subtotal','tax','shipping','total','payment_method','order_id','delivery']) d[k] = text(d[k], 160); d.url = /^https:\/\//i.test(String(d.url || '')) ? text(d.url, 2048) : ''; d.items = (Array.isArray(d.items) ? d.items : []).slice(0, 8).map((x) => ({ name: text(x && x.name, 160), quantity: text(x && x.quantity, 40), price: text(x && x.price, 80) })); d.actions = (Array.isArray(d.actions) ? d.actions : []).slice(0, 3).map((x) => ({ label: text(x && x.label, 80), reply: text(x && x.reply, 1000) })); }
  if (d.type === 'shipment') { d.title = text(d.title || 'Shipment', 120); for (const k of ['status','carrier','tracking_number','eta','last_update']) d[k] = text(d[k], 160); d.url = /^https:\/\//i.test(String(d.url || '')) ? text(d.url, 2048) : ''; d.items = (Array.isArray(d.items) ? d.items : []).slice(0, 8).map((x) => text(x, 160)); }
  if (d.type === 'travel') { d.title = text(d.title || 'Travel options', 120); d.kind = ['flight','hotel','car','restaurant','activity'].includes(d.kind) ? d.kind : 'other'; d.status = ['research','awaiting_approval','booked','cancelled','failed','expired'].includes(d.status) ? d.status : 'research'; d.confirmation = text(d.confirmation, 160); d.options = (Array.isArray(d.options) ? d.options : []).slice(0, 5).filter((x) => x && typeof x === 'object').map((x) => ({ title: text(x.title, 140), provider: text(x.provider, 100), price: text(x.price, 100), dates: text(x.dates, 160), details: text(x.details, 300), url: /^https:\/\//i.test(String(x.url || '')) ? text(x.url, 2048) : '', image: /^https:\/\//i.test(String(x.image || '')) ? text(x.image, 2048) : '' })); d.actions = (Array.isArray(d.actions) ? d.actions : []).slice(0, 3).map((x) => ({ label: text(x && x.label, 80), reply: text(x && x.reply, 1000) })); }
  if (d.type === 'live') { d.title = text(d.title); d.source = ['meetings', 'approvals', 'wallet', 'paidmedia'].includes(d.source) ? d.source : 'meetings'; const rs = Number(d.refresh_seconds); d.refresh_seconds = Number.isFinite(rs) ? Math.max(15, Math.min(600, Math.round(rs))) : 60; }
  if (d.type === 'map') { const lat = Number(d.lat), lng = Number(d.lng); if (!Number.isFinite(lat) || !Number.isFinite(lng) || Math.abs(lat) > 90 || Math.abs(lng) > 180) return null; d.lat = lat; d.lng = lng; d.label = text(d.label, 120); d.title = text(d.title); }
  if (d.type === 'app') { d.title = text(d.title, 120); d.description = text(d.description, 300); d.components = (Array.isArray(d.components) ? d.components : []).slice(0, 12).map(validateBlock).filter((x) => x && x.type !== 'app'); }
  return d;
}

export function uiPlain(text) {
  const j = uiSplit(text).filter(([k]) => k === 'text').map(([, v]) => v).join('\n\n');
  return j.replace(/\n{3,}/g, '\n\n').trim();
}

export function uiStreamText(text) {
  const s = String(text == null ? '' : text);
  const open = s.lastIndexOf('```ui');
  if (open < 0) return s;
  // Keep completed widgets available to the stream renderer. Hide only a
  // trailing, incomplete widget fence so partial JSON is never shown as prose.
  if (s.indexOf('```', open + 5) < 0) return s.slice(0, open);
  return s;
}

function num(v) {
  const f = parseFloat(v);
  if (!isFinite(f)) return '—';
  const a = Math.abs(f);
  if (a >= 1e6) return (f / 1e6).toFixed(2) + 'M';
  if (a >= 1000) return (f / 1000).toFixed(1) + 'k';
  return String(parseFloat(f.toPrecision(6)));
}

function safeEval(src) {
  const s = String(src == null ? '' : src).trim().replace(/×/g, '*').replace(/÷/g, '/').replace(/,/g, '');
  let i = 0;
  const ws = () => { while (i < s.length && /\s/.test(s[i])) i++; };
  const numT = () => { ws(); const a = i; while (i < s.length && /[0-9.]/.test(s[i])) i++; if (i === a) throw new Error('n'); const v = parseFloat(s.slice(a, i)); if (!isFinite(v)) throw new Error('n'); return v; };
  const primary = () => { ws(); if (s[i] === '(') { i++; const v = expr(); ws(); if (s[i] !== ')') throw new Error(')'); i++; return v; } return numT(); };
  const power = () => { const b = primary(); ws(); if (s.slice(i, i + 2) === '**') { i += 2; return Math.pow(b, unary()); } return b; };
  const unary = () => { ws(); if (s[i] === '+') { i++; return unary(); } if (s[i] === '-') { i++; return -unary(); } return power(); };
  const term = () => { let v = unary(); for (;;) { ws(); const c = s[i]; if (c === '*') { i++; v *= unary(); } else if (c === '/' && s[i + 1] === '/') { i += 2; v = Math.floor(v / unary()); } else if (c === '/') { i++; v /= unary(); } else if (c === '%') { i++; v %= unary(); } else return v; } };
  function expr() { let v = term(); for (;;) { ws(); const c = s[i]; if (c === '+') { i++; v += term(); } else if (c === '-') { i++; v -= term(); } else return v; } }
  const out = expr(); ws(); if (i !== s.length) throw new Error('t');
  if (!isFinite(out)) throw new Error('m');
  return out;
}

const COLORS = ['#2563EB', '#7C5CFC', '#16A34A'];

function Btn({ label, onPress, primary }) {
  return (
    <Pressable onPress={onPress} style={({ pressed }) => [st.btn, primary && st.btnP, pressed && { opacity: .85 }]}>
      <Text style={[st.btnT, primary && { color: C.onSolid }]}>{label}</Text>
    </Pressable>
  );
}

function Buttons({ d, reply }) {
  const items = (d.items || []).slice(0, 6).filter((it) => it && it.label);
  return (
    <View style={st.col}>
      {items.map((it, idx) => {
        const url = typeof it.open === 'string' ? it.open : '';
        if (url) return <Btn key={idx} label={it.label} primary={false} onPress={() => { if (/^https:\/\//i.test(url)) Linking.openURL(url); }} />;
        return <Btn key={idx} label={it.label} primary={idx === 0} onPress={() => reply(String(it.reply || it.label))} />;
      })}
    </View>
  );
}

function stateSlot(stateKey) {
  const safe = String(stateKey || 'anonymous').replace(/[^\w.-]/g, '_').slice(0, 160);
  return 'ui_' + safe;
}

function useSavedWidgetState(stateKey, initial) {
  const [value, setValue] = useState(initial);
  const [loaded, setLoaded] = useState(false);
  useEffect(() => {
    let alive = true;
    SecureStore.getItemAsync(stateSlot(stateKey)).then((raw) => {
      if (!alive) return;
      if (raw) { try { const parsed = JSON.parse(raw); if (parsed && typeof parsed === 'object') setValue(parsed); } catch (_e) { /* stale or corrupt local cache */ } }
      setLoaded(true);
    }).catch(() => { if (alive) setLoaded(true); });
    return () => { alive = false; };
  }, [stateKey]);
  useEffect(() => {
    if (!loaded) return undefined;
    const timer = setTimeout(() => {
      try {
        const raw = JSON.stringify(value);
        // SecureStore has a small per-item limit on some Android versions.
        if (raw.length <= 1800) SecureStore.setItemAsync(stateSlot(stateKey), raw).catch(() => {});
      } catch (_e) { /* a local state write must not interrupt chat */ }
    }, 350);
    return () => clearTimeout(timer);
  }, [stateKey, value, loaded]);
  return [value, setValue];
}

function Form({ d, reply, stateKey }) {
  const fields = (d.fields || []).slice(0, 8).filter((f) => f && f.key && f.label);
  // Pre-fill from the model's "default" values (context it already knows);
  // saved widget state, when present, still wins on load.
  const initialVals = {};
  fields.forEach((f) => { if (f.default) initialVals[f.key] = f.default; });
  const [vals, setVals] = useSavedWidgetState(stateKey, initialVals);
  const set = (k, v) => setVals((o) => ({ ...o, [k]: v }));
  const tmpl = String((d.submit || {}).message || '') || fields.map((f) => f.key + ': {' + f.key + '}').join('\n');
  const send = () => {
    const msg = tmpl.replace(/\{(\w+)\}/g, (m, k) => (k in vals ? vals[k] : m)).trim();
    if (msg) reply(msg);
  };
  return (
    <View style={st.col}>
      {!!d.title && <Text style={st.h2}>{d.title}</Text>}
      {fields.map((f, i) => {
        if (f.kind === 'long') return <View key={i} style={st.col}><Text style={st.lbl}>{f.label}</Text>
          <TextInput style={st.in} multiline placeholder={f.placeholder || ''} placeholderTextColor={C.muted}
            value={vals[f.key] || ''} onChangeText={(t) => set(f.key, t)} /></View>;
        if (f.kind === 'toggle' || f.kind === 'checkbox') return (
          <Pressable key={i} style={st.row} onPress={() => set(f.key, f.kind === 'toggle' ? (vals[f.key] === 'yes' ? 'no' : 'yes') : (vals[f.key] === 'yes' ? 'no' : 'yes'))}>
            <Text style={st.rowGlyph}>{vals[f.key] === 'yes' ? '✓' : ''}</Text><Text style={st.txt}>{f.label}</Text>
          </Pressable>);
        if (['choice','select','radio'].includes(f.kind)) return <View key={i} style={st.col}><Text style={st.lbl}>{f.label}</Text><View style={st.choiceWrap}>{(f.options || []).slice(0, 10).map((option, oi) => <Pressable key={oi} onPress={() => set(f.key, String(option))} style={[st.choice, vals[f.key] === String(option) && st.choiceOn]}><Text style={[st.choiceT, vals[f.key] === String(option) && st.choiceTOn]}>{f.kind === 'radio' ? (vals[f.key] === String(option) ? '◉ ' : '○ ') : ''}{String(option)}</Text></Pressable>)}</View></View>;
        if (f.kind === 'slider') { const min = Number(f.min ?? 0), max = Number(f.max ?? 100), step = Math.max(1, Number(f.step || 1)); const raw = Number(vals[f.key] ?? min); const current = Math.max(min, Math.min(max, Number.isFinite(raw) ? raw : min)); return <View key={i} style={st.col}><Text style={st.lbl}>{f.label} · {current}</Text><View style={st.row}><Pressable onPress={() => set(f.key, String(Math.max(min, current-step)))}><Text style={st.rowGlyph}>−</Text></Pressable><TextInput style={[st.in,{flex:1}]} keyboardType="numeric" value={String(current)} onChangeText={(v) => { const n=Number(v); if (Number.isFinite(n)) set(f.key,String(Math.max(min,Math.min(max,n)))); }} /><Pressable onPress={() => set(f.key, String(Math.min(max,current+step)))}><Text style={st.rowGlyph}>＋</Text></Pressable></View><View style={st.choiceWrap}><Pressable onPress={() => set(f.key,String(min))} style={st.choice}><Text style={st.choiceT}>Min {min}</Text></Pressable><Pressable onPress={() => set(f.key,String(max))} style={st.choice}><Text style={st.choiceT}>Max {max}</Text></Pressable></View></View>; }
        if (f.kind === 'date') return <DateField key={i} label={f.label} value={vals[f.key] || ''} onChange={(v) => set(f.key,v)} />;
        return <View key={i} style={st.col}><Text style={st.lbl}>{f.label}</Text>
          <TextInput style={st.in} placeholder={f.placeholder || ''} placeholderTextColor={C.muted}
            value={vals[f.key] || ''} onChangeText={(t) => set(f.key, t)} /></View>;
      })}
      <Btn label={(d.submit || {}).label || 'Send'} primary onPress={send} />
    </View>
  );
}

function DateField({ label, value, onChange }) {
  const initial = /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(value + 'T12:00:00') : new Date();
  const [visible, setVisible] = useState(false);
  const [month, setMonth] = useState(new Date(initial.getFullYear(), initial.getMonth(), 1));
  useEffect(() => { const d = /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(value + 'T12:00:00') : new Date(); setMonth(new Date(d.getFullYear(), d.getMonth(), 1)); }, [value]);
  const first = new Date(month.getFullYear(), month.getMonth(), 1).getDay();
  const count = new Date(month.getFullYear(), month.getMonth() + 1, 0).getDate();
  const cells = [...Array(first).fill(0), ...Array.from({ length: count }, (_, i) => i + 1)];
  const choose = (day) => { const y=month.getFullYear(), m=String(month.getMonth()+1).padStart(2,'0'), d=String(day).padStart(2,'0'); onChange(`${y}-${m}-${d}`); setVisible(false); };
  return <View style={st.col}><Text style={st.lbl}>{label}</Text><Pressable onPress={()=>setVisible(true)} style={st.in}><Text style={{color:value?C.text:C.muted,fontSize:13}}>{value || 'Choose a date'}</Text></Pressable><Modal visible={visible} transparent animationType="fade" onRequestClose={()=>setVisible(false)}><View style={{flex:1,justifyContent:'center',padding:22,backgroundColor:'#0007'}}><View style={{backgroundColor:C.card,borderRadius:18,padding:15}}><View style={{flexDirection:'row',alignItems:'center',justifyContent:'space-between',marginBottom:12}}><Pressable onPress={()=>setMonth(new Date(month.getFullYear(),month.getMonth()-1,1))}><Text style={st.rowGlyph}>‹</Text></Pressable><Text style={[st.h2,{color:C.text}]}>{month.toLocaleDateString(undefined,{month:'long',year:'numeric'})}</Text><Pressable onPress={()=>setMonth(new Date(month.getFullYear(),month.getMonth()+1,1))}><Text style={st.rowGlyph}>›</Text></Pressable></View><View style={{flexDirection:'row',flexWrap:'wrap'}}>{['S','M','T','W','T','F','S'].map((x,i)=><Text key={'w'+i} style={{width:'14.285%',textAlign:'center',color:C.muted,fontSize:11,paddingVertical:6}}>{x}</Text>)}{cells.map((day,i)=>day?<Pressable key={i} onPress={()=>choose(day)} style={{width:'14.285%',height:38,alignItems:'center',justifyContent:'center',borderRadius:10,backgroundColor:value===`${month.getFullYear()}-${String(month.getMonth()+1).padStart(2,'0')}-${String(day).padStart(2,'0')}`?C.primarySoft:'transparent'}}><Text style={{color:C.text,fontWeight:'700'}}>{day}</Text></Pressable>:<View key={i} style={{width:'14.285%',height:38}} />)}</View><Pressable onPress={()=>setVisible(false)} style={[st.btn,{marginTop:10}]}><Text style={st.btnT}>Close</Text></Pressable></View></View></Modal></View>;
}

function Table({ d, stateKey }) {
  const cols = (d.columns || []).slice(0, 8).map(String);
  const [tableState, setTableState] = useSavedWidgetState(stateKey, { rows: d.rows || [], query: '', sort: -1, descending: false, selected: [] });
  const [editCell, setEditCell] = useState(null);
  const rows = Array.isArray(tableState.rows) ? tableState.rows : (d.rows || []).slice(0, 30);
  const visibleRows = rows.map((r, i) => ({ row: r, i })).filter(({ row }) => !tableState.query || row.some((v) => String(v).toLowerCase().includes(String(tableState.query).toLowerCase())));
  if (tableState.sort >= 0) visibleRows.sort((a,b) => { const x=String(a.row[tableState.sort]||''), y=String(b.row[tableState.sort]||''); return (x.localeCompare(y,undefined,{numeric:true,sensitivity:'base'})) * (tableState.descending ? -1 : 1); });
  const exportRows = () => { const chosen = tableState.selected.length ? visibleRows.filter((x) => tableState.selected.includes(x.i)) : visibleRows; Share.share({ message: [cols, ...chosen.map((x) => x.row)].map((r) => r.map((v) => '"' + String(v == null ? '' : v).replace(/"/g,'""') + '"').join(',')).join('\n') }).catch(() => {}); };
  return (
    <View style={st.col}>
      {!!d.caption && <Text style={st.cap}>{d.caption}</Text>}
      <View style={st.row}><TextInput value={tableState.query || ''} onChangeText={(query) => setTableState((s) => ({...s,query}))} placeholder="Filter rows…" placeholderTextColor={C.muted} style={[st.in,{flex:1}]} /><Btn label={'Export ' + (tableState.selected.length ? tableState.selected.length + ' selected' : 'CSV')} onPress={exportRows} /></View>
      <ScrollView horizontal showsHorizontalScrollIndicator={false}>
        <View>
          <View style={[st.tr, { backgroundColor: C.panel2 }]}>
            {cols.map((c, i) => <Pressable key={i} onPress={() => setTableState((s) => ({...s,sort:i,descending:s.sort===i?!s.descending:false}))}><Text style={[st.th, { width: Math.max(64, Math.min(160, String(c).length * 9 + 34)) }]}>{c}{tableState.sort===i?(tableState.descending?' ↓':' ↑'):''}</Text></Pressable>)}
          </View>
          {visibleRows.map(({row:r,i:ri}) => (
            <View key={ri} style={[st.tr, ri % 2 && { backgroundColor: C.panel }]}>
              <Pressable onPress={() => setTableState((s) => ({...s,selected:s.selected.includes(ri)?s.selected.filter((x)=>x!==ri):[...s.selected,ri]}))}><Text style={st.td}>{tableState.selected.includes(ri)?'☑':'□'}</Text></Pressable>
              {cols.map((c, ci) => <Pressable key={ci} onLongPress={() => setEditCell({row:ri,col:ci})} style={{width:Math.max(64,Math.min(160,String(cols[ci]).length*9+34))}}>{editCell && editCell.row===ri && editCell.col===ci ? <TextInput autoFocus value={String(r[ci] == null ? '' : r[ci])} onChangeText={(v)=>setTableState((s)=>({...s,rows:s.rows.map((rr,ix)=>ix===ri?rr.map((cell,cx)=>cx===ci?v:cell):rr)}))} onBlur={()=>setEditCell(null)} style={st.in} /> : <Text style={[st.td,{backgroundColor:tableState.selected.includes(ri)?C.primarySoft:'transparent'}]}>{Array.isArray(r) && ci < r.length ? String(r[ci]) : ''}</Text>}</Pressable>)}
            </View>
          ))}
        </View>
      </ScrollView>
    </View>
  );
}

function Chart({ d }) {
  const kind = d.kind === 'line' ? 'line' : 'bar';
  const labels = (d.labels || []).slice(0, 12).map(String);
  const series = (d.series || []).slice(0, 3).map((s) => ({
    name: (s && s.name) || '', values: ((s && s.values) || []).slice(0, 12).map((v) => (isFinite(parseFloat(v)) ? parseFloat(v) : 0)),
  }));
  const n = Math.max(labels.length, ...series.map((s) => s.values.length), 1);
  const mx = Math.max(1, ...series.flatMap((s) => s.values.map((v) => Math.abs(v))));
  const W = 320, H = 150, L = 44, B = 24, T = 12;
  const pw = Math.max(10, W - L - 8), ph = Math.max(10, H - T - B), step = pw / n;
  const grid = [];
  for (let k = 0; k < 4; k++) { const y = T + (ph * k) / 3; grid.push(<Line key={k} x1={L} y1={y} x2={W - 8} y2={y} stroke={C.line} strokeWidth={1} />); }
  const marks = [];
  series.forEach((s, si) => {
    for (let i = 0; i < s.values.length; i++) {
      const x = L + i * step, h = (ph * Math.abs(s.values[i])) / mx, y0 = T + ph - h, col = COLORS[si % 3];
      if (kind === 'bar') { const bw = step / (series.length + 1); marks.push(<Rect key={si + '-' + i} x={x + 2 + si * bw} y={y0} width={Math.max(2, bw - 2)} height={Math.max(2, h)} rx={3} fill={col} />); }
      else { if (i + 1 < s.values.length) { const h2 = (ph * Math.abs(s.values[i + 1])) / mx; marks.push(<Line key={si + '-' + i} x1={x + step / 2} y1={y0} x2={x + step * 1.5} y2={T + ph - h2} stroke={col} strokeWidth={2} />); } marks.push(<Circle key={'c' + si + '-' + i} cx={x + step / 2} cy={y0} r={3} fill={col} />); }
    }
  });
  const leg = series.filter((s) => s.name).map((s, i) => (
    <View key={i} style={st.row}>
      <View style={[st.dot, { backgroundColor: COLORS[i % 3] }]} />
      <Text style={st.cap}>{s.name}</Text>
    </View>
  ));
  return (
    <View style={[st.card, st.col]}>
      {!!d.title && <Text style={[st.h2, { color: C.text }]}>{d.title}</Text>}
      <Svg width="100%" height={H} viewBox={`0 0 ${W} ${H}`}>{grid}{marks}</Svg>
      {labels.length ? (
        <View style={{ flexDirection: 'row', justifyContent: 'space-between', marginTop: 2 }}>
          {labels.map((l, i) => <Text key={i} style={[st.cap, { flex: 1, textAlign: 'center' }]} numberOfLines={1}>{l}</Text>)}
        </View>
      ) : null}
      {leg.length ? <View style={st.colG}>{leg}</View> : null}
    </View>
  );
}

function Steps({ d }) {
  const glyph = { done: ['✓', C.ok], running: ['▶', '#6ea8ff'], error: ['✗', C.bad] };
  const items = (d.items || []).slice(0, 12).filter((it) => it && it.label);
  return (
    <View style={st.col}>
      {items.map((it, i) => {
        const g = glyph[it.status] || ['○', C.muted];
        return (
          <View key={i} style={st.row}>
            <Text style={[st.rowGlyph, { color: g[1], width: 20 }]}>{g[0]}</Text>
            <Text style={st.txt}>{it.label}</Text>
          </View>
        );
      })}
    </View>
  );
}

function Stats({ d }) {
  const items = (d.items || []).filter((it) => it && it.value).slice(0, 4);
  const list = items.length ? items : [{ value: '—' }];
  return (
    <View style={{ flexDirection: 'row', gap: 8 }}>
      {list.map((it, i) => (
        <View key={i} style={st.stat}>
          <Text style={st.statV}>{String(it.value)}</Text>
          {!!it.label && <Text style={st.cap}>{it.label}</Text>}
        </View>
      ))}
    </View>
  );
}

function Calc({ d, reply, stateKey }) {
  const [saved, setSaved] = useSavedWidgetState(stateKey, { expression: String(d.expression || '') });
  const expr = String(saved.expression || d.expression || '');
  const setExpr = (expression) => setSaved((s) => ({ ...s, expression }));
  const [out, setOut] = useState('—');
  useEffect(() => { try { setOut(num(safeEval(expr))); } catch (e) { setOut('—'); } }, [expr]);
  const send = () => { if (out !== '—' && expr.trim()) reply(expr.trim() + ' = ' + out); };
  return (
    <View style={[st.card, st.col]}>
      {!!d.title && <Text style={[st.h2, { color: C.text }]}>{d.title}</Text>}
      <TextInput style={st.in} value={expr} onChangeText={setExpr} placeholder="e.g. 1200*1.2/12" placeholderTextColor={C.muted} />
      <Text style={{ color: C.text, fontSize: 22, fontWeight: '800' }}>{out}</Text>
      <Btn label="Send result" primary onPress={send} />
    </View>
  );
}

function Cards({ d, reply }) {
  const cards = (d.cards || []).slice(0, 5).filter((c) => c && c.title);
  const acts = (d.actions || []).slice(0, 4).filter((it) => it && it.label);
  return (
    <View style={st.col}>
      {!!d.title && <Text style={st.h2}>{d.title}</Text>}
      {cards.map((c, i) => {
        const row = (
          <View style={st.cardRow}>
            {(typeof c.image === 'string' && /^https?:/i.test(c.image)) ? (
              <Image source={{ uri: c.image }} style={st.cardImg} resizeMode="cover" />
            ) : null}
            <View style={{ flex: 1, minWidth: 0 }}>
              <Text style={st.cardT}>{String(c.title)}</Text>
              {!!c.price && <Text style={st.cardP}>{String(c.price)}</Text>}
              {!!c.why && <Text style={st.cardWhy}>{String(c.why)}</Text>}
              {!!c.specs && <Text style={st.cardSpecs}>{String(c.specs)}</Text>}
            </View>
          </View>
        );
        const url = typeof c.url === 'string' && /^https:\/\//i.test(c.url) ? c.url : '';
        return (
          <Pressable
            key={i}
            onPress={() => { if (url) Linking.openURL(url); }}
            disabled={!url}
            style={({ pressed }) => [st.cardRowWrap, url && pressed && { opacity: 0.8 }]}
          >
            {row}
            {!!url && (
              <View style={st.cardLinkRow}>
                <Text style={st.cardLink}>Product page ↗</Text>
              </View>
            )}
          </Pressable>
        );
      })}
      {!cards.length && <Text style={st.cap}>No cards.</Text>}
      {acts.length ? <View style={st.col}>{acts.map((it, idx) => (
        <Btn key={idx} label={it.label} primary={idx === 0} onPress={() => {
          const url = typeof it.open === 'string' ? it.open : '';
          if (/^https?:/i.test(url)) Linking.openURL(url); else reply(String(it.reply || it.label));
        }} />
      ))}</View> : null}
    </View>
  );
}

const purchaseStatus = {
  awaiting_approval: ['Needs approval', C.warn], placed: ['Placed', C.ok], cancelled: ['Cancelled', C.muted],
  failed: ['Failed', C.bad], expired: ['Expired', C.bad], unknown: ['Status unconfirmed', C.muted],
};

function Purchase({ d, reply }) {
  const status = purchaseStatus[d.status] || purchaseStatus.unknown;
  const fields = [['Subtotal', d.subtotal], ['Tax', d.tax], ['Shipping', d.shipping]];
  return <View style={[st.card, st.col]}>
    <View style={[st.row, { justifyContent: 'space-between', flexWrap: 'wrap' }]}>
      <Text style={[st.h2, { flex: 1 }]}>{d.title}</Text>
      <View style={[st.statusPill, { backgroundColor: status[1] + '20' }]}><Text style={{ color: status[1], fontSize: 11.5, fontWeight: '800' }}>{status[0]}</Text></View>
    </View>
    {!!d.seller && <Text style={st.cap}>{d.seller}{d.order_id ? ` · Order ${d.order_id}` : ''}</Text>}
    {(d.items || []).map((item, i) => <View key={i} style={[st.row, { justifyContent: 'space-between' }]}><Text style={[st.txt, { flex: 1 }]} numberOfLines={2}>{item.quantity ? `${item.quantity} × ` : ''}{item.name}</Text><Text style={st.cap}>{item.price}</Text></View>)}
    {fields.filter(([, value]) => value).map(([label, value]) => <View key={label} style={[st.row, { justifyContent: 'space-between' }]}><Text style={st.cap}>{label}</Text><Text style={st.cap}>{value}</Text></View>)}
    {!!d.total && <View style={[st.row, { justifyContent: 'space-between', borderTopWidth: 1, borderTopColor: C.line, paddingTop: 7 }]}><Text style={st.h2}>Total {d.currency}</Text><Text style={[st.h2, { color: C.text }]}>{d.total}</Text></View>}
    {!!d.payment_method && <Text style={st.cap}>Payment method: {d.payment_method}</Text>}
    {!!d.delivery && <Text style={st.cap}>Delivery: {d.delivery}</Text>}
    {d.url ? <Pressable onPress={() => Linking.openURL(d.url)}><Text style={st.cardLink}>Open seller or order details ↗</Text></Pressable> : null}
    {d.status === 'unknown' && <Text style={[st.cap, { color: C.warn }]}>The provider has not confirmed the final order state.</Text>}
    {(d.actions || []).length ? <View style={st.col}>{d.actions.map((action, i) => <Btn key={i} label={action.label} primary={i === 0} onPress={() => reply(action.reply || action.label)} />)}</View> : null}
  </View>;
}

function Shipment({ d }) {
  return <View style={[st.card, st.col]}>
    <View style={st.row}><View style={[st.shipIcon]}><Text style={{ color: C.primary, fontSize: 17, fontWeight: '900' }}>↗</Text></View><View style={{ flex: 1 }}><Text style={st.h2}>{d.title}</Text><Text style={st.cap}>{d.carrier || 'Carrier'} · {d.status || 'Status unconfirmed'}</Text></View></View>
    {!!d.tracking_number && <Text style={st.txt}>Tracking: {d.tracking_number}</Text>}
    {!!d.eta && <Text style={st.cap}>Estimated delivery: {d.eta}</Text>}
    {!!d.last_update && <Text style={st.cap}>Last update: {d.last_update}</Text>}
    {(d.items || []).length ? <Text style={st.cap}>Items: {d.items.join(', ')}</Text> : null}
    {d.url ? <Pressable onPress={() => Linking.openURL(d.url)}><Text style={st.cardLink}>Track shipment ↗</Text></Pressable> : null}
  </View>;
}

const travelStatus = { research: ['Options to review', C.primary], awaiting_approval: ['Needs approval', C.warn], booked: ['Provider confirmed', C.ok], cancelled: ['Cancelled', C.muted], failed: ['Booking failed', C.bad], expired: ['Expired', C.bad] };
function Travel({ d, reply }) {
  const status = travelStatus[d.status] || travelStatus.research;
  return <View style={[st.card, st.col]}>
    <View style={[st.row, { justifyContent: 'space-between', flexWrap: 'wrap' }]}>
      <View style={{ flex: 1 }}><Text style={st.h2}>{d.title}</Text><Text style={st.cap}>{String(d.kind || 'trip').replace(/^./, (x) => x.toUpperCase())} · {d.options.length} sourced option{d.options.length === 1 ? '' : 's'}</Text></View>
      <View style={[st.statusPill, { backgroundColor: status[1] + '20' }]}><Text style={{ color: status[1], fontSize: 11.5, fontWeight: '800' }}>{status[0]}</Text></View>
    </View>
    {d.options.map((item, i) => <View key={i} style={{ borderTopWidth: 1, borderTopColor: C.line, paddingTop: 9, marginTop: 3, gap: 4 }}>
      <View style={st.row}>
        {item.image ? <Image source={{ uri: item.image }} style={{ width: 48, height: 48, borderRadius: 10, backgroundColor: C.line }} /> : null}
        <View style={{ flex: 1 }}><Text style={st.txt} numberOfLines={2}>{item.title || 'Option ' + (i + 1)}</Text><Text style={st.cap}>{item.provider}</Text></View>
        {!!item.price && <Text style={[st.txt, { fontWeight: '800' }]}>{item.price}</Text>}
      </View>
      {!!item.dates && <Text style={st.cap}>{item.dates}</Text>}
      {!!item.details && <Text style={st.cap}>{item.details}</Text>}
      {!!item.url && <Pressable onPress={() => Linking.openURL(item.url)}><Text style={st.cardLink}>Open provider details ↗</Text></Pressable>}
    </View>)}
    {!d.options.length && <Text style={st.cap}>No sourced options were included.</Text>}
    {!!d.confirmation && <Text style={[st.txt, { color: C.ok, fontWeight: '700' }]}>Provider confirmation: {d.confirmation}</Text>}
    {d.status !== 'booked' && <Text style={[st.cap, { color: C.warn }]}>Options are research only until the provider confirms a reservation.</Text>}
    {(d.actions || []).length ? <View style={st.col}>{d.actions.map((action, i) => <Btn key={i} label={action.label} primary={i === 0} onPress={() => reply(action.reply || action.label)} />)}</View> : null}
  </View>;
}

function AppPreview({ d, reply, stateKey, onSaveSpace }) {
  const components = Array.isArray(d.components) ? d.components.slice(0, 12) : [];
  return <View style={[st.card, st.col]}>
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}><View style={{ width: 28, height: 28, borderRadius: 9, backgroundColor: C.primarySoft, alignItems: 'center', justifyContent: 'center' }}><Text style={{ color: C.primary, fontWeight: '900' }}>▣</Text></View><Text style={[st.h2, { flex: 1 }]}>{d.title || 'Interactive app preview'}</Text></View>
    {!!d.description && <Text style={st.cap}>{d.description}</Text>}
    <View style={{ height: 1, backgroundColor: C.line, marginVertical: 3 }} />
    {components.map((block, i) => <View key={i} style={{ marginTop: 5 }}>{uiBlock(block, reply, `${stateKey || 'preview'}_app_${i}`)}</View>)}
    {!components.length && <Text style={st.cap}>This preview has no components yet.</Text>}
    {typeof onSaveSpace === 'function' ? <Pressable accessibilityRole="button" onPress={() => onSaveSpace(d)} style={[st.btn, { marginTop: 5 }]}><Text style={st.btnT}>Save and pin as a Space</Text></Pressable> : null}
    <Text style={[st.cap, { marginTop: 4 }]}>Safe preview · built from approved ZerotheBot components</Text>
  </View>;
}

function LiveTable({ d }) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState('');
  const source = d.source || 'meetings';
  const refresh = Math.max(15, Math.min(600, Number(d.refresh_seconds) || 60));
  useEffect(() => {
    let alive = true;
    const load = async () => {
      try { const r = await api('/api/live-data?kind=' + encodeURIComponent(source)); if (alive) { setData(r); setErr(''); } }
      catch (e) { if (alive) setErr(String(e.message || e)); }
    };
    load();
    const t = setInterval(load, refresh * 1000);
    return () => { alive = false; clearInterval(t); };
  }, [source, refresh]);
  if (err && !data) return <View style={st.card}><Text style={st.lbl}>Live data unavailable: {err}</Text></View>;
  if (!data) return <View style={st.card}><Text style={st.lbl}>{d.title || 'Live data'} — loading…</Text></View>;
  return <Table d={{ caption: (d.title || 'Live') + ' · refreshes ' + refresh + 's', columns: data.columns || [], rows: data.rows || [] }} stateKey={source} />;
}

function MapView({ d }) {
  const lat = Number(d.lat), lng = Number(d.lng);
  const bbox = `${lng - 0.01}%2C${lat - 0.01}%2C${lng + 0.01}%2C${lat + 0.01}`;
  const uri = `https://www.openstreetmap.org/export/embed.html?bbox=${bbox}&layer=mapnik&marker=${lat}%2C${lng}`;
  return (
    <View style={st.card}>
      {!!d.title && <Text style={st.h2}>{d.title}</Text>}
      <WebView source={{ uri }} style={{ width: '100%', height: 220, borderRadius: 10, overflow: 'hidden' }} javaScriptEnabled domStorageEnabled={false} />
      <Text style={st.cap}>{d.label ? d.label + ' · ' : ''}{lat.toFixed(4)}, {lng.toFixed(4)} · © OpenStreetMap</Text>
    </View>
  );
}

const RENDER = { buttons: Buttons, form: Form, table: Table, chart: Chart, steps: Steps, stats: Stats, calculator: Calc, cards: Cards, purchase: Purchase, shipment: Shipment, travel: Travel, live: LiveTable, map: MapView, app: AppPreview };

export function uiBlock(d, reply, stateKey, onSaveSpace) {
  if (d && typeof d === 'object' && TYPES.indexOf(d.type) >= 0) {
    try { const W = RENDER[d.type]; return <W d={d} reply={reply} stateKey={stateKey} onSaveSpace={onSaveSpace} />; }
    catch (e) { /* fall through */ }
  }
  return <Text style={st.note}>That block didn't render — ask the Bot to try again.</Text>;
}

export function aiBody(text, renderText, reply, stateKey, onSaveSpace) {
  const t = String(text || '');
  const segs = uiSplit(t);
  if (!segs.some(([k]) => k === 'ui')) return renderText(t);
  return segs.map(([k, v], i) => (k === 'text'
    ? <View key={i}>{renderText(v)}</View>
    : v == null
      ? <Text key={i} style={st.note}>That interactive block didn't parse — ask the Bot to try again.</Text>
      : <View key={i}>{uiBlock(v, reply, stateKey + '_' + i, onSaveSpace)}</View>));
}

const st = StyleSheet.create({
  col: { gap: 6, marginVertical: 4 },
  colG: { flexDirection: 'row', gap: 12, marginTop: 6 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  btn: { backgroundColor: C.panel, borderRadius: 999, borderWidth: 1, borderColor: C.line, paddingVertical: 10, paddingHorizontal: 14, alignItems: 'center' },
  btnP: { backgroundColor: C.solid, borderColor: C.solid },
  btnT: { color: C.text, fontSize: 13.5, fontWeight: '800' },
  h2: { color: C.text, fontSize: 15, fontWeight: '800', letterSpacing: -0.2 },
  lbl: { color: C.muted, fontSize: 12 },
  in: { backgroundColor: C.card, borderWidth: 1, borderColor: C.line, borderRadius: 12, padding: 10, color: C.text, fontSize: 14 },
  card: { backgroundColor: C.card, borderWidth: 1, borderColor: C.line, borderRadius: 14, padding: 12 },
  tr: { flexDirection: 'row' },
  th: { color: C.text, fontSize: 12.5, fontWeight: '700', padding: 8 },
  td: { color: C.text, fontSize: 13, padding: 8 },
  cap: { color: C.muted, fontSize: 12 },
  stat: { flex: 1, backgroundColor: C.card, borderWidth: 1, borderColor: C.line, borderRadius: 14, padding: 12 },
  statV: { color: C.text, fontSize: 21, fontWeight: '800', letterSpacing: -0.5 },
  rowGlyph: { color: C.text, fontSize: 15, width: 20, textAlign: 'center' },
  choiceWrap: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  choice: { borderRadius: 999, paddingVertical: 7, paddingHorizontal: 11, backgroundColor: C.panel, borderWidth: 1, borderColor: C.line },
  choiceOn: { backgroundColor: C.primarySoft, borderColor: C.primary },
  choiceT: { color: C.text, fontWeight: '700', fontSize: 12 },
  choiceTOn: { color: C.primary },
  txt: { color: C.text, fontSize: 14, flex: 1, fontWeight: '600' },
  dot: { width: 10, height: 10, borderRadius: 3 },
  cardRow: { flexDirection: 'row', gap: 10, backgroundColor: C.card, borderWidth: 1, borderColor: C.line, borderRadius: 14, padding: 12, alignItems: 'flex-start' },
  cardRowWrap: { marginBottom: 8, borderRadius: 14 },
  cardLinkRow: { alignItems: 'flex-end', marginTop: 2 },
  cardLink: { color: C.work, fontSize: 12, fontWeight: '800', opacity: 0.9 },
  cardImg: { width: 72, height: 72, borderRadius: 12, backgroundColor: C.panel2 },
  cardT: { color: C.text, fontSize: 14.5, fontWeight: '800' },
  cardP: { color: C.ok, fontSize: 14, fontWeight: '800', marginTop: 1 },
  cardWhy: { color: C.text, fontSize: 12.5, marginTop: 4, opacity: .92 },
  cardSpecs: { color: C.muted, fontSize: 12, marginTop: 3 },
  statusPill: { borderRadius: 999, paddingHorizontal: 9, paddingVertical: 5 },
  shipIcon: { width: 34, height: 34, borderRadius: 12, backgroundColor: C.primarySoft, alignItems: 'center', justifyContent: 'center' },
  note: { color: C.muted, fontStyle: 'italic', marginVertical: 4 },
});

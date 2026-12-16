// uikit — ZerotheBot design-system components (2026 refresh).
// One visual language for every screen: card surfaces, hairline borders,
// status dots, pastel stat tiles, execution + approval cards, drawer & bar nav.
// No new dependencies: icons are inline react-native-svg line drawings.
import React, { useEffect, useState } from 'react';
import { View, Text, Pressable, Modal, ScrollView, StyleSheet, Dimensions } from 'react-native';
import Svg, { Path, Circle as SvgCircle, Line, Rect, Ellipse } from 'react-native-svg';
import { C, cardBox, shadow } from './theme';

// ---------------------------------------------------------------- icons
// Crisp, geometric line icons (no emoji in chrome, per product rule).
const ICONS = {
  back: (p) => <Path d="M15 4 L7 12 L15 20" {...p} />,
  chevron: (p) => <Path d="M9 5 L15 12 L9 19" {...p} />,
  search: (p) => (
    <React.Fragment>
      <SvgCircle cx="11" cy="11" r="6.5" {...p} />
      <Line x1="16" y1="16" x2="20.5" y2="20.5" {...p} />
    </React.Fragment>
  ),
  plus: (p) => <React.Fragment><Line x1="12" y1="5" x2="12" y2="19" {...p} /><Line x1="5" y1="12" x2="19" y2="12" {...p} /></React.Fragment>,
  send: (p) => <Path d="M4 12 L20 4 L14.5 20 L11.5 13.5 L4 12 Z" {...p} />,
  stop: (p) => <Rect x="7" y="7" width="10" height="10" rx="2" {...p} />,
  attach: (p) => <Path d="M8 13 V7.5 A4 4 0 0 1 16 7.5 V15 A5.5 5.5 0 0 1 5 15 V8" {...p} />,
  info: (p) => (
    <React.Fragment>
      <SvgCircle cx="12" cy="12" r="8.5" {...p} />
      <Line x1="12" y1="11" x2="12" y2="16.5" {...p} />
      <SvgCircle cx="12" cy="7.6" r="0.6" fill={p.stroke || p.color} strokeWidth={0.6} {...p} />
    </React.Fragment>
  ),
  more: (p) => (
    <React.Fragment>
      <SvgCircle cx="5.5" cy="12" r="1.4" fill={p.stroke || p.color} strokeWidth={0} {...p} />
      <SvgCircle cx="12" cy="12" r="1.4" fill={p.stroke || p.color} strokeWidth={0} {...p} />
      <SvgCircle cx="18.5" cy="12" r="1.4" fill={p.stroke || p.color} strokeWidth={0} {...p} />
    </React.Fragment>
  ),
  home: (p) => <Path d="M4 11 L12 4.5 L20 11 V19.5 H14.5 V14.5 H9.5 V19.5 H4 Z" {...p} />,
  bots: (p) => (
    <React.Fragment>
      <Rect x="5" y="7" width="14" height="11" rx="3.5" {...p} />
      <SvgCircle cx="9.5" cy="12" r="1.2" fill={p.stroke || p.color} strokeWidth={0} {...p} />
      <SvgCircle cx="14.5" cy="12" r="1.2" fill={p.stroke || p.color} strokeWidth={0} {...p} />
      <Line x1="12" y1="4" x2="12" y2="7" {...p} />
      <SvgCircle cx="12" cy="3.4" r="1.1" {...p} />
    </React.Fragment>
  ),
  inbox: (p) => (
    <React.Fragment>
      <Path d="M4.5 6 H19.5 V18.5 A1.5 1.5 0 0 1 18 20 H6 A1.5 1.5 0 0 1 4.5 18.5 Z" {...p} />
      <Path d="M4.5 13 H9 A3 3 0 0 0 15 13 H19.5" {...p} />
    </React.Fragment>
  ),
  tasks: (p) => (
    <React.Fragment>
      <Rect x="3" y="5" width="18" height="14" rx="2" {...p} />
      <Rect x="6" y="8" width="6" height="6" {...p} />
      <Rect x="12" y="8" width="6" height="4" {...p} />
      <Rect x="12" y="12" width="6" height="4" {...p} />
    </React.Fragment>
  ),
  tools: (p) => (
    <React.Fragment>
      <Rect x="4.5" y="4.5" width="15" height="15" rx="3.5" {...p} />
      <Line x1="4.5" y1="9.5" x2="19.5" y2="9.5" {...p} />
      <Line x1="9.5" y1="9.5" x2="9.5" y2="19.5" {...p} />
    </React.Fragment>
  ),
  signout: (p) => (
    <React.Fragment>
      <Path d="M14 4 H6.5 V20 H14" {...p} />
      <Line x1="10" y1="12" x2="19" y2="12" {...p} />
      <Path d="M16 9.5 L19 12 L16 14.5" {...p} />
    </React.Fragment>
  ),
  computer: (p) => (
    <React.Fragment>
      <Rect x="3.5" y="5" width="17" height="11.5" rx="2.5" {...p} />
      <Line x1="9" y1="20" x2="15" y2="20" {...p} />
      <Line x1="12" y1="16.5" x2="12" y2="20" {...p} />
    </React.Fragment>
  ),
  skills: (p) => (
    <React.Fragment>
      <Rect x="4" y="4" width="7" height="7" rx="2" {...p} />
      <Rect x="13" y="4" width="7" height="7" rx="2" {...p} />
      <Rect x="4" y="13" width="7" height="7" rx="2" {...p} />
      <Line x1="16.5" y1="14" x2="16.5" y2="19" {...p} />
      <Line x1="14" y1="16.5" x2="19" y2="16.5" {...p} />
    </React.Fragment>
  ),
  routines: (p) => (
    <React.Fragment>
      <SvgCircle cx="12" cy="12" r="8.2" {...p} />
      <Path d="M12 7.5 V12 L15 14" {...p} />
    </React.Fragment>
  ),
  workflow: (p) => (
    <React.Fragment>
      <Rect x="3.5" y="4" width="6" height="6" rx="1.8" {...p} />
      <Rect x="14.5" y="14" width="6" height="6" rx="1.8" {...p} />
      <Path d="M6.5 10 V17 H14.5" {...p} />
      <Path d="M17.5 14 V7 H9.5" {...p} />
    </React.Fragment>
  ),
  swarm: (p) => (
    <React.Fragment>
      <SvgCircle cx="7" cy="7" r="3" {...p} />
      <SvgCircle cx="17" cy="7" r="3" {...p} />
      <SvgCircle cx="7" cy="17" r="3" {...p} />
      <SvgCircle cx="17" cy="17" r="3" {...p} />
      <Line x1="10" y1="7" x2="14" y2="7" {...p} />
      <Line x1="10" y1="17" x2="14" y2="17" {...p} />
      <Line x1="7" y1="10" x2="7" y2="14" {...p} />
      <Line x1="17" y1="10" x2="17" y2="14" {...p} />
    </React.Fragment>
  ),
  memory: (p) => (
    <React.Fragment>
      <Ellipse cx="12" cy="6" rx="7" ry="2.8" {...p} />
      <Path d="M5 6 V18 C5 19.6 8.1 20.8 12 20.8 C15.9 20.8 19 19.6 19 18 V6" {...p} />
      <Path d="M5 12 C5 13.6 8.1 14.8 12 14.8 C15.9 14.8 19 13.6 19 12" {...p} />
    </React.Fragment>
  ),
  usage: (p) => (
    <React.Fragment>
      <Line x1="5" y1="20" x2="5" y2="12" {...p} />
      <Line x1="10" y1="20" x2="10" y2="5" {...p} />
      <Line x1="15" y1="20" x2="15" y2="10" {...p} />
      <Line x1="20" y1="20" x2="20" y2="15" {...p} />
    </React.Fragment>
  ),
  analytics: (p) => (
    <React.Fragment>
      <Path d="M4 17 L9.5 11 L13.5 14.5 L20 7" {...p} />
      <Path d="M15.5 7 H20 V11.5" {...p} />
    </React.Fragment>
  ),
  webhooks: (p) => (
    <React.Fragment>
      <Path d="M10.5 13.5 A3.6 3.6 0 0 1 10.5 8 L13 5.6 A3.6 3.6 0 1 1 18.4 11 L16.5 13" {...p} />
      <Path d="M13.5 10.5 A3.6 3.6 0 0 1 13.5 16 L11 18.4 A3.6 3.6 0 1 1 5.6 13 L7.5 11" {...p} />
    </React.Fragment>
  ),
  marketplace: (p) => (
    <React.Fragment>
      <Path d="M4.5 8 H19.5 L18.2 19.5 A1.4 1.4 0 0 1 16.8 20.7 H7.2 A1.4 1.4 0 0 1 5.8 19.5 Z" {...p} />
      <Path d="M8.5 8 V6.5 A3.5 3.5 0 0 1 15.5 6.5 V8" {...p} />
    </React.Fragment>
  ),
  plugins: (p) => (
    <React.Fragment>
      <Path d="M9 4 V7.5 H6.5 A1.5 1.5 0 0 0 5 9 V11.5" {...p} />
      <Path d="M15 4 V7.5 H17.5 A1.5 1.5 0 0 1 19 9 V11.5" {...p} />
      <Path d="M5 11.5 H19 V16 A5.5 5.5 0 0 1 13.5 21.5 H10.5 A5.5 5.5 0 0 1 5 16 Z" {...p} />
    </React.Fragment>
  ),
  gear: (p) => (
    <React.Fragment>
      <SvgCircle cx="12" cy="12" r="3.2" {...p} />
      <Path d="M12 3 V5.4 M12 18.6 V21 M4.2 7.5 L6.3 8.7 M17.7 15.3 L19.8 16.5 M4.2 16.5 L6.3 15.3 M17.7 8.7 L19.8 7.5" {...p} />
    </React.Fragment>
  ),
  sliders: (p) => (
    <React.Fragment>
      <Line x1="5" y1="21" x2="5" y2="14" {...p} />
      <Line x1="5" y1="10" x2="5" y2="3" {...p} />
      <Line x1="12" y1="21" x2="12" y2="12" {...p} />
      <Line x1="12" y1="8" x2="12" y2="3" {...p} />
      <Line x1="19" y1="21" x2="19" y2="16" {...p} />
      <Line x1="19" y1="12" x2="19" y2="3" {...p} />
      <Line x1="3" y1="12" x2="7" y2="12" {...p} />
      <Line x1="10" y1="10" x2="14" y2="10" {...p} />
      <Line x1="17" y1="14" x2="21" y2="14" {...p} />
    </React.Fragment>
  ),
  chat: (p) => (
    <React.Fragment>
      <Path d="M4 6.5 A2.5 2.5 0 0 1 6.5 4 H17.5 A2.5 2.5 0 0 1 20 6.5 V14 A2.5 2.5 0 0 1 17.5 16.5 H9 L4.8 20.2 L4 20 Z" {...p} />
      <Line x1="8.5" y1="10" x2="15.5" y2="10" {...p} />
    </React.Fragment>
  ),
  // --- line icons that replace pictorial emoji in the UI chrome
  users: (p) => (
    <React.Fragment>
      <SvgCircle cx="9" cy="8" r="3.2" {...p} />
      <Path d="M3.5 19 A5.5 5.5 0 0 1 14.5 19" {...p} />
      <Path d="M16 5.6 A3.2 3.2 0 0 1 16 11.4" {...p} />
      <Path d="M17.5 14.2 A5.5 5.5 0 0 1 20.5 19" {...p} />
    </React.Fragment>
  ),
  message: (p) => (
    <React.Fragment>
      <Path d="M4 5.5 A1.5 1.5 0 0 1 5.5 4 H18.5 A1.5 1.5 0 0 1 20 5.5 V13 A1.5 1.5 0 0 1 18.5 14.5 H10 L6 18 V14.5 H5.5 A1.5 1.5 0 0 1 4 13 Z" {...p} />
    </React.Fragment>
  ),
  folder: (p) => (
    <Path d="M3.5 7 A1.5 1.5 0 0 1 5 5.5 H9 L11 8 H19 A1.5 1.5 0 0 1 20.5 9.5 V17.5 A1.5 1.5 0 0 1 19 19 H5 A1.5 1.5 0 0 1 3.5 17.5 Z" {...p} />
  ),
  file: (p) => (
    <React.Fragment>
      <Path d="M6 3.5 H14 L18.5 8 V19 A1.5 1.5 0 0 1 17 20.5 H7 A1.5 1.5 0 0 1 5.5 19 V5 A1.5 1.5 0 0 1 7 3.5 Z" {...p} />
      <Line x1="13.5" y1="4" x2="13.5" y2="8.5" {...p} />
      <Line x1="13.5" y1="8.5" x2="18" y2="8.5" {...p} />
    </React.Fragment>
  ),
  refresh: (p) => (
    <React.Fragment>
      <Path d="M19.5 12 A7.5 7.5 0 1 1 17 5.8" {...p} />
      <Path d="M17.5 3.5 V6.5 H14.5" {...p} />
    </React.Fragment>
  ),
  check: (p) => <Path d="M4.5 12.5 L9.5 17.5 L19.5 6.5" {...p} />,
  robot: (p) => (
    <React.Fragment>
      <Rect x="4" y="7.5" width="16" height="12" rx="3.5" {...p} />
      <Line x1="12" y1="3.5" x2="12" y2="7.5" {...p} />
      <SvgCircle cx="12" cy="3" r="1.2" {...p} />
      <SvgCircle cx="9" cy="13" r="1.3" {...p} />
      <SvgCircle cx="15" cy="13" r="1.3" {...p} />
    </React.Fragment>
  ),
  mail: (p) => (
    <React.Fragment>
      <Rect x="3" y="5.5" width="18" height="13" rx="2.5" {...p} />
      <Path d="M3.8 7 L12 13 L20.2 7" {...p} />
    </React.Fragment>
  ),
  cart: (p) => (
    <React.Fragment>
      <Path d="M3.5 4.5 H6.5 L9 15.5 H17.5 L20 8 H7.5" {...p} />
      <SvgCircle cx="10" cy="19" r="1.4" {...p} />
      <SvgCircle cx="17" cy="19" r="1.4" {...p} />
    </React.Fragment>
  ),
  camera: (p) => (
    <React.Fragment>
      <Path d="M3.5 8.5 H8 L9.5 6 H14.5 L16 8.5 H20.5 V18 A1.5 1.5 0 0 1 19 19.5 H5 A1.5 1.5 0 0 1 3.5 18 Z" {...p} />
      <SvgCircle cx="12" cy="13.5" r="3.6" {...p} />
    </React.Fragment>
  ),
  chart: (p) => (
    <React.Fragment>
      <Line x1="4" y1="4" x2="4" y2="20" {...p} />
      <Line x1="4" y1="20" x2="20" y2="20" {...p} />
      <Rect x="7" y="12" width="3" height="6" {...p} />
      <Rect x="12" y="8" width="3" height="10" {...p} />
      <Rect x="17" y="14" width="3" height="4" {...p} />
    </React.Fragment>
  ),
  bank: (p) => (
    <React.Fragment>
      <Path d="M3.5 9 L12 4 L20.5 9" {...p} />
      <Line x1="5.5" y1="11" x2="5.5" y2="17.5" {...p} />
      <Line x1="10" y1="11" x2="10" y2="17.5" {...p} />
      <Line x1="14" y1="11" x2="14" y2="17.5" {...p} />
      <Line x1="18.5" y1="11" x2="18.5" y2="17.5" {...p} />
      <Line x1="3.5" y1="19.5" x2="20.5" y2="19.5" {...p} />
    </React.Fragment>
  ),
  image: (p) => (
    <React.Fragment>
      <Rect x="3.5" y="5" width="17" height="14" rx="2.5" {...p} />
      <SvgCircle cx="8.5" cy="10" r="1.6" {...p} />
      <Path d="M4.5 17 L9.5 12 L13 15 L16 11.5 L19.5 15.5" {...p} />
    </React.Fragment>
  ),
  plug: (p) => (
    <React.Fragment>
      <Path d="M9 3.5 V8 M15 3.5 V8" {...p} />
      <Path d="M6.5 8 H17.5 V11.5 A5.5 5.5 0 0 1 6.5 11.5 Z" {...p} />
      <Line x1="12" y1="17" x2="12" y2="20.5" {...p} />
    </React.Fragment>
  ),
  target: (p) => (
    <React.Fragment>
      <SvgCircle cx="12" cy="12" r="8.5" {...p} />
      <SvgCircle cx="12" cy="12" r="4.5" {...p} />
      <SvgCircle cx="12" cy="12" r="1.2" fill={p.stroke || p.color} strokeWidth={0} {...p} />
    </React.Fragment>
  ),
  wrench: (p) => (
    <React.Fragment>
      <Path d="M15.5 4.5 A5 5 0 0 0 8 12 L4.5 19.5 A1.8 1.8 0 0 0 7.5 21 L11 16 A5 5 0 0 0 18.5 8.5 L15 10 L13 8 L14.5 4.5 Z" {...p} />
    </React.Fragment>
  ),
  doc: (p) => (
    <React.Fragment>
      <Path d="M6 3.5 H13 L17.5 8 V19 A1.5 1.5 0 0 1 16 20.5 H6 A1.5 1.5 0 0 1 4.5 19 V5 A1.5 1.5 0 0 1 6 3.5 Z" {...p} />
      <Line x1="8" y1="11" x2="14" y2="11" {...p} />
      <Line x1="8" y1="14.5" x2="14" y2="14.5" {...p} />
    </React.Fragment>
  ),
  phone: (p) => (
    <React.Fragment>
      <Rect x="7" y="2.5" width="10" height="19" rx="2.5" {...p} />
      <Line x1="10.5" y1="5.5" x2="13.5" y2="5.5" {...p} />
      <SvgCircle cx="12" cy="18" r="1" fill={p.stroke || p.color} strokeWidth={0} {...p} />
    </React.Fragment>
  ),
  clipboard: (p) => (
    <React.Fragment>
      <Path d="M8 4.5 H6.5 A1.5 1.5 0 0 0 5 6 V18.5 A1.5 1.5 0 0 0 6.5 20 H17.5 A1.5 1.5 0 0 0 19 18.5 V6 A1.5 1.5 0 0 0 17.5 4.5 H16" {...p} />
      <Rect x="8" y="2.5" width="8" height="4" rx="1.2" {...p} />
    </React.Fragment>
  ),
  pause: (p) => (
    <React.Fragment>
      <Rect x="7" y="5" width="3.5" height="14" rx="1" {...p} />
      <Rect x="13.5" y="5" width="3.5" height="14" rx="1" {...p} />
    </React.Fragment>
  ),
  play: (p) => <Path d="M7 4.5 L19 12 L7 19.5 Z" {...p} />,
  shield: (p) => (
    <React.Fragment>
      <Path d="M12 3 L19.5 6 V12 C19.5 16.5 16 19.5 12 21 C8 19.5 4.5 16.5 4.5 12 V6 Z" {...p} />
      <Line x1="8.8" y1="12" x2="11.2" y2="14.4" {...p} />
      <Line x1="11.2" y1="14.4" x2="15.5" y2="9.6" {...p} />
    </React.Fragment>
  ),
};

export function Icon({ name, size = 20, color = C.text, width = 2 }) {
  const draw = ICONS[name];
  if (!draw) return null;
  const strokeProps = { stroke: color, strokeWidth: width, strokeLinecap: 'round', strokeLinejoin: 'round', fill: 'none' };
  return (
    <Svg width={size} height={size} viewBox="0 0 24 24">{draw({ ...strokeProps })}</Svg>
  );
}

// ---------------------------------------------------------------- primitives
export function Dot({ color = C.ok, size = 8, ring = false }) {
  return (
    <View style={{
      width: size, height: size, borderRadius: size / 2, backgroundColor: color,
      borderWidth: ring ? 2 : 0, borderColor: ring ? '#FFFFFF80' : 'transparent',
    }} />
  );
}

const CHIP_TINT = {
  live: { bg: C.primarySoft, fg: C.primary },
  ok: { bg: C.okSoft, fg: C.ok },
  warn: { bg: C.warnSoft, fg: C.warn },
  bad: { bg: C.badSoft, fg: C.bad },
  soft: { bg: C.panel, fg: C.muted },
};
export function Chip({ label, tint = 'soft', style }) {
  const c = CHIP_TINT[tint] || CHIP_TINT.soft;
  return (
    <View style={[{ backgroundColor: c.bg, borderRadius: 999, paddingHorizontal: 9, paddingVertical: 3 }, style]}>
      <Text style={{ color: c.fg, fontSize: 11, fontWeight: '700' }}>{String(label)}</Text>
    </View>
  );
}

export function SectionHead({ title, actionText, onAction, style }) {
  return (
    <View style={[{
      flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between',
      paddingHorizontal: 18, marginTop: 18, marginBottom: 10,
    }, style]}>
      <Text style={{ color: C.text, fontSize: 16.5, fontWeight: '800', letterSpacing: -0.2 }}>{title}</Text>
      {actionText ? (
        <Pressable onPress={onAction} hitSlop={8}>
          <Text style={{ color: C.primary, fontSize: 12.5, fontWeight: '700' }}>{actionText}</Text>
        </Pressable>
      ) : null}
    </View>
  );
}

export function Card({ children, style, onPress, pressedStyle }) {
  if (!onPress) return <View style={[cardBox, style]}>{children}</View>;
  return (
    <Pressable onPress={onPress} style={({ pressed }) => [cardBox, style, (pressed || pressedStyle) && { opacity: 0.92 }]}>
      {children}
    </Pressable>
  );
}

// Pastel stat tile (reference dashboard: tinted tile, caption + big value)
const TILE_TINTS = {
  violet: { bg: C.violetSoft, icon: C.violet },
  blue: { bg: C.primarySoft, icon: C.primary },
  green: { bg: C.greenSoft, icon: C.greenT },
  orange: { bg: C.orangeSoft, icon: C.orangeT },
};
export function StatTile({ tint = 'blue', caption, value, sub, onPress, style }) {
  const t = TILE_TINTS[tint] || TILE_TINTS.blue;
  const body = (
    <React.Fragment>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 7 }}>
        <View style={{ width: 26, height: 26, borderRadius: 9, backgroundColor: t.bg2 || t.bg, alignItems: 'center', justifyContent: 'center' }}>
          <View style={{ width: 10, height: 10, borderRadius: 5, backgroundColor: t.icon }} />
        </View>
        <Text style={{ color: C.muted, fontSize: 11.5, fontWeight: '700' }} numberOfLines={1}>{caption}</Text>
      </View>
      <View style={{ marginTop: 8, flexDirection: 'row', alignItems: 'flex-end', gap: 6 }}>
        <Text style={{ color: C.text, fontSize: 22, fontWeight: '800', letterSpacing: -0.5 }}>{value}</Text>
        {sub != null && sub !== '' ? (
          <Text style={{ color: C.faint, fontSize: 10.5, fontWeight: '600', paddingBottom: 2 }} numberOfLines={1}>{sub}</Text>
        ) : null}
      </View>
    </React.Fragment>
  );
  return (
    <Card onPress={onPress} style={[{ width: '47.6%', aspectRatio: undefined, borderColor: 'transparent', shadowOpacity: 0, paddingHorizontal: 14, paddingVertical: 12 }, style]}>
      {body}
    </Card>
  );
}

// Buttons
export function Btn({ label, onPress, kind = 'primary', small, disabled, style, busy }) {
  const base = {
    primary: { bg: C.primary, fg: '#fff', border: null },
    soft: { bg: C.panel, fg: C.text, border: null },
    outline: { bg: 'transparent', fg: C.text, border: C.line },
    danger: { bg: 'transparent', fg: C.bad, border: C.bad },
    dangerSolid: { bg: C.bad, fg: '#fff', border: null },
  }[kind] || {};
  return (
    <Pressable onPress={onPress} disabled={disabled}
      style={({ pressed }) => [{
        backgroundColor: base.bg, borderWidth: base.border ? 1.4 : 0, borderColor: base.border,
        borderRadius: 999, paddingHorizontal: small ? 14 : 18, paddingVertical: small ? 8 : 11,
        alignItems: 'center', justifyContent: 'center', opacity: disabled ? 0.5 : (pressed ? 0.9 : 1),
      }, style]}>
      <Text style={{ color: base.fg, fontSize: small ? 12.5 : 14, fontWeight: '800', letterSpacing: 0.1 }}>
        {busy ? 'Working…' : label}
      </Text>
    </Pressable>
  );
}

export function Input({ style, ...rest }) {
  return (
    <View style={[{ backgroundColor: C.panel, borderRadius: 14, borderWidth: 1, borderColor: 'transparent' }, style]}>
      <TextInput {...rest} placeholderTextColor={C.faint}
        style={{ color: C.text, fontSize: 14.5, fontWeight: '500', paddingHorizontal: 14, paddingVertical: 10 }} />
    </View>
  );
}

export function EmptyState({ title, sub, actionLabel, onAction }) {
  return (
    <View style={{ alignItems: 'center', paddingVertical: 40, paddingHorizontal: 30, gap: 6 }}>
      <View style={{ width: 52, height: 52, borderRadius: 18, backgroundColor: C.panel, alignItems: 'center', justifyContent: 'center', marginBottom: 6 }}>
        <View style={{ width: 20, height: 20, borderRadius: 7, borderWidth: 2.2, borderColor: C.faint }} />
      </View>
      <Text style={{ color: C.text, fontSize: 16, fontWeight: '800' }}>{title}</Text>
      {!!sub && <Text style={{ color: C.muted, fontSize: 12.5, textAlign: 'center' }}>{sub}</Text>}
      {actionLabel ? <Btn label={actionLabel} onPress={onAction} style={{ marginTop: 10 }} /> : null}
    </View>
  );
}

// ------------------------------------------------------- execution card
// Compact, expandable "what the agent is doing" card (reference design).
// steps: [{ label, state: 'done' | 'run' | 'todo' }], progress: 0..100
export function ExecutionCard({ title = 'Task Execution', live = false, steps = [], progress, note, defaultOpen = false, style }) {
  const [open, setOpen] = useState(defaultOpen);
  const hasFailure = steps.some((step) => step.state === 'error');
  const completed = steps.length > 0 && steps.every((step) => step.state === 'done');
  // Keep the conversation focused on the user-facing answer. Step detail is
  // available on demand; collapsed cards never surface commands or tool names.
  const shown = open ? steps : [];
  const shownList = shown.length ? shown : steps.slice(-3);
  return (
    <Card style={[{ padding: 12, borderColor: C.primaryBorder, backgroundColor: '#FBFCFF' }, style]}>
      <Pressable onPress={() => setOpen((o) => !o)}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
          <View style={{ width: 20, height: 20, borderRadius: 7, backgroundColor: C.primary, alignItems: 'center', justifyContent: 'center', marginTop: 1 }}>
            <Svg width={11} height={11} viewBox="0 0 24 24"><Path d="M13 2 L4.5 13.5 H10.5 L9 22 L19.5 9.5 H13.5 Z" fill="#fff" /></Svg>
          </View>
          <Text style={{ color: C.text, fontSize: 13.5, fontWeight: '800', flex: 1 }} numberOfLines={1}>{title}</Text>
          {live ? (
            <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6, backgroundColor: C.okSoft, borderRadius: 999, paddingHorizontal: 8, paddingVertical: 3 }}>
              <View style={{ width: 7, height: 7, borderRadius: 4, backgroundColor: C.ok }} />
              <Text style={{ color: C.ok, fontSize: 11, fontWeight: '800' }}>Live</Text>
            </View>
          ) : (
            <Chip label={hasFailure ? 'Failed' : completed ? 'Done' : 'Needs review'} tint={hasFailure ? 'bad' : completed ? 'ok' : 'warn'} />
          )}
          <Icon name="chevron" size={15} color={C.faint} width={2.4} style={{ transform: open ? [{ rotate: '90deg' }] : undefined }} />
        </View>
        {!!open && !!shownList.length && (
          <View style={{ marginTop: 10, gap: 7 }}>
            {shownList.map((s, i) => <ExecRow key={String(s.label) + i} label={s.label} state={s.state} />)}
          </View>
        )}
        {typeof progress === 'number' && progress >= 0 && (
          <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 10 }}>
            <View style={{ flex: 1, height: 5, borderRadius: 3, backgroundColor: C.panel }}>
              <View style={{ width: Math.max(4, Math.min(100, progress)) + '%', height: 5, borderRadius: 3, backgroundColor: C.primary }} />
            </View>
            <Text style={{ color: C.primary, fontSize: 11.5, fontWeight: '800' }}>{Math.round(progress)}%</Text>
          </View>
        )}
        {!!note && <Text style={{ color: C.muted, fontSize: 11.5, marginTop: 9 }} numberOfLines={3}>{note}</Text>}
      </Pressable>
    </Card>
  );
}
function StepGlyph({ state }) {
  if (state === 'done') return (
    <View style={{ width: 17, height: 17, borderRadius: 9, backgroundColor: C.ok, alignItems: 'center', justifyContent: 'center' }}>
      <Svg width={10} height={10} viewBox="0 0 24 24"><Path d="M5 12.5 L9.5 17 L18 7.5" stroke="#fff" strokeWidth={3.2} fill="none" strokeLinecap="round" strokeLinejoin="round" /></Svg>
    </View>);
  if (state === 'run') return (
    <View style={{ width: 17, height: 17, borderRadius: 9, borderWidth: 2.2, borderColor: C.line, borderTopColor: C.primary }} />);
  return <View style={{ width: 17, height: 17, borderRadius: 9, borderWidth: 2, borderColor: C.line }} />;
}
function ExecRow({ label, state }) {
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 9 }}>
      <StepGlyph state={state} />
      <Text style={{ flex: 1, color: state === 'done' ? C.muted : C.text, fontSize: 12.5, fontWeight: state === 'done' ? '500' : '700' }} numberOfLines={1}>{label}</Text>
    </View>
  );
}

// ------------------------------------------------------- approval card
export function ApprovalBar({ title, summary, bullets = [], warning, onApprove, onReject, onReview, style }) {
  return (
    <View style={[cardBox, { padding: 13, borderWidth: 0, backgroundColor: '#F2F6FF', ...shadow }, style]}>
      <View style={{ flexDirection: 'row', gap: 9 }}>
        <View style={{ width: 24, height: 24, borderRadius: 12, backgroundColor: C.primarySoft, alignItems: 'center', justifyContent: 'center', marginTop: 1 }}>
          <Icon name="info" size={16} color={C.primary} width={2.4} />
        </View>
        <View style={{ flex: 1 }}>
          <View style={{ flexDirection: 'row', alignItems: 'flex-end', justifyContent: 'space-between' }}>
            <Text style={{ color: C.text, fontSize: 13.5, fontWeight: '800' }}>{title || 'Approval requested'}</Text>
          </View>
          {!!bullets.length && (
            <View style={{ marginTop: 8, backgroundColor: '#fff', borderRadius: 12, borderWidth: 1, borderColor: C.line, padding: 10, gap: 4 }}>
              <Text style={{ color: C.text, fontSize: 11.5, fontWeight: '800', marginBottom: 2 }}>{summary || 'Preview of action'}</Text>
              {bullets.map((b, i) => (
                <Text key={i} style={{ color: C.muted, fontSize: 12 }}>• {b}</Text>
              ))}
            </View>
          )}
          {!bullets.length && !!summary && <Text style={{ color: C.muted, fontSize: 12, marginTop: 4 }}>{summary}</Text>}
          {warning && (
            <View style={{ flexDirection: 'row', gap: 6, alignItems: 'flex-start', marginTop: 8, backgroundColor: '#FFF6E6', borderRadius: 10, paddingHorizontal: 9, paddingVertical: 7 }}>
              <Icon name="info" size={13} color={C.warn} width={2.4} style={{ marginTop: 0.5 }} />
              <Text style={{ color: '#9A6A16', fontSize: 11.5, fontWeight: '600', flex: 1 }}>{warning}</Text>
            </View>
          )}
          <View style={{ flexDirection: 'row', gap: 8, marginTop: 11 }}>
            {typeof onReject === 'function' && <Btn small label="Reject" kind="danger" onPress={onReject} style={{ paddingHorizontal: 18 }} />}
            {typeof onReview === 'function' && <Btn small label="Review" kind="outline" onPress={onReview} />}
            {typeof onApprove === 'function' && <Btn small label="Approve" onPress={onApprove} style={{ flex: 1 }} />}
          </View>
        </View>
      </View>
    </View>
  );
}

// ------------------------------------------------------- navigation
// Grouped destinations (same keys as the routing switch in App.js).
const NAV_GROUPS = [
  { title: 'Workspace', items: [['home', 'Home'], ['bots', 'Bots'], ['inbox', 'Inbox'], ['timeline', 'Tasks'], ['actionlog', 'Activity'], ['goals', 'Goals'], ['search', 'Global Search']] },
  { title: 'Agents & Automations', items: [['skills', 'Skills'], ['routines', 'Routines'], ['workflow', 'Workflow Builder'], ['swarm', 'Agent Swarms']] },
  { title: 'Knowledge & Insights', items: [['memory', 'Memory & Knowledge'], ['library', 'Library'], ['spaces', 'Spaces'], ['analytics', 'Analytics'], ['usage', 'Usage & Budgets'], ['audit', 'Activity & Audit Logs']] },
  { title: 'Connectors', items: [['plugins', 'Apps, Plugins & MCP'], ['marketplace', 'Agent Templates'], ['providers', 'Models & Providers'], ['webhooks', 'Webhooks']] },
  { title: 'Tools & Platform', items: [['computer', 'Computer'], ['files', 'Files'], ['wallet', 'Wallet'], ['finance', 'Finance'], ['server', 'Server'], ['homeproxy', 'Home connection'], ['controlCenter', 'Control Centre'], ['control', 'Device Control'], ['notifications', 'Notifications']] },
  { title: 'Account', items: [['account', 'Account & Security'], ['apiKeys', 'API Keys'], ['set', 'Settings']] },
];

const NAV_ICON = {
  chat: 'chat', home: 'home', bots: 'bots', inbox: 'inbox', computer: 'computer',
  control: 'sliders', skills: 'skills', routines: 'routines', workflow: 'workflow',
  swarm: 'swarm', memory: 'memory', usage: 'usage', analytics: 'analytics',
  webhooks: 'webhooks', marketplace: 'marketplace', plugins: 'plugins', set: 'gear',
  goals: 'tasks', spaces: 'workflow', actionlog: 'routines', files: 'computer', search: 'search', audit: 'usage',
  notifications: 'inbox', providers: 'bots', controlCenter: 'sliders', library: 'file', wallet: 'chart', finance: 'chart', server: 'computer', homeproxy: 'home',
  timeline: 'tasks', account: 'gear', apiKeys: 'usage',
};

export function NavDrawer({ open, onClose, screen, onGo, badge = 0, account = 'Profile', email = '', bottomInset = 0 }) {
  const initials = (String(account || 'U').trim()[0] || 'U').toUpperCase();
  const [expanded, setExpanded] = useState('Workspace');
  useEffect(() => {
    if (!open) return;
    const group = NAV_GROUPS.find((g) => g.items.some(([key]) => key === screen));
    if (group) setExpanded(group.title);
  }, [open, screen]);
  return (
    <Modal transparent visible={open} animationType="fade" statusBarTranslucent onRequestClose={onClose}>
      <View style={{ flex: 1, flexDirection: 'row' }}>
        <Pressable style={{ flex: 1, backgroundColor: '#0F172A55' }} onPress={onClose} />
        <Pressable onPress={() => { }} style={{ width: Math.min(340, Dimensions.get('window').width * 0.86), backgroundColor: '#FFFFFF', borderTopRightRadius: 0 }}>
          <View style={{ paddingTop: 18 + 26, paddingHorizontal: 14, paddingBottom: 8, borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: C.line }}>
            <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
              <View style={{ width: 42, height: 42, borderRadius: 21, backgroundColor: C.primary, alignItems: 'center', justifyContent: 'center' }}>
                <Text style={{ color: '#fff', fontWeight: '800', fontSize: 17 }}>{initials}</Text>
              </View>
              <View style={{ flex: 1, minWidth: 0 }}>
                <Text style={{ color: C.text, fontWeight: '800', fontSize: 15 }} numberOfLines={1}>{account}</Text>
                {!!email && <Text style={{ color: C.muted, fontSize: 11.5 }} numberOfLines={1}>{email}</Text>}
              </View>
            </View>
          </View>
          <ScrollView style={{ flex: 1 }} contentContainerStyle={{ paddingVertical: 8, paddingBottom: 20 + bottomInset }} showsVerticalScrollIndicator={false}>
            {NAV_GROUPS.map((group) => (
              <View key={group.title}>
                <Pressable onPress={() => setExpanded((v) => v === group.title ? '' : group.title)} accessibilityRole="button" accessibilityState={{ expanded: expanded === group.title }} style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', paddingHorizontal: 18, paddingVertical: 9, marginTop: 5 }}>
                  <Text style={{ color: C.faint, fontSize: 10.5, fontWeight: '800', letterSpacing: 0.8 }}>{group.title.toUpperCase()}</Text>
                  <Icon name="chevron" size={13} color={C.faint} width={2.4} style={{ transform: expanded === group.title ? [{ rotate: '90deg' }] : undefined }} />
                </Pressable>
                {expanded === group.title && group.items.map(([k, label]) => {
                  const on = screen === k;
                  return (
                    <Pressable key={k} onPress={() => onGo(k)}
                      style={({ pressed }) => [{
                        flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 16, paddingVertical: 10,
                        borderRadius: 12, marginHorizontal: 8, backgroundColor: on ? C.primarySoft : (pressed ? C.panel : 'transparent'),
                      }]}>
                      <Icon name={NAV_ICON[k] || 'home'} size={19} color={on ? C.primary : '#43506A'} width={2} />
                      <Text style={{ flex: 1, color: on ? C.primary : C.text, fontSize: 14, fontWeight: on ? '800' : '600' }}>{label}</Text>
                      {k === 'inbox' && badge > 0 ? (
                        <View style={{ backgroundColor: C.bad, borderRadius: 9, minWidth: 18, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 5, paddingVertical: 2 }}>
                          <Text style={{ color: '#fff', fontSize: 10.5, fontWeight: '800' }}>{badge > 99 ? '99+' : badge}</Text>
                        </View>
                      ) : null}
                    </Pressable>
                  );
                })}
              </View>
            ))}
          </ScrollView>
          <Pressable onPress={() => onGo('signout')} style={({ pressed }) => [{
            flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 16, paddingVertical: 12,
            borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: C.line, opacity: pressed ? 0.8 : 1,
          }]}>
            <Icon name="signout" size={19} color={C.bad} width={2} />
            <Text style={{ color: C.bad, fontSize: 14, fontWeight: '700' }}>Sign out</Text>
          </Pressable>
        </Pressable>
      </View>
    </Modal>
  );
}

export function BottomBar({ screen, onGo, badge = 0, onMore, bottomInset = 0, hidden, compact = false }) {
  if (hidden) return null;
  const items = [
    { key: 'home', icon: 'home', label: 'Home' },
    { key: 'chat', icon: 'message', label: 'Chat' },
    { key: 'work', icon: 'tasks', label: 'Work' },
    { key: 'plugins', icon: 'plugins', label: 'Connect' },
  ];
  const activeKeys = ['home', 'bots', 'inbox', 'computer', 'skills', 'routines', 'workflow', 'swarm', 'memory', 'usage', 'analytics', 'webhooks', 'marketplace', 'plugins', 'set', 'control', 'timeline', 'goals', 'files', 'search', 'audit', 'actionlog', 'notifications', 'providers', 'controlCenter', 'homeproxy'];
  return (
    <View style={{
      flexDirection: 'row', backgroundColor: '#FFFFFF', borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: C.line,
      paddingBottom: Math.max(compact ? 6 : 10, bottomInset), paddingTop: compact ? 5 : 8,
    }}>
      {items.map((it) => {
        const on = screen === it.key;
        return (
          <Pressable key={it.key} onPress={() => onGo(it.key)} style={{ flex: 1, alignItems: 'center', gap: 3 }}>
            <Icon name={it.icon} size={22} color={on ? C.primary : '#68738B'} width={on ? 2.4 : 2} />
            <View style={{ flexDirection: 'row', alignItems: 'center', gap: 3 }}>
            {!compact && <Text style={{ color: on ? C.primary : '#68738B', fontSize: 10.5, fontWeight: on ? '800' : '600' }}>{it.label}</Text>}
              {it.badge && badge > 0 ? <View style={{ width: 7, height: 7, borderRadius: 4, backgroundColor: C.bad }} /> : null}
            </View>
          </Pressable>
        );
      })}
      <Pressable onPress={onMore} style={{ flex: 1, alignItems: 'center', gap: 3 }}>
        <View style={{ width: 22, height: 22, alignItems: 'center', justifyContent: 'center' }}>
          <View style={{ flexDirection: 'row', gap: 3 }}>
              <View style={{ width: 3.4, height: 3.4, borderRadius: 2, backgroundColor: activeKeys.includes(screen) && !['home', 'bots', 'chat', 'work', 'plugins'].includes(screen) ? C.primary : '#68738B' }} />
            <View style={{ width: 3.4, height: 3.4, borderRadius: 2, backgroundColor: '#68738B' }} />
            <View style={{ width: 3.4, height: 3.4, borderRadius: 2, backgroundColor: '#68738B' }} />
          </View>
        </View>
        {!compact && <Text style={{ color: '#68738B', fontSize: 10.5, fontWeight: '600' }}>More</Text>}
      </Pressable>
    </View>
  );
}

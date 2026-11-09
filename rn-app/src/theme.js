// ZerotheBot design system tokens (2026 refresh).
// Canvas: off-white. Cards: white, hairline border, restrained shadow.
// Primary: confident blue. Accent colors reserved for status, never decoration.
export const C = {
  // canvas & surfaces
  bg: '#F6F7FB',          // app canvas (off-white)
  panel: '#EFF2F8',       // filled inputs, pressed rows
  panel2: '#E9EDF5',      // slightly deeper filled surface
  soft: '#EFF2F8',        // legacy alias
  card: '#FFFFFF',        // card surface
  line: '#E5E9F2',        // hairline borders
  // text
  text: '#0F172A',        // primary ink (near-black slate)
  muted: '#6B7280',       // secondary ink
  faint: '#9AA3B2',       // tertiary ink (timestamps)
  // brand / actions
  solid: '#2563EB',       // primary: blue (was black pill)
  onSolid: '#FFFFFF',
  primary: '#2563EB',
  primarySoft: '#EAF0FE',
  primaryBorder: '#C9D8FB',
  // status
  ok: '#16A34A', okSoft: '#E8F7EE',
  warn: '#D97706', warnSoft: '#FDF3E4',
  bad: '#E5484D', badSoft: '#FDECEC',
  idle: '#94A3B8', idleSoft: '#EEF1F6',
  workBg: '#EAF0FE', work: '#2563EB',
  // pastel tile tints (dashboard)
  violetSoft: '#F1EDFC', violet: '#7C5CFC',
  greenSoft: '#E8F7EE',  greenT: '#16A34A',
  orangeSoft: '#FDF3E4', orangeT: '#D97706',
  // shape & elevation
  radiusS: 12, radius: 14, radiusL: 18, radiusXL: 22,
};

export const baseApp = {
  flex: 1, backgroundColor: C.bg,
};

// Typography scale (mobile-first, bold headers)
export const h1 = { color: C.text, fontSize: 24, fontWeight: '800', letterSpacing: -0.4 };
export const h2 = { color: C.text, fontSize: 17, fontWeight: '800', letterSpacing: -0.2 };
export const muted = { color: C.muted, fontSize: 13 };

// Shared elevation — subtle, never heavy
export const shadow = {
  shadowColor: '#0F172A', shadowOpacity: 0.05, shadowRadius: 10,
  shadowOffset: { width: 0, height: 4 }, elevation: 2,
};
export const cardBox = {
  backgroundColor: C.card, borderWidth: 1, borderColor: C.line,
  borderRadius: C.radiusL, ...shadow,
};

export function col(el) { return el && el.color ? el.color : C.muted; }   // status -> color helper
export function statusColor(s) {
  return (s === 'ok' || s === 'running') ? C.ok : (s === 'error') ? C.bad : C.warn;
}

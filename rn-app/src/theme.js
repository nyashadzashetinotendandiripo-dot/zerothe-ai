// ZerotheBot design system tokens.
// Deliberate, product-grade: neutral canvas, hairline borders, one accent,
// restrained radius/elevation. (Ref: Linear UI redesign principles; Hobday
// visual design rules ? near-black/neutral surfaces, consistent scale,
// high contrast only for important elements, no decorative color.)
export const C = {
  // canvas & surfaces
  bg: '#F7F8FA',          // neutral app canvas
  panel: '#F2F4F7',       // filled inputs, pressed rows (neutral, not blue-tinted)
  panel2: '#ECEEF2',      // slightly deeper filled surface
  soft: '#F2F4F7',        // legacy alias
  card: '#FFFFFF',        // card surface
  line: '#E6E8EC',        // hairline borders
  // text
  text: '#111827',        // primary ink (near-black)
  muted: '#6B7280',       // secondary ink
  faint: '#9CA3AF',       // tertiary ink (timestamps)
  // brand / actions (single accent)
  solid: '#2563EB',
  onSolid: '#FFFFFF',
  primary: '#2563EB',
  primarySoft: '#EDF2FE',
  primaryBorder: '#D7E3FC',
  // status
  ok: '#16A34A', okSoft: '#ECF7F0',
  warn: '#B45309', warnSoft: '#FBF4E6',
  bad: '#DC2626', badSoft: '#FBECEC',
  idle: '#8A94A3', idleSoft: '#F1F3F6',
  workBg: '#EDF2FE', work: '#2563EB',
  // muted tints (used sparingly)
  violetSoft: '#F3F1F8', violet: '#6D5BD0',
  greenSoft: '#ECF7F0',  greenT: '#16A34A',
  orangeSoft: '#FBF4E6', orangeT: '#B45309',
  // shape & elevation (tighter, less "bubbly")
  radiusS: 8, radius: 10, radiusL: 12, radiusXL: 16,
};

export const baseApp = {
  flex: 1, backgroundColor: C.bg,
};

// Typography scale (clear hierarchy, restrained weight use)
export const h1 = { color: C.text, fontSize: 22, fontWeight: '700', letterSpacing: -0.3 };
export const h2 = { color: C.text, fontSize: 16, fontWeight: '700', letterSpacing: -0.1 };
export const muted = { color: C.muted, fontSize: 13, lineHeight: 18 };

// Shared elevation ? subtle, never heavy
export const shadow = {
  shadowColor: '#111827', shadowOpacity: 0.04, shadowRadius: 8,
  shadowOffset: { width: 0, height: 2 }, elevation: 1,
};
export const cardBox = {
  backgroundColor: C.card, borderWidth: 1, borderColor: C.line,
  borderRadius: C.radiusL, ...shadow,
};

export function col(el) { return el && el.color ? el.color : C.muted; }   // status -> color helper
export function statusColor(s) {
  return (s === 'ok' || s === 'running') ? C.ok : (s === 'error') ? C.bad : C.warn;
}

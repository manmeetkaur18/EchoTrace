export const THEME_STORAGE_KEY = 'echotrace_theme';
export const LAYOUT_STORAGE_KEY = 'echotrace_workspace_layout';
export const AUTO_FOLLOW_STORAGE_KEY = 'echotrace_transcript_autofollow';

export const VALID_THEMES = ['dark', 'light', 'system'];
export const VALID_LAYOUTS = ['side-by-side', 'focus-video', 'transcript-focus'];

export function getThemePreference() {
  try {
    const val = localStorage.getItem(THEME_STORAGE_KEY);
    if (VALID_THEMES.includes(val)) return val;
  } catch (_) {}
  return 'dark';
}

export function resolveEffectiveTheme(pref = getThemePreference()) {
  if (pref === 'light' || pref === 'dark') return pref;
  if (typeof window !== 'undefined' && window.matchMedia) {
    return window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
  }
  return 'dark';
}

export function applyThemePreference(pref = getThemePreference()) {
  if (typeof document === 'undefined') return;
  const effective = resolveEffectiveTheme(pref);
  document.documentElement.setAttribute('data-theme', effective);
  document.documentElement.style.colorScheme = effective;
}

export function setThemePreference(pref) {
  const clean = VALID_THEMES.includes(pref) ? pref : 'dark';
  try {
    localStorage.setItem(THEME_STORAGE_KEY, clean);
  } catch (_) {}
  applyThemePreference(clean);
  return clean;
}

export function subscribeSystemThemeChange(callback) {
  if (typeof window === 'undefined' || !window.matchMedia) return () => {};
  const mq = window.matchMedia('(prefers-color-scheme: light)');
  const handler = () => {
    if (getThemePreference() === 'system') {
      applyThemePreference('system');
      callback?.(resolveEffectiveTheme('system'));
    }
  };
  mq.addEventListener?.('change', handler);
  return () => mq.removeEventListener?.('change', handler);
}

export function getWorkspaceLayoutPreference() {
  try {
    const val = localStorage.getItem(LAYOUT_STORAGE_KEY);
    if (VALID_LAYOUTS.includes(val)) return val;
  } catch (_) {}
  return 'side-by-side';
}

export function setWorkspaceLayoutPreference(layout) {
  const clean = VALID_LAYOUTS.includes(layout) ? layout : 'side-by-side';
  try {
    localStorage.setItem(LAYOUT_STORAGE_KEY, clean);
  } catch (_) {}
  return clean;
}

export function getTranscriptAutoFollowPreference() {
  try {
    const val = localStorage.getItem(AUTO_FOLLOW_STORAGE_KEY);
    if (val === 'false') return false;
  } catch (_) {}
  return true;
}

export function setTranscriptAutoFollowPreference(enabled) {
  const clean = Boolean(enabled);
  try {
    localStorage.setItem(AUTO_FOLLOW_STORAGE_KEY, clean ? 'true' : 'false');
  } catch (_) {}
  return clean;
}

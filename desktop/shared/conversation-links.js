// Resolve paths on the terminal's machine. Never substitute the desktop's cwd.
export function checkoutPath(raw, root, cwd = root) {
  if (typeof raw !== 'string' || !root?.startsWith('/') || !cwd?.startsWith('/')) return null;
  if (!raw || /[\x00-\x1f\\]/.test(raw) || raw.startsWith('//') || raw.startsWith('~') || /^[a-z][a-z0-9+.-]*:/i.test(raw)) return null;
  const parts = [];
  for (const part of (raw.startsWith('/') ? raw : cwd + '/' + raw).split('/')) {
    if (part === '.git') return null;
    if (part === '..') { if (!parts.length) return null; parts.pop(); }
    else if (part && part !== '.') parts.push(part);
  }
  const absolute = '/' + parts.join('/'), prefix = root.replace(/\/+$/, '') + '/';
  return absolute.startsWith(prefix) ? absolute.slice(prefix.length) || null : null;
}
export function terminalPath(link, root, cwd) {
  if (link.kind !== 'file') return null;
  if (link.path) return checkoutPath(link.path, root, cwd);
  let raw = link.raw;
  if (/^file:/i.test(raw)) {
    const m = /^file:\/\/(?:localhost)?(\/[^?#]*)$/i.exec(raw);
    if (!m) return null;
    try { raw = decodeURIComponent(m[1]); } catch { return null; }
  } else if (link.line) {
    raw = raw.replace(/(?:#L\d+(?:-L?\d+)?|:\d+(?::\d+|-\d+)?)$/, '');
  }
  return checkoutPath(raw, root, cwd);
}
export function documentLink(url, root, path) {
  if (/^https?:\/\/[^/\s]+/i.test(url) && !/[\x00-\x20\\]/.test(url)) return {url};
  if (!url || url.startsWith('#')) return {};
  if (/^file:/i.test(url)) return {path:terminalPath({kind:'file',raw:url},root,root)};
  try { return {path:checkoutPath(decodeURIComponent(url.split('#')[0]),root,root+'/'+path.split('/').slice(0,-1).join('/'))}; }
  catch { return {}; }
}
export const picturePath = path => /\.(png|jpe?g|gif|webp|heic|heif|tiff?|bmp)$/i.test(path || '');

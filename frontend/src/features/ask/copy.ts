/**
 * copy.ts — put text on the clipboard. The modern clipboard API needs a
 * secure page; the app is served over https on the tailnet, but a plain-http
 * dev server isn't, so the old select-and-copy trick is kept as a fallback.
 * Returns whether it worked.
 */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement('textarea');
    area.value = text;
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand('copy');
    area.remove();
    return ok;
  }
}

/**
 * Copying text to the clipboard, and knowing whether it worked.
 *
 * Browsers offer the asynchronous clipboard only on secure pages (https, or localhost), and may
 * refuse it there too: without permission, or when the document does not have focus. Either way
 * the caller learns of it, so an interface never claims a copy that did not happen.
 */

/** The part of the browser's clipboard a copy needs. */
export interface ClipboardWriter {
  writeText(text: string): Promise<void>;
}

/** The browser's clipboard, or undefined where the page is not offered one. */
export function browserClipboard(): ClipboardWriter | undefined {
  return typeof navigator === "undefined" ? undefined : navigator.clipboard;
}

/**
 * Copy `text`, and say whether it was copied: false when there is no clipboard or it refused.
 * @param clipboard where to copy to; the browser's by default, replaceable in tests.
 */
export async function copyText(
  text: string,
  clipboard: ClipboardWriter | undefined = browserClipboard(),
): Promise<boolean> {
  if (!clipboard) return false;
  try {
    await clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

<!--
  @component
  A button that copies a text to the clipboard. It says "copied" only while the text it was given
  is the one it copied, so a button whose text changes (another account, a new link) never
  claims a copy of something else; when nothing could be copied it says so in a status message
  beside it rather than claiming success. Styled through the class it is given and
  `copy-status`; the words and icons are the application's.
-->
<script lang="ts">
  import { browserClipboard, copyText, type ClipboardWriter } from "../../clipboard.js";
  import type { CopyButtonLabels, CopyIcon } from "./types.js";

  interface Props {
    /** What is copied. */
    text: string;
    labels: CopyButtonLabels;
    /** The button's name for a screen reader before copying, when its text alone would not say
     * what is copied, such as "Copy the IBAN"; the visible text otherwise. */
    label?: string;
    /** Show only the icon; `label` (or `labels.copy`) then names the button. */
    iconOnly?: boolean;
    icon?: CopyIcon;
    /** The icon once copied; `icon` stays when none is given. */
    copiedIcon?: CopyIcon;
    /** The button's classes, such as "link" or "secondary". */
    class?: string;
    /** Where to copy to; the browser's clipboard by default, replaceable in tests. */
    clipboard?: ClipboardWriter;
  }

  let {
    text,
    labels,
    label,
    iconOnly = false,
    icon,
    copiedIcon,
    class: className = "",
    clipboard = browserClipboard(),
  }: Props = $props();

  /** The text last copied; the button shows "copied" only while it is still `text`. */
  let copiedText = $state<string | null>(null);
  let failed = $state(false);
  const copied = $derived(copiedText === text);
  const Shown = $derived(copied && copiedIcon ? copiedIcon : icon);

  async function copy(): Promise<void> {
    const value = text;
    const done = await copyText(value, clipboard);
    copiedText = done ? value : null;
    failed = !done;
  }
</script>

<button
  type="button"
  class={className}
  aria-label={copied ? labels.copied : (label ?? (iconOnly ? labels.copy : undefined))}
  data-copied={copied ? "" : undefined}
  onclick={copy}
>
  {#if Shown}<Shown aria-hidden="true" />{/if}{#if !iconOnly}{copied ? labels.copied : labels.copy}{/if}
</button>
<small class="copy-status" role="status">{#if failed && !copied}{labels.failed}{/if}</small>

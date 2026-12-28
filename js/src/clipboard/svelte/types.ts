import type { Component } from "svelte";

/** The words a copy button shows, in the application's language. */
export interface CopyButtonLabels {
  /** The button's text before copying, such as "Copy". */
  copy: string;
  /** Its text, and its name for a screen reader, once the text on it is copied. */
  copied: string;
  /** Said beside it when nothing could be copied, such as "Could not copy. Select it yourself." */
  failed: string;
}

/** An icon component, such as one of `@lucide/svelte`'s, drawn in the colour of its text. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type CopyIcon = Component<any>;

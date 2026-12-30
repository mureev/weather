import { flushSync, mount, unmount } from 'svelte';
import type { Component } from 'svelte';

export function element(id: string): HTMLElement {
  const node = document.getElementById(id);
  if (!node) throw new Error(`Weather shell is missing #${id}`);
  return node;
}

export function cssVar(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

const mounted = new WeakMap<HTMLElement, Record<string, unknown>>();

export function clearView(target: HTMLElement) {
  const previous = mounted.get(target);
  if (previous) {
    void unmount(previous);
    mounted.delete(target);
  }
  target.replaceChildren();
}

export function show<Props extends Record<string, unknown>>(
  target: HTMLElement,
  component: Component<Props>,
  props: Props
) {
  clearView(target);
  mounted.set(target, mount(component, { target, props }));
  // The native sheet and chart controllers read the replacement immediately
  // to restore focus and scroll geometry before the next paint.
  flushSync();
}

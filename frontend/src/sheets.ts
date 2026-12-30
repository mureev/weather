import { forecastPosition, observeHours, restoreForecastPosition } from './chart-dom';
import { clearView, cssVar, element as $ } from './dom';
import { t } from './locale';

/* ---- the navigation stack --------------------------------------------------
 *
 * Day detail, city selection and installation share the same history-backed
 * sheet, focus trap, and native vertical drag.
 *
 * It is built on `history.pushState`, which is the whole point rather than an
 * implementation detail. In a standalone iOS PWA the edge-swipe-back gesture
 * is wired to browser history, so pushing a history entry is what makes the
 * screen dismissable by the system gesture -- and the OS animates that itself.
 *
 * Which is why nothing here acts on a *horizontal* touch: a hand-written
 * swipe runs *in addition to* the system gesture, and the app navigates back
 * twice. The sheet's vertical drag below collides with nothing (invariant 13).
 *
 * Depth is deliberately one. Neither screen leads anywhere else, and a stack
 * that can only ever hold one thing should say so rather than carry the
 * bookkeeping for a case that does not exist.
 */
export type ScreenName = 'place' | 'day' | 'install' | 'units';
export interface ScreenSpec {
  title: string;
  sub?: string;
  positionKey?: string;
  draw(target: HTMLElement): void;
}
type ScreenRenderer = (name: ScreenName, arg?: string) => ScreenSpec | null;
let describeScreen: ScreenRenderer = () => null;
let beforeClose: (name: ScreenName) => void = () => {};

export let current: { name: ScreenName; arg?: string } | null = null;
let sheetOpener: HTMLElement | null = null;

function pushMs() {
  // Read back from CSS rather than restated -- the same rule as --hour-w, and
  // for the same reason. CSS may spell a duration either way round, so both
  // are handled here rather than assumed at the other end.
  const raw = cssVar('--push-ms');
  const n = parseFloat(raw) || 0;
  return raw.endsWith('ms') ? n : raw.endsWith('s') ? n * 1000 : n;
}

/* ---- the sheet ------------------------------------------------------------
 *
 * A resizable bottom sheet with two detents, modelled on iOS's own
 * `UISheetPresentationController`. The CSS half is documented at `.screen`;
 * this is the half a stylesheet cannot do.
 *
 * Three behaviours are what separate a sheet that feels real from a panel that
 * animates, and all three are here:
 *
 *   - **The dimming tracks the drag.** Not "dim on open, undim on close" --
 *     the scrim's opacity is a function of where the sheet currently is, so
 *     the page behind brightens under your finger. Most of the illusion that
 *     you are moving an object lives in that one coupling.
 *   - **A flick is not a drag.** Past ~0.5 px/ms the sheet goes one detent the
 *     way you threw it regardless of where you let go; below that, it snaps to
 *     whichever detent is nearest. Position-only sheets feel sticky and
 *     velocity-only ones feel twitchy.
 *   - **The drag defers to the scroll.** At the large detent a drag may only
 *     begin at the top of the content, and a gesture that turns out to be
 *     horizontal is handed back -- the hourly curve inside the sheet scrolls
 *     sideways and must keep doing so.
 *
 * On invariant 13, deliberately: it forbids hand-rolling the *horizontal*
 * swipe, because iOS runs its own edge-swipe-back in a standalone PWA and a
 * second implementation makes the app navigate back twice. A vertical drag
 * does not collide with it. Dismissal still goes through `history.back()`, so
 * there remains exactly one way out and the system gesture still works.
 */
type Detent = 'large' | 'mid' | 'closed';
const DETENTS: readonly Detent[] = ['large', 'mid', 'closed'];
const FLICK = 0.5; // px/ms; above this, direction beats position
let detent: Detent = 'mid';
let sheetY = 0;
let drag: { x0: number; y0: number; base: number; last: number; lastT: number; v: number; moved: boolean } | null =
  null;

/** The sheet's own height. `offsetHeight`, not the rect: the rect is measured
 *  after the transform, and every detent is expressed against the untransformed
 *  box. Reading the wrong one makes the detents drift as the sheet moves. */
function sheetH() {
  return $('screen').offsetHeight || 1;
}

function detentY(name: Detent) {
  if (name === 'large') return 0;
  if (name === 'closed') return sheetH();
  // Read back from CSS rather than restated -- `--sheet-mid` is the one place
  // the medium detent is written down. Same rule as `--hour-w` and
  // `--push-ms`, and the same test covers it.
  return (sheetH() * (parseFloat(cssVar('--sheet-mid')) || 38)) / 100;
}

function setSheet(y: number) {
  const h = sheetH();
  sheetY = Math.max(0, Math.min(y, h));
  $('screen').style.transform = `translateY(${sheetY}px)`;
  const shown = 1 - sheetY / h;
  // .62 at the large detent is about as dark as iOS goes; the fade over the
  // bottom of the viewport comes in with the sheet so it never sits over a
  // fully lit forecast.
  const dim = (0.62 * shown).toFixed(3);
  $('scrim').style.opacity = dim;
  // The installed app's canvas darkens with it (§41).
  document.documentElement.style.setProperty('--scrim', dim);
  // Not `shown`. The fade has a job to do at *every* detent -- it is what stops
  // a card meeting the bottom of the view at a hard edge -- so it has to be
  // fully on by the time the sheet has arrived anywhere, not proportional to
  // how far up it went. It was proportional first, which left it at 62% at the
  // medium detent and put a measurable step back at the seam: (13,21,40)
  // against a canvas of (10,16,32). Ramped at twice the rate, it is complete
  // before the first detent and still fades out on the way to dismissed.
  $('sheetfade').style.opacity = Math.min(1, shown * 2).toFixed(3);
}

function goDetent(name: Detent) {
  // One way out, whichever gesture asked for it: the back button, the system
  // edge swipe, a tap on the scrim and a flick down all end up here, and here
  // it is always `history.back()`. Two dismissal paths is how a screen gets
  // left in the history stack.
  if (name === 'closed') {
    pop();
    return;
  }
  detent = name;
  $('screen').dataset.detent = name;
  $('sheet-grab').setAttribute('aria-expanded', String(name === 'large'));
  $('sheet-grab').setAttribute('aria-label', t(name === 'large' ? 'collapseSheet' : 'expandSheet'));
  setSheet(detentY(name));
}

function dragging(on: boolean) {
  for (const id of ['screen', 'scrim']) $(id).classList.toggle('dragging', on);
  // <html> too, for the installed app's canvas (§41).
  document.documentElement.classList.toggle('dragging', on);
}

function onDragStart(e: TouchEvent) {
  if (!current || e.touches.length !== 1) return;
  const body = $('screen-body');
  // At the medium detent nothing scrolls, so the whole surface is a handle. At
  // the large one a drag may only begin at the very top of the content --
  // otherwise the sheet moves when you meant to scroll the list, which is the
  // most annoying thing a hand-rolled sheet can do.
  const onBar = e.target instanceof Element && !!e.target.closest('.navbar');
  if (!onBar && detent !== 'mid' && body.scrollTop > 0) return;
  const t = e.touches[0];
  drag = { x0: t.clientX, y0: t.clientY, base: sheetY, last: t.clientY, lastT: e.timeStamp, v: 0, moved: false };
}

/** Does this gesture belong to the sheet, or to something inside it?
 *
 *  Pulled out and named because getting it wrong is silent: the sheet simply
 *  swallows a gesture and whatever should have moved does not, with no error
 *  anywhere. Both ways of getting it wrong have shipped.
 *
 *  `dx > |dy|` — sideways is the hourly strip's, which scrolls horizontally.
 *
 *  `dy < 0 && atTop` — **upward at the largest detent is the content's.** The
 *  sheet has nowhere further to go, so claiming the gesture clamps it to 0 and
 *  `preventDefault`s the native scroll: a full-height sheet whose content is
 *  taller than it is becomes completely unscrollable. Reported as "it sticks
 *  to the top and not all of the detail is visible". This is also what iOS
 *  does — at the largest detent a sheet scrolls rather than resizes.
 *
 *  The fixture build drives this decision directly as well as through the UI.
 */
function dragBelongsToSheet(dy: number, dx: number, atTop: boolean) {
  if (dx > Math.abs(dy)) return false;
  if (dy < 0 && atTop) return false;
  return true;
}

function onDragMove(e: TouchEvent) {
  if (!drag) return;
  const t = e.touches[0];
  const dy = t.clientY - drag.y0;
  if (!drag.moved) {
    const dx = Math.abs(t.clientX - drag.x0);
    if (Math.abs(dy) < 6 && dx < 6) return;
    if (!dragBelongsToSheet(dy, dx, drag.base <= 0)) {
      drag = null;
      return;
    }
    drag.moved = true;
    dragging(true);
  }
  if (e.cancelable) e.preventDefault();
  const dt = e.timeStamp - drag.lastT;
  if (dt > 0) drag.v = (t.clientY - drag.last) / dt; // px/ms, + is downward
  drag.last = t.clientY;
  drag.lastT = e.timeStamp;
  // No overscroll upwards: the sheet's bottom is the bottom of the viewport,
  // and lifting it above the large detent would open a gap onto the canvas.
  setSheet(Math.max(0, drag.base + dy));
}

function onDragEnd() {
  if (!drag) return;
  const d = drag;
  drag = null;
  dragging(false);
  if (!d.moved) return;
  let next;
  if (Math.abs(d.v) > FLICK) {
    const i = DETENTS.indexOf(detent) + (d.v > 0 ? 1 : -1);
    next = DETENTS[Math.max(0, Math.min(DETENTS.length - 1, i))];
  } else {
    next = DETENTS.reduce((best, n) => (Math.abs(detentY(n) - sheetY) < Math.abs(detentY(best) - sheetY) ? n : best));
  }
  goDetent(next);
}

/** Renders `name` into the screen. Returns false when it has nothing to show,
 *  so the caller can decline to push a history entry for a blank screen. */
function openScreen(name: ScreenName, arg?: string) {
  const spec = describeScreen(name, arg);
  if (!spec) return false;
  const already = current !== null;
  const body = $('screen-body');
  // Redrawing the *same* screen must not move it. `scrollTop` is kept rather
  // than zeroed, because this function also runs on every refresh and
  // on a source switch -- and a screen that jumps to the top while you are
  // reading it is worse than one showing a stale number. A different screen
  // starts at the top, as arriving somewhere new should.
  const same = current?.name === name && current.arg === arg;
  const at = same ? body.scrollTop : 0;
  const position = same && forecastPosition(body);
  current = { name, arg };
  $('screen').dataset.screen = name;
  const header = $('screen-title');
  header.textContent = spec.title;
  if (spec.sub) {
    const subtitle = document.createElement('small');
    subtitle.textContent = spec.sub;
    header.append(subtitle);
  }
  spec.draw(body);
  observeHours();
  body.scrollTop = at;
  restoreForecastPosition(body, position, spec.positionKey || name);
  if (already) return true;

  sheetOpener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  $('screen').setAttribute('aria-hidden', 'false');
  $('screen').inert = false;
  for (const id of ['screen', 'scrim', 'sheetfade']) $(id).classList.add('open');
  // Parked off-screen and reflowed *before* the detent is set. Without the
  // reflow the browser coalesces both writes into one style change and the
  // sheet simply appears at its detent, having travelled nowhere.
  dragging(true);
  setSheet(sheetH());
  void $('screen').offsetHeight;
  dragging(false);
  const guide = body.querySelector('.install-guide');
  const visibleAtMid = body.clientHeight - detentY('mid') - $('sheetfade').offsetHeight;
  const needsRoom = guide && guide.getBoundingClientRect().bottom - body.getBoundingClientRect().top > visibleAtMid;
  goDetent(name === 'place' || name === 'units' || needsRoom ? 'large' : 'mid');
  document.querySelector<HTMLElement>('.wrap')!.inert = true;
  // Pin the page underneath -- `overflow: hidden` on the root, which changes
  // no geometry and therefore costs no reflow. It used to switch <body> to
  // `position: fixed` and juggle the scroll offset by hand, which relayouts
  // the whole document in the same task that starts the sheet's transition.
  // See the `html.locked` rule for what that did to the animation.
  document.documentElement.classList.add('locked');
  $('screen-title').focus({ preventScroll: true });
  return true;
}

function closeScreen() {
  setSheet(sheetH());
  for (const id of ['screen', 'scrim', 'sheetfade']) $(id).classList.remove('open');
  $('screen').setAttribute('aria-hidden', 'true');
  $('screen').inert = true;
  if (current) beforeClose(current.name);
  document.querySelector<HTMLElement>('.wrap')!.inert = false;
  // Nothing to restore: the document never moved.
  document.documentElement.classList.remove('locked');
  const focus = sheetOpener?.isConnected
    ? sheetOpener
    : current?.name === 'day'
      ? document.querySelector(`#content [data-day="${CSS.escape(current.arg || '')}"]`) ||
        document.querySelector('#content .src.sel')
      : null;
  if (focus instanceof HTMLElement) focus.focus({ preventScroll: true });
  current = null;
  // Emptied only after it has finished sliding out, or the screen goes blank
  // in front of you for the length of the animation.
  setTimeout(() => {
    if (current) return;
    clearView($('screen-body'));
    observeHours();
  }, pushMs());
}

function push(name: ScreenName, arg?: string) {
  const stacking = current !== null;
  // Rendered before the history entry exists, so a screen with nothing to show
  // leaves no entry behind for the back gesture to land on.
  if (!openScreen(name, arg)) return;
  // Replace rather than stack when a screen is already up: depth stays one, so
  // the history is one entry deep whatever route got you here.
  if (stacking) history.replaceState({ yw: name, arg }, '');
  else history.pushState({ yw: name, arg }, '');
}

/** The in-app back control. Goes through history so it behaves identically to
 *  the system gesture -- one code path, one outcome. */
let dismissing = false;
function pop() {
  if (!current || dismissing) return;
  dismissing = true;
  history.back();
}

function handleDialogKeys(event: KeyboardEvent, dismiss: () => void) {
  if (event.key === 'Escape') {
    event.preventDefault();
    dismiss();
    return;
  }
  if (event.key !== 'Tab' || !(event.currentTarget instanceof HTMLElement)) return;
  const controls = [
    ...event.currentTarget.querySelectorAll<HTMLElement>(
      'button:enabled,input:enabled,select:enabled,a[href],summary,[tabindex="0"]'
    ),
  ].filter(element => element.getClientRects().length && !element.closest('[inert],[hidden]'));
  if (!controls.length) return;
  const index = controls.findIndex(control => control === document.activeElement);
  const next = event.shiftKey ? (index <= 0 ? controls.length - 1 : index - 1) : (index + 1) % controls.length;
  event.preventDefault();
  controls[next].focus();
}

window.addEventListener('popstate', e => {
  dismissing = false;
  const name = e.state?.yw;
  if (name !== 'place' && name !== 'day' && name !== 'install') {
    if (current) closeScreen();
    return;
  }
  const arg = typeof e.state.arg === 'string' ? e.state.arg : undefined;
  if (!current || current.name !== name || current.arg !== arg) openScreen(name, arg);
});

export function bindSheets(render: ScreenRenderer, onClose: (name: ScreenName) => void) {
  describeScreen = render;
  beforeClose = onClose;
  window.YW_DIAGNOSTICS = { handleDialogKeys };
  // A screen open at load time is a reload *while* it was open. The payload
  // has not arrived yet and the day it referred to may not exist any more, so
  // the entry is rewritten rather than restored -- reopening it would mean
  // guessing, and guessing here shows you a different day than the one you
  // left.
  if (history.state && history.state.yw) history.replaceState(null, '');

  $('btn-place').addEventListener('click', () => push('place'));
  $('close').addEventListener('click', pop);
  $('sheet-grab').addEventListener('click', () => goDetent(detent === 'mid' ? 'large' : 'mid'));
  $('screen').addEventListener(
    'wheel',
    e => {
      if (detent === 'mid' && e.deltaY > Math.abs(e.deltaX)) goDetent('large');
    },
    { passive: true }
  );
  // Tapping the dimmed page dismisses, the way iOS's dimming view does.
  $('scrim').addEventListener('click', pop);
  // Vertical only, and only while a sheet is up -- see the block above
  // `openScreen` for why this does not collide with the system's edge swipe.
  // Not passive: a drag that has claimed the gesture has to be able to stop
  // the page underneath from scrolling with it.
  $('screen').addEventListener('touchstart', onDragStart, { passive: true });
  $('screen').addEventListener('touchmove', onDragMove, { passive: false });
  $('screen').addEventListener('touchend', onDragEnd);
  $('screen').addEventListener('touchcancel', onDragEnd);
  // Rotating the phone changes the sheet's height, and every detent is a
  // fraction of it. Without this the sheet keeps yesterday's offset and sits
  // at no detent at all.
  $('screen').addEventListener('focusin', e => {
    if (!(e.target instanceof HTMLElement)) return;
    const body = $('screen-body');
    if (
      detent === 'mid' &&
      body.contains(e.target) &&
      (e.target.id === 'q' || body.scrollTop > 0 || e.target.getBoundingClientRect().bottom > innerHeight - 20)
    ) {
      goDetent('large');
    }
  });

  window.addEventListener('resize', () => {
    if (current) goDetent(detent);
  });
  $('screen').addEventListener('keydown', event => handleDialogKeys(event, pop));
}

export { dragging, dragBelongsToSheet, goDetent, openScreen, pop, push, pushMs, setSheet, sheetH };

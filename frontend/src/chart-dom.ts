export function forecastPosition(container: HTMLElement) {
  const focused = document.activeElement;
  const focus = focused instanceof HTMLElement && container.contains(focused) ? focused : null;
  const hours = container.querySelector('.hours');
  const left = hours?.scrollLeft || 0;
  const columns = hours?.querySelectorAll<HTMLElement>('.hour');
  const width = columns?.[0]?.getBoundingClientRect().width;
  const anchor = left > 1 && width ? columns?.[Math.ceil((left - 1) / width)]?.dataset : undefined;
  const source = container.querySelector<HTMLElement>('.src.sel')?.dataset.src;
  return { focus, left, key: container.dataset.forecastKey, anchor, source };
}

export function restoreForecastPosition(
  container: HTMLElement,
  position: ReturnType<typeof forecastPosition> | false,
  key: string
) {
  container.dataset.forecastKey = key;
  if (!position) return;
  const strip = container.querySelector<HTMLElement>('.hours');
  if (strip && position.key === key && position.left > 1) {
    const columns = Array.from(strip.querySelectorAll<HTMLElement>('.hour'));
    const anchor = position.anchor;
    // A bare clock label cannot distinguish today from tomorrow or the two
    // instances of a repeated hour. Keep an exact instant where possible.
    const index = anchor
      ? columns.findIndex(({ dataset }) => {
          if (anchor.at && dataset.at) return anchor.at === dataset.at;
          return !!anchor.time?.includes('T') && anchor.time.slice(0, 16) === dataset.time?.slice(0, 16);
        })
      : -1;
    if (index >= 0) strip.scrollLeft = index * columns[0].getBoundingClientRect().width;
    else if (position.source === container.querySelector<HTMLElement>('.src.sel')?.dataset.src) {
      strip.scrollLeft = position.left;
    }
    updateHourEdges(strip);
  }
  const focus = position.focus;
  if (!focus || focus.isConnected) return;
  const { src, day, hourStep } = focus.dataset;
  let target: HTMLElement | null = null;
  if (src)
    target =
      container.querySelector<HTMLElement>(`.src[data-src="${CSS.escape(src)}"]:enabled`) ||
      container.querySelector<HTMLElement>('.src.sel:enabled');
  if (day)
    target =
      container.querySelector<HTMLElement>(`[data-day="${CSS.escape(day)}"]`) ||
      container.querySelector<HTMLElement>('.src.sel:enabled');
  if (hourStep)
    target = container.querySelector<HTMLElement>(`[data-hour-step="${CSS.escape(hourStep)}"]:enabled`) || strip;
  if (focus.classList.contains('hours')) target = strip;
  target?.focus({ preventScroll: true });
}

function updateHourEdges(strip: HTMLElement) {
  const left = strip.scrollLeft;
  const right = left + strip.clientWidth;
  const grid = strip.firstElementChild;
  const width = grid?.querySelector('.hour')?.getBoundingClientRect().width;
  const back = strip.parentElement?.querySelector<HTMLButtonElement>('[data-hour-step="-1"]');
  const next = strip.parentElement?.querySelector<HTMLButtonElement>('[data-hour-step="1"]');
  if (!grid || !width || !back || !next) return;
  const first = Math.ceil((left - 1) / width);
  const last = Math.floor((right + 1) / width);
  for (const [i, hour] of grid.querySelectorAll('.hour').entries()) {
    hour.toggleAttribute('data-partial', i < first || i >= last);
  }
  for (const run of grid.querySelectorAll<HTMLElement>('.wet-run')) {
    const visible = Math.min(right, run.offsetLeft + run.offsetWidth) - Math.max(left, run.offsetLeft);
    run.toggleAttribute('data-mark', visible >= 26);
    run.style.setProperty('--lead', Math.max(0, left - run.offsetLeft) + 'px');
  }
  const focused = document.activeElement;
  back.disabled = left <= 1;
  next.disabled = strip.scrollWidth - right <= 1;
  if (focused === back && back.disabled && !next.disabled) next.focus({ preventScroll: true });
  if (focused === next && next.disabled && !back.disabled) back.focus({ preventScroll: true });
}

const hourObserver = new ResizeObserver(entries => {
  for (const { target: strip } of entries) {
    if (strip instanceof HTMLElement && strip.isConnected && strip.clientWidth) updateHourEdges(strip);
  }
});

export function observeHours() {
  hourObserver.disconnect();
  for (const strip of document.querySelectorAll('.hourly .hours')) {
    hourObserver.observe(strip);
  }
}

export function bindHourControls() {
  document.addEventListener(
    'scroll',
    event => {
      if (event.target instanceof HTMLElement && event.target.classList.contains('hours')) {
        updateHourEdges(event.target);
      }
    },
    { capture: true, passive: true }
  );
  document.addEventListener('click', event => {
    if (!(event.target instanceof Element)) return;
    const button = event.target.closest('[data-hour-step]');
    if (!(button instanceof HTMLButtonElement) || button.disabled) return;
    const strip = button.parentElement?.querySelector<HTMLElement>('.hours');
    const width = strip?.querySelector('.hour')?.getBoundingClientRect().width;
    if (!strip || !width) return;
    const delta = Number(button.dataset.hourStep) * Math.round(strip.clientWidth / width);
    const column = Math.round(strip.scrollLeft / width) + delta;
    strip.scrollLeft = column * width;
    updateHourEdges(strip);
  });
}

export function forecastPosition(container: HTMLElement) {
  const focused = document.activeElement;
  const focus = focused instanceof HTMLElement && container.contains(focused) ? focused : null;
  const hours = container.querySelector('.hours');
  return { focus, left: hours?.scrollLeft || 0, key: container.dataset.forecastKey };
}

export function restoreForecastPosition(container: HTMLElement, position: ReturnType<typeof forecastPosition> | false, key: string) {
  container.dataset.forecastKey = key;
  if (!position) return;
  const strip = container.querySelector<HTMLElement>('.hours');
  if (strip && position.key === key) strip.scrollLeft = position.left;
  const focus = position.focus;
  if (!focus || focus.isConnected) return;
  const { src, day, hourStep } = focus.dataset;
  let target: HTMLElement | null = null;
  if (src) target = container.querySelector<HTMLElement>(`.src[data-src="${CSS.escape(src)}"]:enabled`)
    || container.querySelector<HTMLElement>('.src.sel:enabled');
  if (day) target = container.querySelector<HTMLElement>(`[data-day="${CSS.escape(day)}"]`)
    || container.querySelector<HTMLElement>('.src.sel:enabled');
  if (hourStep) target = container.querySelector<HTMLElement>(`[data-hour-step="${CSS.escape(hourStep)}"]:enabled`) || strip;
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

const hourObserver = new ResizeObserver((entries) => {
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
  document.addEventListener('scroll', (event) => {
    if (event.target instanceof HTMLElement && event.target.classList.contains('hours')) {
      updateHourEdges(event.target);
    }
  }, { capture: true, passive: true });
  document.addEventListener('click', (event) => {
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

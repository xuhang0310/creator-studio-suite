export function spotlightMove(event) {
  const el = event.currentTarget;
  if (!el) return;
  const rect = el.getBoundingClientRect();
  el.style.setProperty("--lx", `${event.clientX - rect.left}px`);
  el.style.setProperty("--ly", `${event.clientY - rect.top}px`);
  el.style.setProperty("--lit", "1");
}

export function spotlightLeave(event) {
  const el = event.currentTarget;
  if (!el) return;
  el.style.setProperty("--lit", "0");
}

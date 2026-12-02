import { ref } from "vue";

const STORAGE_KEY = "qwen-studio-theme";

function readInitialTheme() {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved === "light" || saved === "dark") return saved;
  } catch {
    /* ignore storage errors */
  }
  return "dark";
}

const theme = ref(readInitialTheme());

function applyThemeDom(next) {
  const root = document.documentElement;
  root.dataset.theme = next;
  root.classList.toggle("dark", next === "dark");
  root.classList.toggle("light", next === "light");
  root.style.colorScheme = next;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", next === "dark" ? "#0e100f" : "#f5f7f6");
}

applyThemeDom(theme.value);

export function useTheme() {
  function setTheme(next, event) {
    if (next !== "dark" && next !== "light") return;
    if (next === theme.value) return;

    const commit = () => {
      theme.value = next;
      applyThemeDom(next);
      try {
        localStorage.setItem(STORAGE_KEY, next);
      } catch {
        /* ignore */
      }
    };

    const reduceMotion =
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

    if (
      reduceMotion ||
      typeof document.startViewTransition !== "function" ||
      !event
    ) {
      commit();
      return;
    }

    const rect = event.currentTarget?.getBoundingClientRect?.();
    const x =
      typeof event.clientX === "number" && event.clientX > 0
        ? event.clientX
        : rect
          ? rect.left + rect.width / 2
          : window.innerWidth - 48;
    const y =
      typeof event.clientY === "number" && event.clientY > 0
        ? event.clientY
        : rect
          ? rect.top + rect.height / 2
          : 36;
    const endRadius = Math.hypot(
      Math.max(x, window.innerWidth - x),
      Math.max(y, window.innerHeight - y),
    );

    const root = document.documentElement;
    root.style.setProperty("--reveal-x", `${x}px`);
    root.style.setProperty("--reveal-y", `${y}px`);
    root.style.setProperty("--reveal-r", `${endRadius}px`);
    root.dataset.themeRevealing = "1";

    const transition = document.startViewTransition(() => {
      commit();
    });
    transition.finished.finally(() => {
      delete root.dataset.themeRevealing;
    });
  }

  function toggleTheme(event) {
    setTheme(theme.value === "dark" ? "light" : "dark", event);
  }

  return { theme, setTheme, toggleTheme };
}

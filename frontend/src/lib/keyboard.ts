/**
 * Phones and the on-screen keyboard.
 *
 * - Fields don't focus themselves on a touch screen: focusing opens the keyboard, which then covers the form the
 *   owner just opened. They tap the field when they want to type.
 * - While a text field is focused on a touch screen, <html data-keyboard="open"> is set, so the bottom tab bar and
 *   floating buttons step aside (.hide-with-keyboard) instead of riding up on top of the keyboard.
 * - --vvh is the height that is really visible (the visual viewport: the screen minus the keyboard), for panels
 *   that must keep their input above the keyboard, like the AI chat.
 * - When the keyboard opens over the focused field, the field is scrolled back into view.
 */
export const TOUCH_QUERY = "(pointer: coarse)";

export function isTouchScreen(): boolean {
  return typeof window !== "undefined" && !!window.matchMedia?.(TOUCH_QUERY).matches;
}

const NOT_TYPED = new Set(["button", "checkbox", "radio", "range", "color", "file", "submit", "reset", "image", "hidden"]);

function isTextField(el: Element | null): el is HTMLElement {
  if (!el) return false;
  if (el instanceof HTMLTextAreaElement) return !el.readOnly;
  if (el instanceof HTMLInputElement) return !NOT_TYPED.has(el.type) && !el.readOnly;
  return el instanceof HTMLElement && el.isContentEditable;
}

export function watchKeyboard(): void {
  if (typeof window === "undefined") return;
  const root = document.documentElement;
  const vv = window.visualViewport;

  const setOpen = () => {
    const open = isTouchScreen() && isTextField(document.activeElement);
    if (open) root.dataset.keyboard = "open";
    else delete root.dataset.keyboard;
  };
  document.addEventListener("focusin", setOpen);
  // focusout fires before the next field gets focus: wait a tick so hopping between fields doesn't flicker
  document.addEventListener("focusout", () => setTimeout(setOpen, 50));

  if (!vv) return;
  const onResize = () => {
    root.style.setProperty("--vvh", `${Math.round(vv.height)}px`);
    const el = document.activeElement;
    if (!isTouchScreen() || !isTextField(el)) return;
    const r = el.getBoundingClientRect();
    if (r.bottom > vv.offsetTop + vv.height || r.top < vv.offsetTop) el.scrollIntoView({ block: "center", behavior: "smooth" });
  };
  vv.addEventListener("resize", onResize);
  onResize();
}

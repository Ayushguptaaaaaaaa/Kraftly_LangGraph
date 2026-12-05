import { useMediaQuery } from "@mantine/hooks";

/**
 * Screen sizes, in one place. Mantine's "sm" breakpoint is 48em (768px): from there up the side menu shows, below
 * it the phone layout (bottom tab bar, menu drawer). The phone check stops just short of 48em so a 768px tablet
 * never gets both.
 */
export const PHONE_QUERY = "(max-width: 47.99em)";
export const TABLET_QUERY = "(max-width: 63.99em)";

/** A phone, or a small tablet held upright: one column, bottom tab bar. */
export function useIsPhone() {
  return useMediaQuery(PHONE_QUERY, false, { getInitialValueInEffect: false });
}

/** Phones and tablets (below 1024px): the side menu is narrow, so lists stack. */
export function useIsTablet() {
  return useMediaQuery(TABLET_QUERY, false, { getInitialValueInEffect: false });
}

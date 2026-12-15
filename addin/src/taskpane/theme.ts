/* global Office, window, document */
import * as React from "react";
import { type Theme, webDarkTheme, webLightTheme } from "@fluentui/react-components";

/**
 * Dark when Office's theme is Black or Dark Gray (`officeTheme.isDarkTheme`, supported in Word on
 * Windows and on the web per the Office.OfficeTheme docs). Falls back to the OS/browser preference
 * where officeTheme is unavailable.
 */
export function isDarkTheme(): boolean {
  try {
    const theme = Office.context?.officeTheme as
      (Office.OfficeTheme & { isDarkTheme?: boolean }) | undefined;
    if (theme && typeof theme.isDarkTheme === "boolean") return theme.isDarkTheme;
  } catch {
    // officeTheme not available in this host
  }
  return (
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-color-scheme: dark)").matches
  );
}

/**
 * Word has no theme-changed event (OfficeThemeChanged is Outlook-only), so re-read the theme when
 * the pane regains focus or becomes visible.
 */
export function useOfficeTheme(): Theme {
  const [dark, setDark] = React.useState(isDarkTheme);
  React.useEffect(() => {
    const refresh = (): void => setDark(isDarkTheme());
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    const media =
      typeof window.matchMedia === "function"
        ? window.matchMedia("(prefers-color-scheme: dark)")
        : null;
    media?.addEventListener?.("change", refresh);
    return () => {
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", refresh);
      media?.removeEventListener?.("change", refresh);
    };
  }, []);
  return dark ? webDarkTheme : webLightTheme;
}

import * as React from "react";
import { createRoot } from "react-dom/client";
import { FluentProvider, webDarkTheme, webLightTheme } from "@fluentui/react-components";
import Playground from "./Playground";

/* global document, window, HTMLElement */

// No Office here: the playground is a plain web page (D42).
function prefersDark(): boolean {
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false;
}

const Root: React.FC = () => {
  const [dark, setDark] = React.useState(prefersDark);
  React.useEffect(() => {
    const query = window.matchMedia?.("(prefers-color-scheme: dark)");
    if (!query) return undefined;
    const onChange = (e: MediaQueryListEvent): void => setDark(e.matches);
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, []);
  return (
    <FluentProvider theme={dark ? webDarkTheme : webLightTheme} style={{ minHeight: "100vh" }}>
      <Playground />
    </FluentProvider>
  );
};

const rootElement: HTMLElement | null = document.getElementById("container");
if (rootElement) createRoot(rootElement).render(<Root />);

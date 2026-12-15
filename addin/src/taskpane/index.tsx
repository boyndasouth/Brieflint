import * as React from "react";
import { createRoot } from "react-dom/client";
import App from "./components/App";
import { FluentProvider } from "@fluentui/react-components";
import { useOfficeTheme } from "./theme";

/* global document, Office, HTMLElement */

const title = "Brieflint";

const Root: React.FC = () => {
  const theme = useOfficeTheme();
  return (
    <FluentProvider theme={theme} style={{ minHeight: "100vh" }}>
      <App title={title} />
    </FluentProvider>
  );
};

const rootElement: HTMLElement | null = document.getElementById("container");
const root = rootElement ? createRoot(rootElement) : undefined;

/* Render application after Office initializes */
Office.onReady(() => {
  root?.render(<Root />);
});

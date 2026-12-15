import * as React from "react";
import { Button, Spinner, Text, makeStyles, tokens } from "@fluentui/react-components";
import Header from "./Header";
import ResultsList from "./ResultsList";
import type { AnchorState } from "./ResultItem";
import type { CheckResponse } from "../../api/types";
import { ApiError, postCheck } from "../../api/client";
import { readParagraphs } from "../../word/read";

interface AppProps {
  title: string;
}

type Phase = "idle" | "checking" | "done" | "error";

const useStyles = makeStyles({
  root: {
    minHeight: "100vh",
    boxSizing: "border-box",
    display: "flex",
    flexDirection: "column",
    gap: tokens.spacingVerticalL,
    padding: tokens.spacingHorizontalL,
    backgroundColor: tokens.colorNeutralBackground2,
    color: tokens.colorNeutralForeground1,
  },
  disclaimer: { color: tokens.colorNeutralForeground3 },
});

const App: React.FC<AppProps> = ({ title }: AppProps) => {
  const styles = useStyles();
  const [phase, setPhase] = React.useState<Phase>("idle");
  const [response, setResponse] = React.useState<CheckResponse | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [selectedId, setSelectedId] = React.useState<string | null>(null);
  const anchors = React.useMemo(() => new Map<string, AnchorState>(), [response]);

  const check = async (): Promise<void> => {
    setPhase("checking");
    setError(null);
    try {
      const paragraphs = await readParagraphs();
      const result = await postCheck({ paragraphs, options: { depth: "full" } });
      setResponse(result);
      setSelectedId(null);
      setPhase("done");
    } catch (e) {
      setError(
        e instanceof ApiError ? e.message : "Something went wrong while checking. Try again."
      );
      setPhase("error");
    }
  };

  return (
    <main className={styles.root}>
      <Header title={title} />
      <Button appearance="primary" onClick={check} disabled={phase === "checking"}>
        Check document
      </Button>
      {phase === "checking" && <Spinner size="small" label="Checking citations…" />}
      {phase === "error" && error && <Text role="alert">{error}</Text>}
      {response && (
        <ResultsList
          response={response}
          anchors={anchors}
          selectedId={selectedId}
          onSelect={setSelectedId}
        />
      )}
      <Text size={200} className={styles.disclaimer}>
        Brieflint helps you review citations. It is not legal advice and not a citator: it does not
        tell you whether a case is still good law.
      </Text>
    </main>
  );
};

export default App;

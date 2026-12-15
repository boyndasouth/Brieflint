/* global console */
import * as React from "react";
import { Button, Spinner, Text, makeStyles, tokens } from "@fluentui/react-components";
import { EraserRegular } from "@fluentui/react-icons";
import Header from "./Header";
import ResultsList from "./ResultsList";
import type { AnchorState } from "./ResultItem";
import type { CheckResponse } from "../../api/types";
import { ApiError, postCheck } from "../../api/client";
import { readParagraphs } from "../../word/read";
import {
  anchorCitations,
  clearAnchors,
  selectCitation,
  type CiteLocation,
} from "../../word/anchor";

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
  actions: { display: "flex", gap: tokens.spacingHorizontalS, flexWrap: "wrap" },
  disclaimer: { color: tokens.colorNeutralForeground3 },
});

const App: React.FC<AppProps> = ({ title }: AppProps) => {
  const styles = useStyles();
  const [phase, setPhase] = React.useState<Phase>("idle");
  const [step, setStep] = React.useState("");
  const [response, setResponse] = React.useState<CheckResponse | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [selectedId, setSelectedId] = React.useState<string | null>(null);
  const [anchors, setAnchors] = React.useState<Map<string, AnchorState>>(new Map());
  const [marked, setMarked] = React.useState(false);
  const locations = React.useRef<Map<string, CiteLocation>>(new Map());
  // tag -> highlight before Brieflint set it, kept until Clear (survives re-checks).
  const priors = React.useRef<Map<string, string | null>>(new Map());

  const clearMarkers = async (): Promise<number> => {
    const removed = await clearAnchors(priors.current);
    priors.current.clear();
    setMarked(false);
    return removed;
  };

  const check = async (): Promise<void> => {
    setPhase("checking");
    setError(null);
    setNotice(null);
    try {
      setStep("Reading the document…");
      try {
        await clearMarkers(); // markers from an earlier check would overlap the new ones
      } catch {
        console.warn("Brieflint: couldn't clear earlier markers before checking");
      }
      const paragraphs = await readParagraphs();
      setStep("Checking citations…");
      const result = await postCheck({ paragraphs, options: { depth: "full" } });
      setResponse(result);
      setSelectedId(null);
      setAnchors(new Map());

      setStep("Marking citations in the document…");
      const text = new Map(paragraphs.map((p) => [p.id, p.text]));
      const outcome = await anchorCitations(result.check_id, result.citations, text);
      locations.current = outcome.locations;
      outcome.priors.forEach((v, k) => priors.current.set(k, v));
      setAnchors(outcome.states);
      setMarked(true);
      setPhase("done");
    } catch (e) {
      setError(
        e instanceof ApiError ? e.message : "Something went wrong while checking. Try again."
      );
      setPhase("error");
    }
  };

  const select = async (id: string): Promise<void> => {
    if (!response) return;
    setSelectedId(id);
    let found = false;
    try {
      found = await selectCitation(response.check_id, id, locations.current.get(id) ?? null);
    } catch {
      found = false;
    }
    if (!found) setAnchors((prev) => new Map(prev).set(id, "missing"));
  };

  const clear = async (): Promise<void> => {
    setNotice(null);
    try {
      const removed = await clearMarkers();
      setNotice(
        removed === 0
          ? "No Brieflint highlights to remove."
          : `Removed Brieflint highlights and markers from ${removed} citation${removed === 1 ? "" : "s"}. Your text is unchanged.`
      );
    } catch {
      setNotice("Couldn't remove the highlights. Try again.");
    }
  };

  return (
    <main className={styles.root}>
      <Header title={title} />
      <div className={styles.actions}>
        <Button appearance="primary" onClick={check} disabled={phase === "checking"}>
          Check document
        </Button>
        <Button
          icon={<EraserRegular />}
          onClick={clear}
          disabled={phase === "checking" || (!marked && !response)}
        >
          Clear highlights
        </Button>
      </div>
      {phase === "checking" && <Spinner size="small" label={step} />}
      {phase === "error" && error && <Text role="alert">{error}</Text>}
      {notice && <Text role="status">{notice}</Text>}
      {response && (
        <ResultsList
          response={response}
          anchors={anchors}
          selectedId={selectedId}
          onSelect={select}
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

import * as React from "react";
import {
  Body1,
  Button,
  Field,
  MessageBar,
  MessageBarActions,
  MessageBarBody,
  Spinner,
  Switch,
  Text,
  Textarea,
  makeStyles,
  tokens,
} from "@fluentui/react-components";
import Header from "../taskpane/components/Header";
import ResultsList from "../taskpane/components/ResultsList";
import type { AnchorState } from "../taskpane/components/ResultItem";
import { BudgetBanner, Disclaimer } from "../taskpane/components/Notices";
import { MAX_REQUEST_CHARS, type Budget, type CheckResponse } from "../api/types";
import { ApiError, getBudget, ping, startCheck, streamCheck } from "../api/client";
import { applyEvent, stageLabel, startView } from "../logic/checkview";
import { WAKE_TIMEOUT_MS } from "../config";
import { waitForServer } from "../logic/health";
import { paragraphsFromText, totalChars } from "../logic/paragraphs";

/**
 * The web playground (D42): paste text, see the pane's results. The text lives only in this
 * component's state: never in storage, the URL or logs. Privacy mode isn't remembered either.
 */

type Phase = "waking" | "idle" | "checking" | "done" | "error";

const useStyles = makeStyles({
  root: {
    boxSizing: "border-box",
    maxWidth: "860px",
    minHeight: "100vh",
    margin: "0 auto",
    display: "flex",
    flexDirection: "column",
    gap: tokens.spacingVerticalL,
    padding: `${tokens.spacingVerticalXXL} ${tokens.spacingHorizontalL}`,
    color: tokens.colorNeutralForeground1,
  },
  actions: {
    display: "flex",
    gap: tokens.spacingHorizontalS,
    flexWrap: "wrap",
    alignItems: "center",
  },
  text: { fontFamily: tokens.fontFamilyBase },
  muted: { color: tokens.colorNeutralForeground3 },
  footer: { marginTop: "auto", paddingTop: tokens.spacingVerticalL },
});

const SERVER_DOWN =
  "Couldn't reach the Brieflint server. It may be restarting; try again in a minute.";
const NO_ANCHORS: ReadonlyMap<string, AnchorState> = new Map<string, AnchorState>();

const Playground: React.FC = () => {
  const styles = useStyles();
  const [phase, setPhase] = React.useState<Phase>("idle");
  const [serverReady, setServerReady] = React.useState(false);
  const [text, setText] = React.useState("");
  const [privacy, setPrivacy] = React.useState(false);
  const [step, setStep] = React.useState("");
  const [response, setResponse] = React.useState<CheckResponse | null>(null);
  const [budget, setBudget] = React.useState<Budget | null>(null);
  const [error, setError] = React.useState<{ message: string; retry: () => void } | null>(null);
  const [selectedId, setSelectedId] = React.useState<string | null>(null);

  const paragraphs = React.useMemo(() => paragraphsFromText(text), [text]);
  const chars = totalChars(paragraphs);
  const tooLong = chars > MAX_REQUEST_CHARS;

  const wake = React.useCallback(async (): Promise<void> => {
    setError(null);
    setPhase("idle");
    const result = await waitForServer(ping, {
      timeoutMs: WAKE_TIMEOUT_MS,
      onWaking: () => setPhase("waking"),
    });
    if (result === "ready") {
      setServerReady(true);
      void getBudget().then(setBudget);
      setPhase((p) => (p === "waking" ? "idle" : p));
    } else {
      setServerReady(false);
      setError({ message: SERVER_DOWN, retry: () => void wake() });
      setPhase("error");
    }
  }, []);

  React.useEffect(() => {
    void wake();
  }, [wake]);

  const check = async (): Promise<void> => {
    if (paragraphs.length === 0 || tooLong) return;
    setPhase("checking");
    setError(null);
    setSelectedId(null);
    setStep("Checking citations…");
    try {
      const accepted = await startCheck({
        paragraphs,
        options: { depth: "full", privacy_mode: privacy },
      });
      setServerReady(true);
      let view = startView(accepted);
      setResponse(view);
      await streamCheck(accepted.check_id, (ev) => {
        view = applyEvent(view, ev);
        setResponse(view);
        if (ev.event === "progress") setStep(stageLabel(ev.data));
      });
      setPhase("done");
    } catch (e) {
      const message =
        e instanceof ApiError ? e.message : "Something went wrong while checking. Try again.";
      setError({ message, retry: () => void check() });
      setPhase("error");
    } finally {
      void getBudget().then(setBudget);
    }
  };

  const reset = (): void => {
    setText("");
    setResponse(null);
    setSelectedId(null);
    if (serverReady) {
      setError(null);
      setPhase("idle");
    }
  };

  const busy = phase === "checking" || phase === "waking";
  const counter = `${chars.toLocaleString("en-US")} / ${MAX_REQUEST_CHARS.toLocaleString("en-US")} characters`;

  return (
    <main className={styles.root}>
      <Header title="Brieflint playground" />
      <Body1>
        Paste a brief, or part of one. Brieflint checks each case citation: does the case exist,
        do the name, court and year match, are quotations accurate, and does the case support the
        point it is cited for. Every finding links to the opinion text it is based on.
      </Body1>
      <Text size={200} className={styles.muted}>
        Nothing you paste is stored: it is sent to the Brieflint server for this check only and
        is gone when you close the page.
      </Text>

      <Field
        label="Text to check"
        validationState={tooLong ? "error" : "none"}
        validationMessage={
          tooLong
            ? `Too long to check at once (${counter}). Check it in parts.`
            : paragraphs.length > 0
              ? counter
              : undefined
        }
      >
        <Textarea
          className={styles.text}
          value={text}
          onChange={(_, data) => setText(data.value)}
          disabled={phase === "checking"}
          resize="vertical"
          rows={14}
          spellCheck={false}
          autoComplete="off"
          placeholder="See Varghese v. China Southern Airlines Co., 925 F.3d 1339, 1345 (11th Cir. 2019) …"
        />
      </Field>

      <div className={styles.actions}>
        <Button
          appearance="primary"
          onClick={check}
          disabled={busy || !serverReady || paragraphs.length === 0 || tooLong}
        >
          Check text
        </Button>
        <Button onClick={reset} disabled={phase === "checking" || (!text && !response)}>
          Clear
        </Button>
        <Switch
          checked={privacy}
          disabled={busy}
          label="Privacy mode: no AI review"
          onChange={(_, data) => setPrivacy(data.checked)}
        />
      </div>
      {privacy && (
        <Text size={200} className={styles.muted}>
          Nothing you paste is sent to an AI provider. Propositions are checked by automated
          comparison only, which can't flag a citation as a problem on its own.
        </Text>
      )}

      {phase === "waking" && (
        <Spinner
          size="small"
          label="Waking the server… This can take a minute or two after a quiet spell."
        />
      )}
      {phase === "checking" && <Spinner size="small" label={step} />}

      {phase === "error" && error && (
        <MessageBar intent="error">
          <MessageBarBody>{error.message}</MessageBarBody>
          <MessageBarActions>
            <Button size="small" onClick={error.retry}>
              Try again
            </Button>
          </MessageBarActions>
        </MessageBar>
      )}

      <BudgetBanner
        after={response?.budget ?? null}
        budget={budget}
        hasCheck={phase === "checking" || response !== null}
        privacy={privacy}
      />

      {response && (
        <ResultsList
          response={response}
          anchors={NO_ANCHORS}
          selectedId={selectedId}
          onSelect={setSelectedId}
          inDocument={false}
        />
      )}

      <footer className={styles.footer}>
        <Disclaimer className={styles.muted} />
      </footer>
    </main>
  );
};

export default Playground;

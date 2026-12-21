/* global console, localStorage */
import * as React from "react";
import {
  Button,
  Caption1,
  MessageBar,
  MessageBarActions,
  MessageBarBody,
  MessageBarTitle,
  Spinner,
  Switch,
  Text,
  makeStyles,
  tokens,
} from "@fluentui/react-components";
import { CommentAddRegular, CommentDismissRegular, EraserRegular } from "@fluentui/react-icons";
import Header from "./Header";
import ResultsList from "./ResultsList";
import { BudgetBanner, Disclaimer } from "./Notices";
import type { AnchorState } from "./ResultItem";
import type { Budget, CheckResponse } from "../../api/types";
import { ApiError, getBudget, ping, startCheck, streamCheck } from "../../api/client";
import {
  applyEvent,
  footnoteNotice,
  stageLabel,
  startView,
  type FootnoteStatus,
} from "../../logic/checkview";
import { WAKE_TIMEOUT_MS } from "../../config";
import { waitForServer } from "../../logic/health";
import { canRunChecks, hostLine, supportsComments, type HostInfo } from "../../logic/hostinfo";
import { readDocument } from "../../word/read";
import {
  anchorCitations,
  clearAnchors,
  hasAnchors,
  selectCitation,
  type CiteLocation,
} from "../../word/anchor";
import { detectHost } from "../../word/requirements";
import { addComments, countBrieflintComments, removeBrieflintComments } from "../../word/comments";
import { onTrackingProblem } from "../../word/tracking";
import { addedMessage, commentTargets, removedMessage } from "../../logic/comments";
import { trackingNotice, TRACKING_UNAVAILABLE } from "../../logic/checkview";

interface AppProps {
  title: string;
}

/** SPEC §7.4 states. "waking": first /health ping is slow (cold start). */
type Phase = "waking" | "idle" | "checking" | "done" | "error";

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
  footer: {
    marginTop: "auto",
    display: "flex",
    flexDirection: "column",
    gap: tokens.spacingVerticalXS,
  },
  muted: { color: tokens.colorNeutralForeground3 },
});

const PRIVACY_KEY = "brieflint.privacyMode"; // the toggle's state only; never document text

function loadPrivacy(): boolean {
  try {
    return localStorage.getItem(PRIVACY_KEY) === "1";
  } catch {
    return false;
  }
}

function savePrivacy(on: boolean): void {
  try {
    localStorage.setItem(PRIVACY_KEY, on ? "1" : "0");
  } catch {
    // storage blocked: the toggle still works for this session
  }
}

const SERVER_DOWN =
  "Couldn't reach the Brieflint server. Check that it is running and your connection works, then try again.";

const App: React.FC<AppProps> = ({ title }: AppProps) => {
  const styles = useStyles();
  const host = React.useMemo<HostInfo>(() => detectHost(), []);
  const supported = canRunChecks(host);
  const canComment = supportsComments(host); // WordApi 1.4: comments and changeTrackingMode

  const [phase, setPhase] = React.useState<Phase>("idle");
  const [serverReady, setServerReady] = React.useState(false);
  const [step, setStep] = React.useState("");
  const [response, setResponse] = React.useState<CheckResponse | null>(null);
  const [privacy, setPrivacy] = React.useState<boolean>(loadPrivacy);
  const [budget, setBudget] = React.useState<Budget | null>(null);
  const [footnotes, setFootnotes] = React.useState<FootnoteStatus | null>(null);
  const [commenting, setCommenting] = React.useState(false);
  const [replacePrompt, setReplacePrompt] = React.useState<number | null>(null);
  const [tracking, setTracking] = React.useState<string | null>(null);
  const [error, setError] = React.useState<{ message: string; retry: () => void } | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [selectedId, setSelectedId] = React.useState<string | null>(null);
  const [anchors, setAnchors] = React.useState<Map<string, AnchorState>>(new Map());
  const [marked, setMarked] = React.useState(false);
  const locations = React.useRef<Map<string, CiteLocation>>(new Map());
  // tag -> highlight before Brieflint set it, kept until Clear (survives re-checks).
  const priors = React.useRef<Map<string, string | null>>(new Map());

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
    if (!supported) return;
    void wake();
    // Markers left by an earlier session: let the user clear them.
    hasAnchors()
      .then(setMarked)
      .catch(() => console.warn("Brieflint: couldn't look for earlier markers"));
  }, [supported, wake]);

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
      const { paragraphs, footnotes: footnoteStatus } = await readDocument();
      setStep("Checking citations…");
      const accepted = await startCheck({
        paragraphs,
        options: { depth: "full", privacy_mode: privacy },
      });
      setServerReady(true);
      let view = startView(accepted);
      setResponse(view);
      setFootnotes(footnoteStatus);
      setSelectedId(null);
      setAnchors(new Map());
      // Results appear as each citation finishes (D38); anchoring waits for the last one.
      await streamCheck(accepted.check_id, (ev) => {
        view = applyEvent(view, ev);
        setResponse(view);
        if (ev.event === "progress") setStep(stageLabel(ev.data));
      });
      const result = view;
      void getBudget().then(setBudget);

      setStep("Marking citations in the document…");
      const text = new Map(paragraphs.map((p) => [p.id, p.text]));
      const outcome = await anchorCitations(result.check_id, result.citations, text);
      locations.current = outcome.locations;
      outcome.priors.forEach((v, k) => priors.current.set(k, v));
      setAnchors(outcome.states);
      setMarked(true);
      setPhase("done");
    } catch (e) {
      const message =
        e instanceof ApiError ? e.message : "Something went wrong while checking. Try again.";
      setError({ message, retry: () => void check() });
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

  React.useEffect(
    () => onTrackingProblem((problem) => setTracking(trackingNotice(problem))),
    []
  );

  const writeComments = async (replace: boolean): Promise<void> => {
    if (!response) return;
    setReplacePrompt(null);
    setCommenting(true);
    setNotice(null);
    try {
      const parts: string[] = [];
      if (replace) {
        const { removed, kept } = await removeBrieflintComments();
        parts.push(removedMessage(removed, kept));
      }
      const { added, missing } = await addComments(
        response.check_id,
        response.citations,
        locations.current
      );
      parts.push(addedMessage(added, missing));
      setNotice(parts.join(" "));
    } catch {
      setNotice("Couldn't add the comments. Try again.");
    } finally {
      setCommenting(false);
    }
  };

  const addAsComments = async (): Promise<void> => {
    setNotice(null);
    try {
      const existing = await countBrieflintComments();
      if (existing > 0) {
        setReplacePrompt(existing);
        return;
      }
    } catch {
      setNotice("Couldn't read the document's comments. Try again.");
      return;
    }
    await writeComments(false);
  };

  const removeComments = async (): Promise<void> => {
    setReplacePrompt(null);
    setCommenting(true);
    setNotice(null);
    try {
      const { removed, kept } = await removeBrieflintComments();
      setNotice(removedMessage(removed, kept));
    } catch {
      setNotice("Couldn't remove the comments. Try again.");
    } finally {
      setCommenting(false);
    }
  };

  const busy = phase === "checking" || phase === "waking" || commenting;
  const flagged = response ? commentTargets(response.citations).length : 0;

  return (
    <main className={styles.root}>
      <Header title={title} />

      {!supported ? (
        <MessageBar intent="error">
          <MessageBarBody>
            <MessageBarTitle>This version of Word can't run Brieflint.</MessageBarTitle>
            Update Word, or use Word on the web.
          </MessageBarBody>
        </MessageBar>
      ) : (
        <div className={styles.actions}>
          <Button appearance="primary" onClick={check} disabled={busy || !serverReady}>
            Check document
          </Button>
          <Button icon={<EraserRegular />} onClick={clear} disabled={busy || !marked}>
            Clear highlights
          </Button>
          {canComment && (
            <Button
              icon={<CommentAddRegular />}
              onClick={addAsComments}
              disabled={busy || phase !== "done" || flagged === 0}
            >
              Add as comments
            </Button>
          )}
          {canComment && (
            <Button icon={<CommentDismissRegular />} onClick={removeComments} disabled={busy}>
              Remove Brieflint comments
            </Button>
          )}
          <Switch
            checked={privacy}
            disabled={busy}
            label="Privacy mode: no AI review"
            onChange={(_, data) => {
              setPrivacy(data.checked);
              savePrivacy(data.checked);
            }}
          />
        </div>
      )}
      {supported && privacy && (
        <Text size={200} className={styles.muted}>
          Nothing from your document is sent to an AI provider. Propositions are checked by
          automated comparison only, which can't flag a citation as a problem on its own.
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

      {replacePrompt !== null && (
        <MessageBar intent="warning">
          <MessageBarBody>
            This document already has {replacePrompt} Brieflint comment
            {replacePrompt === 1 ? "" : "s"}. Replace them with comments from this check? Comments
            with replies are kept.
          </MessageBarBody>
          <MessageBarActions>
            <Button size="small" appearance="primary" onClick={() => void writeComments(true)}>
              Replace
            </Button>
            <Button size="small" onClick={() => setReplacePrompt(null)}>
              Cancel
            </Button>
          </MessageBarActions>
        </MessageBar>
      )}

      {supported && !canComment && (
        <MessageBar intent="info">
          <MessageBarBody>{TRACKING_UNAVAILABLE}</MessageBarBody>
        </MessageBar>
      )}

      {tracking && (
        <MessageBar intent="warning">
          <MessageBarBody>{tracking}</MessageBarBody>
          <MessageBarActions>
            <Button size="small" onClick={() => setTracking(null)}>
              Dismiss
            </Button>
          </MessageBarActions>
        </MessageBar>
      )}

      {notice && (
        <MessageBar intent="info">
          <MessageBarBody>{notice}</MessageBarBody>
        </MessageBar>
      )}

      {response && footnoteNotice(footnotes) && (
        <MessageBar intent="warning">
          <MessageBarBody>{footnoteNotice(footnotes)}</MessageBarBody>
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
          anchors={anchors}
          selectedId={selectedId}
          onSelect={select}
        />
      )}

      <footer className={styles.footer}>
        <Disclaimer className={styles.muted} />
        <Caption1 className={styles.muted}>Host: {hostLine(host)}</Caption1>
      </footer>
    </main>
  );
};

export default App;

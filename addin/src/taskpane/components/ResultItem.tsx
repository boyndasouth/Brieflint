import * as React from "react";
import {
  Badge,
  Caption1,
  Link,
  Text,
  makeStyles,
  mergeClasses,
  tokens,
} from "@fluentui/react-components";
import {
  CheckmarkCircle16Filled,
  ErrorCircle16Filled,
  Info16Regular,
  QuestionCircle16Regular,
  Warning16Filled,
} from "@fluentui/react-icons";
import type { CitationResult, Verdict } from "../../api/types";
import {
  NOT_ANCHORED,
  VERDICT_LABEL,
  displayReason,
  propositionProblems,
  quoteProblems,
} from "../../logic/results";
import PropositionDetailView from "./PropositionDetail";
import QuoteDiff from "./QuoteDiff";

export type AnchorState = "pending" | "anchored" | "missing";

export interface ResultItemProps {
  result: CitationResult;
  reference: string | null;
  anchor: AnchorState;
  selected: boolean;
  onSelect: (id: string) => void;
  /** False in the playground: there is no document to select the cite in. */
  inDocument?: boolean;
}

const useStyles = makeStyles({
  item: {
    display: "flex",
    flexDirection: "column",
    gap: tokens.spacingVerticalXXS,
    padding: `${tokens.spacingVerticalS} ${tokens.spacingHorizontalM}`,
    borderLeft: `${tokens.strokeWidthThickest} solid transparent`,
    borderRadius: tokens.borderRadiusMedium,
    backgroundColor: tokens.colorNeutralBackground1,
    cursor: "pointer",
    ":hover": { backgroundColor: tokens.colorNeutralBackground1Hover },
    ":focus-visible": {
      outline: `${tokens.strokeWidthThick} solid ${tokens.colorStrokeFocus2}`,
      outlineOffset: "1px",
    },
  },
  selected: { backgroundColor: tokens.colorNeutralBackground1Selected },
  static: { cursor: "auto", ":hover": { backgroundColor: tokens.colorNeutralBackground1 } },
  problem: { borderLeftColor: tokens.colorPaletteRedBorderActive },
  warning: { borderLeftColor: tokens.colorPaletteMarigoldBorderActive },
  // "Couldn't check" must not look like a problem: neutral and dashed.
  unverifiable: { borderLeftColor: tokens.colorNeutralStroke1, borderLeftStyle: "dashed" },
  verified: { borderLeftColor: tokens.colorPaletteGreenBorderActive },
  not_checked: { borderLeftColor: tokens.colorNeutralStroke2 },
  head: { display: "flex", alignItems: "center", gap: tokens.spacingHorizontalS, minWidth: 0 },
  cite: { overflowWrap: "anywhere" },
  muted: { color: tokens.colorNeutralForeground3 },
  missing: { color: tokens.colorPaletteMarigoldForeground2 },
});

const BADGE: Record<
  Verdict,
  { color: "danger" | "warning" | "informative" | "success" | "subtle"; icon: JSX.Element }
> = {
  problem: { color: "danger", icon: <ErrorCircle16Filled /> },
  warning: { color: "warning", icon: <Warning16Filled /> },
  unverifiable: { color: "informative", icon: <QuestionCircle16Regular /> },
  verified: { color: "success", icon: <CheckmarkCircle16Filled /> },
  not_checked: { color: "subtle", icon: <Info16Regular /> },
};

const ResultItem: React.FC<ResultItemProps> = ({
  result,
  reference,
  anchor,
  selected,
  onSelect,
  inDocument = true,
}) => {
  const styles = useStyles();
  const badge = BADGE[result.verdict];
  const quotes = quoteProblems(result);
  const propositions = propositionProblems(result);
  const activate = (): void => onSelect(result.id);
  const onKeyDown = (e: React.KeyboardEvent): void => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      activate();
    }
  };
  return (
    <div
      role={inDocument ? "button" : undefined}
      tabIndex={inDocument ? 0 : undefined}
      aria-current={(inDocument && selected) || undefined}
      aria-label={
        inDocument
          ? `${VERDICT_LABEL[result.verdict]}: ${result.full_text || result.matched_text}. Select in document.`
          : undefined
      }
      className={mergeClasses(
        styles.item,
        styles[result.verdict],
        inDocument ? undefined : styles.static,
        selected && styles.selected
      )}
      onClick={inDocument ? activate : undefined}
      onKeyDown={inDocument ? onKeyDown : undefined}
    >
      <div className={styles.head}>
        <Badge appearance="tint" color={badge.color} icon={badge.icon} size="small">
          {VERDICT_LABEL[result.verdict]}
        </Badge>
      </div>
      <Text weight="semibold" className={styles.cite}>
        {result.full_text || result.matched_text}
      </Text>
      <Text>{displayReason(result)}</Text>
      {reference && <Caption1 className={styles.muted}>{reference}</Caption1>}
      {(result.notes ?? []).map((n, i) => (
        <Caption1 key={`n${i}`} className={styles.muted}>
          {n}
        </Caption1>
      ))}
      {anchor === "missing" && <Caption1 className={styles.missing}>{NOT_ANCHORED}</Caption1>}
      {quotes.map((f, i) => (
        <QuoteDiff key={i} finding={f} />
      ))}
      {propositions.map((f, i) => (
        <PropositionDetailView key={`p${i}`} finding={f} />
      ))}
      {result.resolved?.url && quotes.length === 0 && propositions.length === 0 && (
        <Caption1>
          <Link
            href={result.resolved.url}
            target="_blank"
            rel="noreferrer"
            onClick={(e) => e.stopPropagation()}
          >
            Open on CourtListener
          </Link>
        </Caption1>
      )}
    </div>
  );
};

export default ResultItem;

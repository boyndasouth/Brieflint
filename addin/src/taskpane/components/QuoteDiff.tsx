import * as React from "react";
import { Caption1, Link, Text, makeStyles, tokens } from "@fluentui/react-components";
import type { Finding } from "../../api/types";
import { diffSide, opinionHeading, type DiffSpan } from "../../logic/results";

export interface QuoteDiffProps {
  finding: Finding;
}

export const NOT_FOUND = "Quote not found in opinion.";
export const LEGEND =
  "Struck-through words are in your brief but not the opinion; underlined words are in the opinion but not your brief.";

const useStyles = makeStyles({
  box: {
    display: "flex",
    flexDirection: "column",
    gap: tokens.spacingVerticalXXS,
    marginTop: tokens.spacingVerticalXS,
    padding: `${tokens.spacingVerticalXS} ${tokens.spacingHorizontalS}`,
    borderRadius: tokens.borderRadiusMedium,
    backgroundColor: tokens.colorNeutralBackground2,
  },
  label: { color: tokens.colorNeutralForeground3 },
  quote: { overflowWrap: "anywhere" },
  // Not colour alone: brief-only words are struck through, opinion-only words underlined.
  removed: {
    textDecorationLine: "line-through",
    backgroundColor: tokens.colorPaletteRedBackground2,
    color: tokens.colorNeutralForeground1,
  },
  added: {
    textDecorationLine: "underline",
    backgroundColor: tokens.colorPaletteGreenBackground2,
    color: tokens.colorNeutralForeground1,
  },
  muted: { color: tokens.colorNeutralForeground3 },
});

const Spans: React.FC<{ spans: DiffSpan[]; changedClass: string; tag: "del" | "ins" }> = ({
  spans,
  changedClass,
  tag: Tag,
}) => (
  <>
    {spans.map((s, i) =>
      s.changed ? (
        // Only the words are marked; the space after them stays outside the mark.
        <React.Fragment key={i}>
          <Tag className={changedClass}>{s.text.trimEnd()}</Tag>
          {s.text.slice(s.text.trimEnd().length)}
        </React.Fragment>
      ) : (
        <React.Fragment key={i}>{s.text}</React.Fragment>
      )
    )}
  </>
);

/** C3 details for one quote (DECISIONS D16): the brief's quote vs the opinion text. */
const QuoteDiff: React.FC<QuoteDiffProps> = ({ finding }) => {
  const styles = useStyles();
  const q = finding.quote;
  if (!q) return null;
  const hasDiff = q.diff.some((d) => d.op !== "equal" && d.op !== "gap");
  const brief = hasDiff ? diffSide(q.diff, "brief") : [{ text: q.brief_text, changed: false }];
  const opinion = diffSide(q.diff, "opinion");
  const heading = opinionHeading(
    q.opinion_type,
    q.opinion_author,
    finding.summary.startsWith(NOT_FOUND)
  );
  const url = finding.evidence?.verified ? finding.evidence.source_url : "";
  return (
    <div className={styles.box}>
      <Caption1 className={styles.label}>In your brief</Caption1>
      <Text className={styles.quote}>
        “<Spans spans={brief} changedClass={styles.removed} tag="del" />”
      </Text>
      {q.opinion_text && (
        <>
          <Caption1 className={styles.label}>{heading}</Caption1>
          <Text className={styles.quote}>
            “<Spans spans={opinion} changedClass={styles.added} tag="ins" />”
          </Text>
        </>
      )}
      {hasDiff && <Caption1 className={styles.muted}>{LEGEND}</Caption1>}
      {url && (
        <Caption1>
          <Link href={url} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>
            Open opinion on CourtListener
          </Link>
        </Caption1>
      )}
    </div>
  );
};

export default QuoteDiff;

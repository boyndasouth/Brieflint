import * as React from "react";
import { Caption1, Link, Text, makeStyles, tokens } from "@fluentui/react-components";
import type { Finding } from "../../api/types";
import { STAGE_LABEL, keyTermsText, opinionHeading, verifiedPassage } from "../../logic/results";

export interface PropositionDetailProps {
  finding: Finding;
}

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
  text: { overflowWrap: "anywhere" },
});

/** C4 details for one claim (D22, D25): the brief's claim, the verified opinion passage, the
 * key terms searched, why, and which stage decided. Never shows unverified opinion text. */
const PropositionDetailView: React.FC<PropositionDetailProps> = ({ finding }) => {
  const styles = useStyles();
  const p = finding.proposition;
  if (!p) return null;
  const passage = verifiedPassage(finding);
  const terms = keyTermsText(finding);
  const url = finding.evidence?.source_url ?? "";
  return (
    <div className={styles.box}>
      <Caption1 className={styles.label}>Your brief says</Caption1>
      <Text className={styles.text}>“{p.claim}”</Text>
      {passage && (
        <>
          <Caption1 className={styles.label}>
            {opinionHeading(p.opinion_type, p.opinion_author, false)}
          </Caption1>
          <Text className={styles.text}>“{passage}”</Text>
        </>
      )}
      {terms && (
        <Caption1 className={styles.text}>Searched the whole opinion for: {terms}</Caption1>
      )}
      {p.rationale && <Text className={styles.text}>Why: {p.rationale}</Text>}
      <Caption1 className={styles.label}>Decided by: {STAGE_LABEL[finding.stage]}</Caption1>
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

export default PropositionDetailView;

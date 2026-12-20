import * as React from "react";
import { Subtitle2, Text, makeStyles, tokens } from "@fluentui/react-components";
import type { CheckResponse, CitationResult } from "../../api/types";
import { groupResults, referenceText, summaryLine } from "../../logic/results";
import ResultItem, { type AnchorState } from "./ResultItem";

export interface ResultsListProps {
  response: CheckResponse;
  anchors: ReadonlyMap<string, AnchorState>;
  selectedId: string | null;
  onSelect: (id: string) => void;
  /** False in the playground (no document to select in). */
  inDocument?: boolean;
}

const useStyles = makeStyles({
  root: { display: "flex", flexDirection: "column", gap: tokens.spacingVerticalM },
  summary: { color: tokens.colorNeutralForeground2 },
  group: { display: "flex", flexDirection: "column", gap: tokens.spacingVerticalXS },
  list: {
    display: "flex",
    flexDirection: "column",
    gap: tokens.spacingVerticalXS,
    margin: 0,
    padding: 0,
  },
  li: { listStyleType: "none" },
});

const ResultsList: React.FC<ResultsListProps> = ({
  response,
  anchors,
  selectedId,
  onSelect,
  inDocument = true,
}) => {
  const styles = useStyles();
  const byId = React.useMemo(
    () => new Map<string, CitationResult>(response.citations.map((c) => [c.id, c])),
    [response]
  );
  const groups = React.useMemo(() => groupResults(response.citations), [response]);

  return (
    <section className={styles.root} aria-label="Results">
      <Text className={styles.summary} role="status">
        {response.summary
          ? summaryLine(response.summary)
          : `${response.citations.length} of ${response.citation_count} citations checked so far…`}
      </Text>
      {response.summary && response.citations.length === 0 && (
        <Text>No case citations found in this document.</Text>
      )}
      {groups.map((group) => (
        <section key={group.verdict} className={styles.group} aria-label={group.title}>
          <Subtitle2 as="h2">
            {group.title} ({group.items.length})
          </Subtitle2>
          <ul className={styles.list}>
            {group.items.map((r) => (
              <li key={r.id} className={styles.li}>
                <ResultItem
                  result={r}
                  reference={referenceText(r, byId)}
                  anchor={anchors.get(r.id) ?? "pending"}
                  selected={selectedId === r.id}
                  onSelect={onSelect}
                  inDocument={inDocument}
                />
              </li>
            ))}
          </ul>
        </section>
      ))}
    </section>
  );
};

export default ResultsList;

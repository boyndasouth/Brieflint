import * as React from "react";
import { MessageBar, MessageBarBody, Text } from "@fluentui/react-components";
import type { Budget, BudgetEvent } from "../../api/types";
import { budgetNotice } from "../../logic/checkview";

export interface BudgetBannerProps {
  /** The finished (or running) check's budget event, if any. */
  after: BudgetEvent | null;
  /** /v1/budget, fetched on wake and after each check. */
  budget: Budget | null;
  /** A check is running or its results are showing: only `after` applies then. */
  hasCheck: boolean;
  privacy: boolean;
}

/** Budget banners (D39), shared by the pane and the playground. */
export const BudgetBanner: React.FC<BudgetBannerProps> = ({ after, budget, hasCheck, privacy }) => {
  const notice = budgetNotice(after);
  if (notice) {
    return (
      <MessageBar intent="warning">
        <MessageBarBody>{notice}</MessageBarBody>
      </MessageBar>
    );
  }
  if (hasCheck) return null;
  if (budget && !budget.checking_available) {
    return (
      <MessageBar intent="warning">
        <MessageBarBody>
          Today's checking limit for this free service has been reached. Try again tomorrow.
        </MessageBarBody>
      </MessageBar>
    );
  }
  if (budget && !budget.ai_review_available && !privacy) {
    return (
      <MessageBar intent="info">
        <MessageBarBody>
          AI review isn't available right now (daily limit). Propositions will be checked by
          automated comparison only.
        </MessageBarBody>
      </MessageBar>
    );
  }
  return null;
};

/** The "not legal advice, not a citator" disclaimer (CLAUDE.md, D42). */
export const Disclaimer: React.FC<{ className?: string }> = ({ className }) => (
  <Text size={200} className={className}>
    Brieflint helps you review citations. It is not legal advice and not a citator: it does not
    tell you whether a case is still good law.
  </Text>
);

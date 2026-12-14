import * as React from "react";
import { Button, Text, makeStyles, tokens } from "@fluentui/react-components";
import Header from "./Header";

interface AppProps {
  title: string;
}

const useStyles = makeStyles({
  root: {
    minHeight: "100vh",
    display: "flex",
    flexDirection: "column",
    gap: tokens.spacingVerticalL,
    padding: tokens.spacingHorizontalL,
  },
  disclaimer: {
    color: tokens.colorNeutralForeground3,
  },
});

// M0 skeleton. Reading the document and calling the API arrive in M2.
const App: React.FC<AppProps> = ({ title }: AppProps) => {
  const styles = useStyles();
  return (
    <main className={styles.root}>
      <Header title={title} />
      <Button appearance="primary" disabled>
        Check document
      </Button>
      <Text size={200} className={styles.disclaimer}>
        Brieflint helps you review citations. It is not legal advice and not a citator: it does not
        tell you whether a case is still good law.
      </Text>
    </main>
  );
};

export default App;

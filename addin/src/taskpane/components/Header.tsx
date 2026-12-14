import * as React from "react";
import { Image, Title2, makeStyles, tokens } from "@fluentui/react-components";

export interface HeaderProps {
  title: string;
}

const useStyles = makeStyles({
  header: {
    display: "flex",
    alignItems: "center",
    gap: tokens.spacingHorizontalM,
  },
});

const Header: React.FC<HeaderProps> = ({ title }: HeaderProps) => {
  const styles = useStyles();
  return (
    <header className={styles.header}>
      <Image width={32} height={32} src="assets/logo-filled.png" alt="" />
      <Title2 as="h1">{title}</Title2>
    </header>
  );
};

export default Header;

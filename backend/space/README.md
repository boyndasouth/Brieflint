---
title: Brieflint
emoji: ⚖️
colorFrom: indigo
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
short_description: Checks the case citations in a legal brief
startup_duration_timeout: 1h
---

# Brieflint API

The backend for the Brieflint Word add-in and web playground. It checks whether each cited case exists, whether its metadata matches, whether quotations are accurate, and whether the case supports the point it is cited for. Every finding comes with verified evidence.

This Space is deployed from GitHub by `deploy.yml`. Don't edit it here: changes are overwritten on the next deploy.

- Documents are checked in memory. Their text is never stored or logged.
- Not legal advice. Brieflint is not a citator: it does not tell you whether a case is still good law.

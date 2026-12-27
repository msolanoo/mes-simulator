# Security

## Report a problem

Please do not put the details of a security problem in a public issue.

Open this repository's **Security** tab on GitHub and choose **Report a vulnerability**. The report is private.

Say what you did, what happened and which version you used. Only the latest version gets fixes.

## The control panel is for local use only

The panel listens only on `127.0.0.1`, so other computers cannot reach it, and it refuses requests that come from other websites. It has no login. Do not put it behind a proxy or otherwise open it to a network: anyone who reached it could start runs, and each run replaces the database file.

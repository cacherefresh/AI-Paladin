## Chat, and review edits

- Protected words and folders pin a request to this machine in every mode.
- With **propose edits** ticked, the on-prem model answers with proposed
  changes. Each opens as a diff with **Accept** and **Reject**.
- The router never writes to your project. A file changes only when you
  press Accept, and only if it is still the file the proposal was made
  against.

What the shield does not cover: VS Code itself, this extension and Ollama
are outside the router's egress guard. See the extension's README.

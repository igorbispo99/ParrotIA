# Git attribution

- Attribute commits to the human repository owner using the configured Git identity. For this repository, the owner is Igor Bispo <33107915+igorbispo99@users.noreply.github.com>.
- Never use an AI assistant as a Git author, committer, or tagger, and never add AI `Co-authored-by` trailers, generated-by credits, or assistant session links to commit messages or pull request descriptions.
- If no Git identity is configured, configure the owner's identity above before committing. Do not copy the Codex identity from historical commits.
- Do not bypass attribution hooks. Preserve attribution for real human contributors.
- Before committing in a new checkout, install the shared guard with `git config core.hooksPath .githooks`.

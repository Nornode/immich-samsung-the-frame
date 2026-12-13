---
description: Project workflow rules for Frame the Immich
---

# Frame the Immich — Workspace Rules

## Build and Deploy After Changes
- Whenever you finish developing and verifying code changes (frontend or backend) in this repository, **always rebuild and deploy** the running Docker service automatically using:
  ```bash
  docker compose up -d --build
  ```
- Wait for the container (`frame-the-immich`) to come up healthy (`docker ps` / healthcheck) before reporting completion.
- Do not leave newly developed changes undeployed or ask for confirmation before rebuilding and restarting the local service, unless the user explicitly asks not to deploy.

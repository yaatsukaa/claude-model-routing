---
description: Show the model routing table and whether a benchmark survey is due
allowed-tools: Bash(python3 -I ${CLAUDE_PLUGIN_ROOT}/skills/model-routing/route.py *)
---

Run `python3 -I ${CLAUDE_PLUGIN_ROOT}/skills/model-routing/route.py status` and show its output to the user as it is. Exit code 3 means a survey is due, 4 that one is running in another session, 5 that routing is off on this machine: say which in one line.

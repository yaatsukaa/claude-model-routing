---
description: Show or set how far below the best score a model may be and still be chosen, overall or for one task category
argument-hint: "[category] [points|default]"
allowed-tools: Bash(python3 -I ${CLAUDE_PLUGIN_ROOT}/skills/model-routing/route.py *)
---

Run `python3 -I ${CLAUDE_PLUGIN_ROOT}/skills/model-routing/route.py tolerance $ARGUMENTS` and show its output to the user as it is. Without arguments it prints the tolerances in force; `5` sets the general tolerance, `review 2` the tolerance of one category, and `default` in place of the points goes back to the value below. A wider tolerance sends more categories to cheaper models.

# Agent Skills for CRADLE

Three [Agent Skills](https://docs.claude.com/en/docs/agents-and-tools/agent-skills/overview) that teach an AI agent (Claude Code, the Claude apps, or any agent that reads the format) to do common LCA tasks with CRADLE's [MCP server](../backend/app/mcp_server.py):

| Skill | What it does |
|---|---|
| [`cradle-reduction-plan`](cradle-reduction-plan/SKILL.md) | Ranked reduction measures, each tested with CRADLE's `what_if` calculation |
| [`cradle-factor-decisions`](cradle-factor-decisions/SKILL.md) | The few emission factor choices that move the result most, for an expert to review first |
| [`cradle-results-brief`](cradle-results-brief/SKILL.md) | A one-page results brief; a bundled script checks every number in it against the tool results |

**Skills vs. the MCP server's prompts.** The MCP prompts are buttons the user picks. A skill is found by the agent itself from its `description` (only the name and description are loaded until it is needed), can be longer, and can bring files and scripts — the results brief brings a template and `check_numbers.py`, which makes the agent fix any number it cannot trace before handing the brief over.

## Use

1. Connect CRADLE's MCP server to your client (see "MCP server" in [`docs/dev-notes.md`](../docs/dev-notes.md)). The skills only describe *how* to use the tools; the numbers always come from CRADLE.
2. Install the skills:
   - **Claude Code:** copy the folders into `~/.claude/skills/` (all projects) or `.claude/skills/` in a project.
   - **Claude apps:** zip one skill folder (`cd skills && zip -r cradle-results-brief.zip cradle-results-brief`) and upload it as a skill in Claude's settings.
3. Ask in plain words, for example "Which factor choices in the security study should an expert check first?" — the agent picks the matching skill.

`backend/tests/test_skills.py` checks each skill's format, that every tool and parameter it names exists in the MCP server, and the number checker.

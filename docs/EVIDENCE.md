# Checking a prediction against a real session

RepoMoor predicts what an agent loads from the vendor's documentation. Personal settings, agent versions and changes in behaviour can
make a prediction wrong. With evidence from a real session you can check it.

RepoMoor never starts an agent and never changes your settings. You record a session, and RepoMoor reads the record.

## Supported agents

| Agent | Evidence |
|---|---|
| Claude Code | Its documented [`InstructionsLoaded` hook](https://code.claude.com/docs/en/hooks#instructionsloaded) reports each instruction file that loads |
| Codex, Copilot, Cursor, Gemini CLI | No documented, structured equivalent was found for Codex on 2026-12-27. The others were not examined. You can write an evidence file yourself, see below |

The Claude Code adapter follows the documented format. It has been tested with records in that format, not yet with a log from a live session.

## Record a Claude Code session

1. Add the hook to `.claude/settings.local.json`, which is your personal file for this project:

   ```json
   {
     "hooks": {
       "InstructionsLoaded": [
         { "hooks": [{ "type": "command", "command": "cat >> /tmp/claude-load.jsonl" }] }
       ]
     }
   }
   ```

2. Start Claude Code in the folder you want to check, send one short message, and end the session.
3. Make the evidence file and check it:

   ```bash
   repomoor evidence /tmp/claude-load.jsonl . --agent-version "$(claude --version)" --startup-complete > .repomoor/session-evidence.json
   repomoor verify . --evidence .repomoor/session-evidence.json
   ```

4. Remove the hook and delete the log. The log contains personal paths and a session id. The evidence file does not.

Leave out `--startup-complete` if you are not sure that the hook ran for every file. RepoMoor then never treats a missing record as proof.

## What the result means

| Outcome | Meaning |
|---|---|
| `agrees` | Predicted and reported |
| `not-predicted` | Reported, although it was not predicted. Often a setting, such as reading both CLAUDE.md and AGENTS.md |
| `not-reported` | Predicted, but missing from a capture that is declared complete |
| `not-settled` | Predicted and not reported, which proves nothing for this capture |

- Evidence can confirm a contract or fail it. It never turns a predicted failure into a pass. If the two disagree, the contract is unknown.
- Evidence is used only for the agent and folder it was recorded for, and only while the instruction and settings files are the same as when the
  evidence file was made. Otherwise it is not used, and the report says so. Make the file right after the session.
- Claude Code reports `AGENTS.md` through this hook from version 2.1.346 on. For older or unknown versions, a missing `AGENTS.md` proves nothing.
- It is a report by whoever made the file, not a proof. The GitHub Action does not use evidence files.
- With `--strict`, a surprise or evidence that could not be used gives exit status 3.

## Format

```json
{
  "schema_version": 1,
  "agent": { "id": "claude", "version": "2.1.350" },
  "scope": ".",
  "capture": { "source": "claude-code-hook", "completeness": "startup" },
  "files": { "CLAUDE.md": "<SHA-256 of the text>" },
  "instruction_events": [{ "path": "CLAUDE.md", "event": "loaded", "phase": "startup" }]
}
```

`source` is `claude-code-hook`, `user-supplied`, `synthetic` (made up for a test, and reported as such) or `unknown`. `completeness` is `partial` or
`startup`. `phase` is `startup` or `on_demand`. `repository_revision` is optional and only recorded, because RepoMoor does not run git. Any
other field is refused, so prompts, tokens and transcripts cannot end up in the file.

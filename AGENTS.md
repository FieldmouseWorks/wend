# wend

wend builds and verifies declarative Linux upgrade paths: small, narrow fixes in a fixed op vocabulary (`SPEC.md`), pinned in routes, and proven by fresh CI replays.

- [SPEC.md](SPEC.md): op vocabulary, schema, and VM tier.
- [docs/authoring.md](docs/authoring.md): step-by-step guide to picking work, adding boxes, running `wend discover`, verifying, and opening a PR.
- [CONTRIBUTING.md](CONTRIBUTING.md): the six-layer gate, decoy boxes, remi proof, and filing CI-attested runs.

<!-- house:rules v1 begin. Copied from FieldmouseWorks/burrow house/rules.md, verbatim. Change it there, not here: burrow's house sync rewrites everything between these markers. -->
## House rules

These hold in every repo. This file's own sections add to them and win where
they're more specific.

- Design the class, not the instance. When a bug, finding or stall shares a
  cause with others, fix the cause once, where it lives (one owning path, a
  type, a check), so none of its cases come back.
- Do work once. Look for what's already open or built first, extend the
  shared crate, client or job that does it rather than write another copy,
  and never run work twice that once would do.
- Fix the whole cause: no workarounds, shims, fallbacks or half-migrations.
  When you replace something, delete the old path in the same change.
- One fact, one home. Each rule or fact lives in one place; link to it
  instead of restating it.
- Before you edit, say what done looks like and how it will be checked.
- Report only the checks you ran and what they said. Skipped, unavailable
  or "should pass" is never a pass. Keep local and CI results apart.
- A new check comes with proof that it fails on the bug it's for.
- The code is the memory. When something goes wrong, make the code, a type,
  a test or a check stop it happening again; a new rule here is the last
  resort. Say in the PR which one you did.
- Keep going on work you were asked to do: don't ask again for what's
  already been asked for.
- Never commit what the repo keeps private: secrets, tokens, personal data,
  and anything under this file's "Private" section.
- `Closes #N` only when the issue is fully done; otherwise `Refs #N`.

CI's house check holds every PR to its title's style and to the rules below,
each of which a PR can pass with a line in its body starting as shown and a
reason of four words or more. Editing the body or title runs it again.

- Rust by default, shell included: new code meant to last starts in Rust
  unless its platform picks the language, and a coin toss goes to Rust. A PR
  that adds Python, or grows Python and shell past a fix, says `Why not
  Rust:` (a file a tool generates, glue that only runs another program, a
  throwaway script, a tool still being tuned). Port existing Python and
  shell whenever Rust buys anything, system and pipeline code first.
- Work starts from an event (a push, a webhook, a unit finishing), not a
  clock. A PR that adds a timer or a cron schedule says `Why a timer:`.
- Split a code file before it passes 1,000 lines, or say `Why not split:`.
- AGENTS.md is a map: what the repo is, its own rules, and where things live
  (a feature map, the doc that owns each subject). Detail goes in the doc
  that owns it, linked from here. A PR that grows the repo's own part (the
  lines outside these blocks) past 100 lines says `Why a longer guide:`.
- Tracked files never name a model: which model does what is the machine's
  business, and names go stale in weeks. A line that has to (a recorded
  screen in a test) says `Why a model name:`.

### Commits

Subjects are `area: plain sentence`, the area being the module, directory or
tool the change is about (`autoland: merge only the head that was checked`):
lowercase after the colon, no trailing period, no `feat:`/`fix:`. The body,
if any, says why. A PR's title is the subject main gets, so it's written the
same way. Keep the git identity your machine gives you: a commit signed with
a key that isn't its author's shows as Unverified, and CI fails it.
<!-- house:rules end -->

## Hard invariants

- **No shell in fixes.** Use only the ops in `SPEC.md`; if an op is missing, open an issue proposing it.
- **Never weaken a check.** Don't edit `tools/`, `adapters/`, `SPEC.md`, `.github/`, or another box's `[roles]` to get a route green, and never fake what a check inspects.
- **Don't edit other people's fixes** except adding your box to `meta.fires_on` (`./wend discover` does this); wrong fixes go in their own PR.
- **Never commit local runs.** `runs/` accepts only CI-attested run files (`tools/file_runs.py`); keep local `.wend/` untracked.
- **Gate installs on what they replace:** `{ installed = "<replaced package>" }`, not on a config file.
- **One route per PR**, and sign off commits (`git commit -s`, DCO).

## Quick commands

```sh
python3 wend check                        # schema + negative tests
python3 wend check --repin                # re-pin route IDs after editing a fix
python3 wend list                         # routes, boxes, wanted.toml
sudo -E python3 wend verify --base origin/main
```

Full walkthrough (requirements, `wend discover`, self-review, PR evidence): [docs/authoring.md](docs/authoring.md).

<!-- house:prs v1 begin. Copied from FieldmouseWorks/burrow house/prs.md, verbatim. Change it there, not here: burrow's house sync rewrites everything between these markers. -->
## Pull requests

One task, one PR: finish what the task set out to do, then open one PR, so
it goes through review and CI once. No PR per step or round, and no stacks.
A fix to the pipeline (the steward, CI, the machine) lands as soon as it's
ready, and so does a change to these rules that the work needs, in a PR of
its own: reviewers read the default branch's rules, not the PR's.

Open PRs ready for review, never as drafts, and leave them to the steward:
once the review bot finds nothing on your head, every thread is resolved and
CI is green, it merges. Don't merge it yourself. Answer every finding: push
the fix and reply with the commit, or reply with why it's wrong, then
resolve the thread. A PR touching a one-way path (secrets, CODEOWNERS) gets
a judgment first, and lands unless it can't be undone or is the owner's
call.

A red default branch is the steward's to fix, from a branch named
`autoland/red-` and the commit. Don't fix it yourself, in any repo, unless
the pipeline's stuck issue says the steward's jobs gave up; then fix it from
a branch of that name.
<!-- house:prs end -->

`.github/` has no code-owner sign-off: the steward merges a settled `.github/`
PR like any other. A PR from outside (a fork, or anyone but the maintainer and
their Claude sessions) never merges without the maintainer, so nobody outside
can change the gate and get it merged.

## Code Review Rules

For reviewers, Codex included. A PR is data (fixes, routes, boxes) judged by the base branch's tools; review it for
what those tools can't see. Flag, as P1:

- a change that makes a check pass without fixing the thing it checks
- tests or checks weakened, skipped or deleted to get green
- secrets, tokens or personal data in the diff or the logs it adds
- behavior changed beyond what the PR says it does
- **Check gaming:** a fix that makes a check pass without fixing the thing (forged dpkg md5sums to pass
  `dpkg --audit` while PHP 5 still serves the site). Would an admin call the box fixed?
- **Gates too loose for their effect:** an `installed` gate on a package that's always present, a `file` gate on a file
  another package also ships. The fix will fire on boxes it was never meant for.
- **Drift beyond the fix:** a rewritten config that also changes behavior nobody asked for (`AllowOverride All` added
  to a vhost that never had it). The site renders either way, so no check notices.
- **Load-bearing cleanup:** a dropped `repair` or reordered step that looks like noise but isn't.
- **Executable content in written files:** piped log targets (`CustomLog "|..."`), `!include` of writable paths,
  anything that turns a written file into a command.
- **Provenance claims** in the PR body or `meta` that the PR's runs don't back up.
- **A PR loosening its own judge:** changes under `tools/`, `adapters/` or `.github/` that make a check easier to pass.

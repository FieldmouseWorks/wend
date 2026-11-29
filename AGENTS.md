# wend

wend builds and verifies declarative Linux upgrade paths: small, narrow fixes in a fixed op vocabulary (`SPEC.md`), pinned in routes, and proven by fresh CI replays.

- [SPEC.md](SPEC.md): op vocabulary, schema, and VM tier.
- [docs/authoring.md](docs/authoring.md): step-by-step guide to picking work, adding boxes, running `wend discover`, verifying, and opening a PR.
- [CONTRIBUTING.md](CONTRIBUTING.md): the six-layer gate, decoy boxes, remi proof, and filing CI-attested runs.

<!-- house:rules v1 begin. Copied from FieldmouseWorks/burrow house/rules.md, verbatim. Change it there, not here: burrow's house sync rewrites everything between these markers. -->
## House rules

Repo-specific sections add to these and win where they are more specific.

- Fix root causes, not symptoms: avoid shims, silent fallbacks, or untracked half-migrations, and delete replaced paths in the same change.
- Extend existing shared code and docs instead of duplicating them; link to a fact's single home rather than restating it.
- Prefer making mistakes impossible in code, types, tests, or checks over adding more prose rules.
- Report only checks you actually ran and their results; keep local and CI results separate. New checks should be proven to fail on the bug they target.
- Keep going on authorized work without re-asking for what was already asked.
- Never commit secrets, tokens, personal data, or anything listed under this file's `Private` section.
- Use `Closes #N` only when an issue is fully done; otherwise `Refs #N`.

Preferences enforced by CI's house check (if a PR needs an exception, CI will ask for the matching `Why ...:` line in the PR body):
- Rust by default for durable tools, scripts, and services unless the platform picks the language.
- Event-driven over timers/cron; keep code files modular (1,000 non-test lines backstop) and `AGENTS.md` concise as a map (100 own lines backstop).
- No model names in tracked files.

### Commits

Use `area: plain sentence` (lowercase after the colon, no trailing period, no `feat:`/`fix:`). PR titles use the same format. Keep the machine's git identity so commits stay verified.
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

- One task, one PR: finish the task and open one ready-for-review PR (never draft, no stacks). Pipeline or rule changes land in their own PR first.
- Leave merging to the steward (or `conaryd` where configured): once review is clean, all threads are resolved, and CI is green, it merges automatically. Answer every finding, push fixes or explain why not, and resolve the thread.
- Leave a red default branch to the steward unless the pipeline's stuck issue says its jobs gave up (then fix from `autoland/red-<commit>`).
<!-- house:prs end -->

`.github/` has no code-owner sign-off: the steward merges a settled `.github/`
PR like any other. A PR from outside (a fork, or anyone but the maintainer and
their Claude sessions) never merges without the maintainer, so nobody outside
can change the gate and get it merged.

## Code Review Rules

<!-- house:review v1 begin. Copied from FieldmouseWorks/burrow house/review.md, verbatim. Change it there, not here: burrow's house sync rewrites everything between these markers. -->
For reviewers, the review bot included. Flag as P1:

- a change that makes a check pass without fixing the thing it checks
- tests or checks weakened, skipped or deleted to get green
- secrets, tokens or personal data in the diff or the logs it adds
- behavior changed beyond what the PR says it does
<!-- house:review end -->

For reviewers, Codex included. A PR is data (fixes, routes, boxes) judged by the base branch's tools; review it for
what those tools can't see. Flag, as P1:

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
